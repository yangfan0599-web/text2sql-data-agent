"""会话存储测试：隔离、过期、长度上限。"""

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

from session import SessionStore  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class SessionStoreTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.store = SessionStore(ttl_seconds=60, max_messages=4, clock=self.clock)

    def test_sessions_are_isolated(self):
        self.store.append("a", {"role": "user", "content": "a1"})
        self.store.append("b", {"role": "user", "content": "b1"})
        self.assertEqual(self.store.get("a"), [{"role": "user", "content": "a1"}])
        self.assertEqual(self.store.get("b"), [{"role": "user", "content": "b1"}])

    def test_expired_session_is_cleared(self):
        self.store.append("a", {"role": "user", "content": "a1"})
        self.clock.now += 61
        self.assertEqual(self.store.get("a"), [])

    def test_max_messages_keeps_latest(self):
        for i in range(6):
            self.store.append("a", {"role": "user", "content": f"m{i}"})
        contents = [m["content"] for m in self.store.get("a")]
        self.assertEqual(contents, ["m2", "m3", "m4", "m5"])

    def test_reset(self):
        self.store.append("a", {"role": "user", "content": "a1"})
        self.store.reset("a")
        self.assertEqual(self.store.get("a"), [])

    def test_get_unknown_session(self):
        self.assertEqual(self.store.get("nope"), [])


if __name__ == "__main__":
    unittest.main()
