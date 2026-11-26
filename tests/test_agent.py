"""Agent 工具调用循环测试。用脚本化 FakeClient，完全不联网。"""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

import agent as agent_mod  # noqa: E402
import tools  # noqa: E402
from semantic import load_semantic_layer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "src" / "schema.sql"
CONFIG = ROOT / "config"


def tool_call(name, arguments, call_id="call_1"):
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
    }


class FakeClient:
    """按顺序返回预设响应，并记录收到的消息。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.seen = []

    def chat(self, messages, tools):
        self.seen.append(json.loads(json.dumps(messages, ensure_ascii=False)))
        return self.responses.pop(0)


def build_toolbox(tmp_dir: Path):
    db = tmp_dir / "t.db"
    conn = sqlite3.connect(db)
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    conn.executemany(
        "INSERT INTO dwd_article VALUES (?,?,?,?,?,?)",
        [(f"a{i}", "2026-01-01", "u1", "二次元", "图文", "2026-01-01 10:00:00") for i in range(5)],
    )
    conn.commit()
    conn.close()
    return tools.build_tools(db, load_semantic_layer(CONFIG), SCHEMA)


class AgentLoopTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.toolbox = build_toolbox(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_tool_call_then_answer(self):
        sql = "SELECT count(*) FROM dwd_article"
        client = FakeClient(
            [
                {"content": None, "tool_calls": [tool_call("search_metrics", {"keyword": "发文量"})]},
                {"content": None, "tool_calls": [tool_call("query_database", {"sql": sql}, "call_2")]},
                {
                    "content": None,
                    "tool_calls": [
                        tool_call("submit_answer", {"answer": "共 5 篇。", "supporting_sql": sql}, "call_3")
                    ],
                },
            ]
        )
        loop = agent_mod.AgentLoop(client, self.toolbox)
        result = loop.run([], "有多少篇文章")

        self.assertEqual(result["answer"], "共 5 篇。")
        self.assertEqual(result["rounds"], 3)
        self.assertEqual(result["rows"], [(5,)])
        self.assertIn("count(*)", result["sql"].lower())
        self.assertEqual(
            [t["tool"] for t in result["trace"]],
            ["search_metrics", "query_database", "submit_answer"],
        )

    def test_tool_error_is_fed_back_and_retried(self):
        fixed = "SELECT count(*) FROM dwd_article"
        client = FakeClient(
            [
                {
                    "content": None,
                    "tool_calls": [tool_call("query_database", {"sql": "SELECT * FROM wrong_table"})],
                },
                {
                    "content": None,
                    "tool_calls": [tool_call("query_database", {"sql": fixed}, "call_2")],
                },
                {
                    "content": None,
                    "tool_calls": [tool_call("submit_answer", {"answer": "5 篇。", "supporting_sql": fixed}, "call_3")],
                },
            ]
        )
        result = agent_mod.AgentLoop(client, self.toolbox).run([], "有多少篇文章")

        self.assertFalse(result["trace"][0]["result"]["ok"])
        self.assertIn("dwd_article", result["trace"][0]["result"]["error"])
        self.assertTrue(result["trace"][1]["result"]["ok"])
        self.assertEqual(result["rows"], [(5,)])

    def test_max_rounds_returns_honest_failure(self):
        def loop_response():
            return {
                "content": None,
                "tool_calls": [tool_call("query_database", {"sql": "SELECT 1 FROM wrong_table"})],
            }

        client = FakeClient([loop_response() for _ in range(6)])
        result = agent_mod.AgentLoop(client, self.toolbox, max_rounds=6).run([], "随便问")

        self.assertEqual(result["rounds"], 6)
        self.assertIsNone(result["sql"])
        self.assertIn("未能", result["answer"])
        self.assertIn("wrong_table", result["answer"])

    def test_no_tool_call_has_no_fabricated_result(self):
        client = FakeClient([{"content": "我不知道。", "tool_calls": []}])
        result = agent_mod.AgentLoop(client, self.toolbox).run([], "天气如何")

        self.assertEqual(result["answer"], "我不知道。")
        self.assertIsNone(result["sql"])
        self.assertEqual(result["trace"], [])

    def test_history_is_passed_to_model(self):
        client = FakeClient([{"content": "好。", "tool_calls": []}])
        history = [
            {"role": "user", "content": "上周发文量"},
            {"role": "assistant", "content": "共 100 篇。"},
        ]
        agent_mod.AgentLoop(client, self.toolbox).run(history, "那互动量呢")

        sent = client.seen[0]
        self.assertEqual(sent[0]["role"], "system")
        self.assertEqual([m["content"] for m in sent[1:-1]], ["上周发文量", "共 100 篇。"])
        self.assertEqual(sent[-1]["content"], "那互动量呢")

    def test_submit_answer_binds_declared_supporting_query(self):
        wide = "SELECT count(*) FROM dwd_article"
        narrow = "SELECT count(*) FROM dwd_article WHERE cate_name = '二次元'"
        client = FakeClient(
            [
                {"content": None, "tool_calls": [tool_call("query_database", {"sql": wide}, "c1")]},
                {"content": None, "tool_calls": [tool_call("query_database", {"sql": narrow}, "c2")]},
                {
                    "content": None,
                    "tool_calls": [
                        tool_call(
                            "submit_answer",
                            {"answer": "二次元 5 篇", "supporting_sql": narrow},
                            "c3",
                        )
                    ],
                },
            ]
        )
        result = agent_mod.AgentLoop(client, self.toolbox).run([], "二次元有多少篇")

        self.assertEqual(result["answer"], "二次元 5 篇")
        # 返回的是真正执行过的 SQL（工具会自动补 LIMIT 200）
        self.assertTrue(result["sql"].startswith(narrow))
        self.assertEqual(result["rows"], [(5,)])
        self.assertEqual(len(result["queries"]), 2)

    def test_submit_answer_without_supporting_sql_binds_nothing(self):
        client = FakeClient(
            [
                {"content": None, "tool_calls": [tool_call("query_database", {"sql": "SELECT count(*) FROM dwd_article"}, "c1")]},
                {"content": None, "tool_calls": [tool_call("submit_answer", {"answer": "大概 5 篇"}, "c2")]},
            ]
        )
        result = agent_mod.AgentLoop(client, self.toolbox).run([], "有多少篇")

        self.assertEqual(result["answer"], "大概 5 篇")
        self.assertIsNone(result["sql"])
        self.assertIsNone(result["rows"])

    def test_plain_text_answer_is_not_bound_to_last_query(self):
        client = FakeClient(
            [
                {"content": None, "tool_calls": [tool_call("query_database", {"sql": "SELECT count(*) FROM dwd_article"}, "c1")]},
                {"content": "共 5 篇。", "tool_calls": []},
            ]
        )
        result = agent_mod.AgentLoop(client, self.toolbox).run([], "有多少篇")

        self.assertEqual(result["answer"], "共 5 篇。")
        self.assertIsNone(result["sql"])
        self.assertIsNone(result["rows"])
        self.assertEqual(len(result["queries"]), 1)

    def test_submit_answer_with_unexecuted_sql_is_not_faked(self):
        client = FakeClient(
            [
                {"content": None, "tool_calls": [tool_call("query_database", {"sql": "SELECT count(*) FROM dwd_article"}, "c1")]},
                {
                    "content": None,
                    "tool_calls": [
                        tool_call(
                            "submit_answer",
                            {"answer": "大概 3 篇", "supporting_sql": "SELECT count(*) FROM not_run"},
                            "c2",
                        )
                    ],
                },
            ]
        )
        result = agent_mod.AgentLoop(client, self.toolbox).run([], "有多少篇")

        self.assertEqual(result["answer"], "大概 3 篇")
        self.assertIsNone(result["sql"])
        self.assertIsNone(result["rows"])



if __name__ == "__main__":
    unittest.main()
