"""回放模式：没有 API key 时，用录制的响应复现完整交互。

为什么需要它：
    公开仓库的访问者不会为了看一眼作品去申请模型密钥。
    回放让 clone 之后立刻能看到完整链路，同时页面明确标注"回放模式"，
    不会把录制结果伪装成实时模型输出。
"""

import json
from pathlib import Path

DEFAULT_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "replay.json"


class ReplayClient:
    def __init__(self, fixtures: dict[str, list[dict]]):
        # 拷贝一份队列，避免多次会话把同一份脚本耗尽后行为不一致
        self._queues = {key: list(value) for key, value in fixtures.items()}

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        question = _last_user_message(messages)
        queue = self._queues.get(question)
        if not queue:
            return {
                "content": (
                    "（回放模式）这个问题没有预置答案。"
                    "配置 API_KEY 后即可对任意问题实时生成。"
                ),
                "tool_calls": [],
            }
        if len(queue) == 1:
            return _copy(queue[0])
        return _copy(queue.pop(0))


def _last_user_message(messages: list[dict]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user":
            return str(message.get("content", "")).strip()
    return ""


def _copy(response: dict) -> dict:
    return json.loads(json.dumps(response, ensure_ascii=False))


def load_replay_client(path: Path = DEFAULT_FIXTURES) -> ReplayClient:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return ReplayClient(data.get("questions", {}))
