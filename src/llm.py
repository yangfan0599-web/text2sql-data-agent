"""LLM 客户端：真实模型与回放模式共用同一接口。

接口刻意做得极窄（messages + tools → content/tool_calls），
这样 Agent 循环可以在测试里被完全替换掉，不联网、不花钱。
"""

import json
import os
from typing import Protocol

from openai import OpenAI


class LLMClient(Protocol):
    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        """返回 {"content": str | None, "tool_calls": [...]}。"""
        ...


class OpenAICompatibleClient:
    """OpenAI 兼容接口（示例配置用 DeepSeek）。"""

    def __init__(self, api_key: str, base_url: str | None, model: str):
        # 超时与重试写在客户端上，避免一次网络抖动把整轮对话打断
        self._client = OpenAI(api_key=api_key, base_url=base_url, timeout=60, max_retries=1)
        self.model = model

    @classmethod
    def from_env(cls) -> "OpenAICompatibleClient | None":
        api_key = os.getenv("API_KEY")
        if not api_key:
            return None
        return cls(api_key, os.getenv("BASE_URL"), os.getenv("MODEL", "deepseek-chat"))

    def chat(self, messages: list[dict], tools: list[dict]) -> dict:
        response = self._client.chat.completions.create(
            model=self.model,
            messages=messages,
            tools=tools,
            temperature=0,
        )
        message = response.choices[0].message
        calls = []
        for call in message.tool_calls or []:
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {}
            calls.append(
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.function.name, "arguments": json.dumps(arguments, ensure_ascii=False)},
                }
            )
        return {"content": message.content, "tool_calls": calls}
