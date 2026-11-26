"""回放模式：没有 API key 时，用录制的响应复现完整交互。

为什么需要它：
    公开仓库的访问者不会为了看一眼作品去申请模型密钥。
    回放让 clone 之后立刻能看到完整链路，同时页面明确标注"回放模式"，
    不会把录制结果伪装成实时模型输出。

进度怎么算：
    不维护任何"消费游标"。第几步由当前对话的消息推导 ——
    最后一条用户消息之后出现了几条 assistant 消息，就是第几步。
    这样两段对话互不影响，同一个问题重复提问也能从头完整回放。
"""

import json
import re
import unicodedata
from pathlib import Path

DEFAULT_FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "replay.json"

_TRIM = "？?。.！!，,、；;：: "


def normalize_question(text: str) -> str:
    """匹配键归一化：全角转半角、去空白、去首尾标点。"""
    normalized = unicodedata.normalize("NFKC", str(text)).strip()
    normalized = re.sub(r"\s+", "", normalized)
    return normalized.strip(_TRIM)


class ReplayClient:
    def __init__(self, fixtures: dict[str, list[dict]]):
        self._fixtures = {
            normalize_question(key): value for key, value in fixtures.items()
        }

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        question = normalize_question(_last_user_message(messages))
        steps = self._fixtures.get(question)
        if not steps:
            return {
                "content": (
                    "（回放模式）这个问题没有预置答案。"
                    "配置 API_KEY 后即可对任意问题实时生成。"
                ),
                "tool_calls": [],
            }
        index = min(_step_index(messages), len(steps) - 1)
        return _copy(steps[index])


def _last_user_message(messages: list[dict]) -> str:
    for message in reversed(messages):
        if message.get("role") == "user":
            return str(message.get("content", "")).strip()
    return ""


def _step_index(messages: list[dict]) -> int:
    """当前对话已经走了几步：最后一条用户消息之后有几条 assistant 消息。"""
    last_user = max(
        (i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1
    )
    return sum(1 for m in messages[last_user + 1 :] if m.get("role") == "assistant")


def _copy(response: dict) -> dict:
    return json.loads(json.dumps(response, ensure_ascii=False))


def load_replay_client(path: Path = DEFAULT_FIXTURES) -> ReplayClient:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return ReplayClient(data.get("questions", {}))
