"""API 与回放模式测试。使用假 Agent，不联网。"""

import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from app import create_app  # noqa: E402
from replay import ReplayClient  # noqa: E402
from session import SessionStore  # noqa: E402


class FakeAgent:
    def __init__(self):
        self.calls = []

    def run(self, history, user_text):
        self.calls.append((len(history), user_text))
        return {
            "answer": f"回答：{user_text}",
            "trace": [],
            "sql": "SELECT 1",
            "rows": [(1,)],
            "columns": ["x"],
            "rounds": 1,
        }


def make_client(agent=None, replay=False):
    store = SessionStore()
    app = create_app(agent or FakeAgent(), store, replay_mode=replay)
    return TestClient(app), store


class ApiTest(unittest.TestCase):
    def test_health_reports_mode(self):
        client, _ = make_client(replay=True)
        body = client.get("/api/health").json()
        self.assertEqual(body, {"ok": True, "mode": "replay"})

    def test_chat_returns_structured_payload(self):
        client, _ = make_client(replay=False)
        r = client.post("/api/chat", json={"session_id": "s1", "message": "有多少篇文章"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["answer"], "回答：有多少篇文章")
        self.assertEqual(body["sql"], "SELECT 1")
        self.assertEqual(body["rows"], [[1]])
        self.assertEqual(body["columns"], ["x"])
        self.assertEqual(body["mode"], "live")

    def test_second_turn_carries_history(self):
        agent = FakeAgent()
        client, _ = make_client(agent)
        client.post("/api/chat", json={"session_id": "s1", "message": "第一问"})
        client.post("/api/chat", json={"session_id": "s1", "message": "第二问"})
        self.assertEqual(agent.calls[0][0], 0)
        self.assertEqual(agent.calls[1][0], 2)  # 上一轮 user + assistant

    def test_sessions_do_not_mix(self):
        agent = FakeAgent()
        client, _ = make_client(agent)
        client.post("/api/chat", json={"session_id": "a", "message": "a1"})
        client.post("/api/chat", json={"session_id": "b", "message": "b1"})
        self.assertEqual(agent.calls[1][0], 0)

    def test_empty_message_rejected(self):
        client, _ = make_client()
        r = client.post("/api/chat", json={"session_id": "s1", "message": "   "})
        self.assertEqual(r.status_code, 400)


class AgentFailureTest(unittest.TestCase):
    class FailingAgent:
        def run(self, history, user_text):
            raise RuntimeError("model timeout")

    def test_failure_returns_structured_error(self):
        client, store = make_client(self.FailingAgent())
        r = client.post("/api/chat", json={"session_id": "s1", "message": "有多少篇文章"})
        self.assertEqual(r.status_code, 502)
        self.assertIn("model timeout", r.text)
        # 用户消息要落库，否则页面上的历史与下一轮上下文不一致
        self.assertEqual(store.get("s1")[0]["content"], "有多少篇文章")


class ReplayClientTest(unittest.TestCase):
    def setUp(self):
        self.client = ReplayClient(
            {
                "最近7天发文量": [
                    {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "query_database", "arguments": "{\"sql\": \"SELECT 1\"}"}}]},
                    {"content": "共 100 篇。", "tool_calls": []},
                ]
            }
        )

    def test_replays_scripted_sequence(self):
        first = self.client.chat([{"role": "user", "content": "最近7天发文量"}], [])
        self.assertEqual(first["tool_calls"][0]["function"]["name"], "query_database")
        second = self.client.chat(
            [
                {"role": "user", "content": "最近7天发文量"},
                {"role": "assistant", "content": "", "tool_calls": first["tool_calls"]},
                {"role": "tool", "content": "{}"},
            ],
            [],
        )
        self.assertEqual(second["content"], "共 100 篇。")

    def test_two_conversations_do_not_consume_each_other(self):
        # 回放进度由当前对话的消息推导，不存在全局队列：另一段对话从头开始
        a = self.client.chat([{"role": "user", "content": "最近7天发文量"}], [])
        b = self.client.chat([{"role": "user", "content": "最近7天发文量"}], [])
        self.assertIsNotNone(a["tool_calls"])
        self.assertIsNotNone(b["tool_calls"])
        self.assertEqual(a, b)

    def test_matches_with_spaces_and_punctuation(self):
        r = self.client.chat([{"role": "user", "content": "最近 7 天发文量？"}], [])
        self.assertIsNotNone(r["tool_calls"], r["content"])

    def test_unknown_question_gets_clear_notice(self):
        r = self.client.chat([{"role": "user", "content": "上个月 GMV"}], [])
        self.assertIn("回放", r["content"])


if __name__ == "__main__":
    unittest.main()
