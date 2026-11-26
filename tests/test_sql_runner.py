"""sql_runner 的单元测试。

全部离线运行：不调用模型、不依赖网络。
运行：py -m unittest discover -s tests -v
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

import sql_runner  # noqa: E402


def make_db(path: Path, rows: int = 3) -> None:
    """建一张最小表并写入若干行，供测试使用。"""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (id INTEGER, name TEXT)")
    conn.executemany(
        "INSERT INTO t VALUES (?, ?)", [(i, f"n{i}") for i in range(1, rows + 1)]
    )
    conn.commit()
    conn.close()


class ExecuteSqlTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "t.db"
        make_db(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_select_returns_rows(self):
        r = sql_runner.execute_sql("SELECT id, name FROM t ORDER BY id", self.db)
        self.assertTrue(r["ok"])
        self.assertEqual(r["columns"], ["id", "name"])
        self.assertEqual(r["rows"], [(1, "n1"), (2, "n2"), (3, "n3")])
        self.assertFalse(r["truncated"])

    def test_cte_is_allowed(self):
        r = sql_runner.execute_sql(
            "WITH x AS (SELECT id FROM t) SELECT count(*) FROM x", self.db
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["rows"], [(3,)])

    def test_insert_is_blocked(self):
        r = sql_runner.execute_sql("INSERT INTO t VALUES (99, 'x')", self.db)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_kind"], "blocked")

    def test_pragma_is_blocked(self):
        r = sql_runner.execute_sql("PRAGMA table_info(t)", self.db)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_kind"], "blocked")

    def test_multiple_statements_blocked(self):
        r = sql_runner.execute_sql("SELECT 1; DROP TABLE t", self.db)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_kind"], "blocked")

    def test_missing_table_reports_sql_error(self):
        r = sql_runner.execute_sql("SELECT * FROM no_such_table", self.db)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_kind"], "sql")
        self.assertIn("no such table", r["error"])

    def test_rows_are_truncated_at_max_rows(self):
        r = sql_runner.execute_sql("SELECT id FROM t ORDER BY id", self.db, max_rows=2)
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["rows"]), 2)
        self.assertTrue(r["truncated"])

    def test_heavy_but_finite_query_passes_with_default_budget(self):
        # 合法但计算量较大的查询不该被默认预算误杀：
        # 5 万次递归约消耗数十万条虚拟机指令，属于正常分析查询的量级。
        r = sql_runner.execute_sql(
            "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x < 50000) "
            "SELECT count(*) FROM c",
            self.db,
        )
        self.assertTrue(r["ok"], r["error"])
        self.assertEqual(r["rows"], [(50000,)])

    def test_oversized_blob_is_rejected(self):
        # 允许任意函数 + 只限制步数，会让单行内存失控（递归复制字符串/blobs）。
        # 20MB 远低于 SQLite 默认的 1GB 上限，不设 LIMIT_LENGTH 就会真的分配出来。
        r = sql_runner.execute_sql("SELECT randomblob(20000000)", self.db)
        self.assertFalse(r["ok"])

    def test_load_extension_reports_blocked(self):
        r = sql_runner.execute_sql("SELECT load_extension('evil.dll')", self.db)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_kind"], "blocked")

    def test_cte_prefixed_delete_is_blocked(self):
        r = sql_runner.execute_sql(
            "WITH x AS (SELECT 1) DELETE FROM t", self.db
        )
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_kind"], "blocked")

    def test_runaway_query_is_interrupted(self):
        r = sql_runner.execute_sql(
            "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) "
            "SELECT count(*) FROM c",
            self.db,
            step_budget=2_000,
        )
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_kind"], "timeout")

    def test_missing_database_is_reported(self):
        r = sql_runner.execute_sql("SELECT 1", Path(self.tmp.name) / "nope.db")
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_kind"], "db")


class CleanSqlTest(unittest.TestCase):
    def test_strips_markdown_fence(self):
        raw = "```sql\nSELECT 1\n```"
        self.assertEqual(sql_runner.clean_sql(raw), "SELECT 1")

    def test_strips_leading_prose(self):
        raw = "好的，以下是 SQL：\nSELECT 1"
        self.assertEqual(sql_runner.clean_sql(raw), "SELECT 1")

    def test_keeps_with_clause(self):
        raw = "```sql\nWITH x AS (SELECT 1) SELECT * FROM x\n```"
        self.assertEqual(
            sql_runner.clean_sql(raw), "WITH x AS (SELECT 1) SELECT * FROM x"
        )

    def test_keeps_trailing_semicolon_off(self):
        self.assertEqual(sql_runner.clean_sql("SELECT 1;"), "SELECT 1")

    def test_prose_starting_with_word_with_is_not_mistaken_for_cte(self):
        raw = "With the following query:\nSELECT 1"
        self.assertEqual(sql_runner.clean_sql(raw), "SELECT 1")


class PathTest(unittest.TestCase):
    def test_paths_resolve_independent_of_cwd(self):
        old = os.getcwd()
        with tempfile.TemporaryDirectory() as other:
            try:
                os.chdir(other)
                self.assertEqual(sql_runner.SCHEMA_PATH.name, "schema.sql")
                self.assertTrue(sql_runner.SCHEMA_PATH.exists())
                self.assertEqual(sql_runner.DB_PATH.parent, SRC)
            finally:
                # 必须先离开临时目录，Windows 上占用中的目录无法删除
                os.chdir(old)


if __name__ == "__main__":
    unittest.main()
