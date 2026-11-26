"""会话存储：内存实现，带过期与长度上限。

单机演示够用；重启即清空，不作为持久化方案。
"""

import time


class SessionStore:
    def __init__(self, ttl_seconds: int = 1800, max_messages: int = 20, clock=time.monotonic):
        self.ttl_seconds = ttl_seconds
        self.max_messages = max_messages
        self._clock = clock
        self._sessions: dict[str, dict] = {}

    def get(self, session_id: str) -> list[dict]:
        session = self._sessions.get(session_id)
        if session is None:
            return []
        if self._expired(session):
            self._sessions.pop(session_id, None)
            return []
        return list(session["messages"])

    def append(self, session_id: str, message: dict) -> None:
        session = self._sessions.get(session_id)
        if session is None or self._expired(session):
            session = {"messages": [], "updated_at": self._clock()}
            self._sessions[session_id] = session

        session["messages"].append(message)
        if len(session["messages"]) > self.max_messages:
            session["messages"] = session["messages"][-self.max_messages :]
        session["updated_at"] = self._clock()

    def reset(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def _expired(self, session: dict) -> bool:
        return self._clock() - session["updated_at"] > self.ttl_seconds
