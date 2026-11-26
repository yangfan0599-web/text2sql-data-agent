"""工具层测试：白名单、只读、强制 LIMIT、错误结构化。

测试使用临时 SQLite 数据库，只复制 schema.sql 里的四张表，不联网。
"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

import tools  # noqa: E402
from semantic import load_semantic_layer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "src" / "schema.sql"
CONFIG = ROOT / "config"


def build_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    # 一张真实存在、但不在 schema.sql 白名单里的表 —— 用来证明授权真的生效
    conn.execute("CREATE TABLE secret (k TEXT)")
    conn.execute("INSERT INTO secret VALUES ('hidden-value')")
    conn.executemany(
        "INSERT INTO dwd_article VALUES (?,?,?,?,?,?)",
        [(f"a{i}", "2026-01-01", "u1", "二次元", "图文", "2026-01-01 10:00:00") for i in range(3)],
    )
    conn.execute("INSERT INTO dwd_author VALUES ('u1','作者1','2024-01-01','二次元',1)")
    conn.execute("INSERT INTO dwd_interaction VALUES ('a1','2026-01-01',1,2,3)")
    conn.commit()
    conn.close()


class ToolboxTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "t.db"
        build_db(self.db)
        layer = load_semantic_layer(CONFIG)
        self.toolbox = tools.build_tools(self.db, layer, SCHEMA)

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, name, **args):
        return self.toolbox.call(name, args)

    # ---------- 白名单 ----------
    def test_allowlist_parsed_from_schema(self):
        self.assertEqual(
            self.toolbox.allowed_tables,
            {"dwd_article", "dwd_author", "dwd_interaction", "dim_cate"},
        )

    def test_unknown_table_plain_rejected(self):
        r = self.call("query_database", sql="SELECT * FROM dwd_content")
        self.assertFalse(r["ok"])
        self.assertIn("dwd_article", r["error"])

    def test_unknown_table_quoted_rejected(self):
        r = self.call("query_database", sql='SELECT * FROM "dwd_content"')
        self.assertFalse(r["ok"])

    def test_unknown_table_in_subquery_rejected(self):
        r = self.call("query_database", sql="SELECT (SELECT count(*) FROM hidden) FROM dwd_article")
        self.assertFalse(r["ok"])

    def test_unknown_table_comma_join_rejected(self):
        r = self.call("query_database", sql="SELECT * FROM dwd_article, hidden")
        self.assertFalse(r["ok"])

    def test_unknown_table_in_cte_rejected(self):
        r = self.call("query_database", sql="WITH x AS (SELECT * FROM hidden) SELECT * FROM x")
        self.assertFalse(r["ok"])

    def test_system_table_rejected(self):
        r = self.call("query_database", sql="SELECT name FROM sqlite_master")
        self.assertFalse(r["ok"])

    def test_existing_but_unlisted_table_rejected(self):
        # secret 表真实存在：证明拦截来自白名单，而不是"表不存在"
        for sql in (
            "SELECT k FROM secret",
            'SELECT k FROM "secret"',
            "SELECT (SELECT k FROM secret)",
            "SELECT * FROM dwd_article, secret",
            "WITH x AS (SELECT k FROM secret) SELECT * FROM x",
            "SELECT k FROM main.secret",
        ):
            with self.subTest(sql=sql):
                r = self.call("query_database", sql=sql)
                self.assertFalse(r["ok"])
                self.assertIn("dwd_article", r["error"])

    def test_cte_over_allowed_table_runs(self):
        r = self.call(
            "query_database",
            sql="WITH x AS (SELECT article_id FROM dwd_article) SELECT count(*) FROM x",
        )
        self.assertTrue(r["ok"], r.get("error"))

    # ---------- 只读与 LIMIT ----------
    def test_write_rejected(self):
        r = self.call("query_database", sql="INSERT INTO dwd_article VALUES ('x','2026-01-01','u1','二次元','图文','x')")
        self.assertFalse(r["ok"])

    def test_auto_limit_appended(self):
        r = self.call("query_database", sql="SELECT article_id FROM dwd_article")
        self.assertTrue(r["ok"], r.get("error"))
        self.assertIn("LIMIT 200", r["sql"].upper())

    def test_existing_limit_not_duplicated(self):
        r = self.call("query_database", sql="SELECT article_id FROM dwd_article LIMIT 1")
        self.assertTrue(r["ok"], r.get("error"))
        self.assertEqual(r["sql"].upper().count("LIMIT"), 1)

    def test_limit_word_inside_string_is_not_mistaken(self):
        r = self.call("query_database", sql="SELECT 'limit' AS word FROM dwd_article")
        self.assertTrue(r["ok"], r.get("error"))
        self.assertIn("LIMIT 200", r["sql"].upper())

    def test_trailing_comment_does_not_swallow_limit(self):
        r = self.call("query_database", sql="SELECT article_id FROM dwd_article -- 说明")
        self.assertTrue(r["ok"], r.get("error"))
        # 追加的 LIMIT 不能被行注释吃掉
        self.assertTrue(r["sql"].rstrip().upper().endswith("LIMIT 200"))

    def test_parse_schema_skips_table_constraints(self):
        with tempfile.TemporaryDirectory() as tmp:
            schema = Path(tmp) / "s.sql"
            schema.write_text(
                "CREATE TABLE t (\n"
                "  id INTEGER PRIMARY KEY AUTOINCREMENT,\n"
                "  name TEXT, -- 名称\n"
                "  CHECK (id > 0)\n"
                ");\n",
                encoding="utf-8",
            )
            tables = tools.parse_schema(schema)
            self.assertEqual([c["name"] for c in tables["t"]], ["id", "name"])

    # ---------- 其余工具 ----------
    def test_describe_known_table(self):
        r = self.call("describe_table", table_name="dwd_article")
        self.assertTrue(r["ok"])
        self.assertIn("cate_name", [c["name"] for c in r["columns"]])

    def test_describe_unknown_table(self):
        r = self.call("describe_table", table_name="nope")
        self.assertFalse(r["ok"])
        self.assertIn("dwd_article", r["error"])

    def test_search_metrics_hit(self):
        r = self.call("search_metrics", keyword="最近7天 发文量")
        self.assertTrue(r["ok"])
        self.assertEqual({e["name"] for e in r["entries"]} >= {"最近7天", "发文量"}, True)

    def test_search_metrics_miss(self):
        r = self.call("search_metrics", keyword="天气")
        self.assertFalse(r["ok"])
        self.assertIn("未检索到", r["error"])

    def test_unknown_tool(self):
        r = self.call("drop_everything")
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()
