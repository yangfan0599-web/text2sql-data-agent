"""服务入口：有密钥走真实模型，没有密钥自动进回放模式。

启动：
    uvicorn server:app --app-dir src --reload
"""

import os
from pathlib import Path

from dotenv import load_dotenv

from agent import AgentLoop
from app import create_app
from llm import OpenAICompatibleClient
from replay import load_replay_client
from semantic import load_semantic_layer
from session import SessionStore
from sql_runner import DB_PATH, SCHEMA_PATH
from tools import build_tools

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR.parent / ".env")


def build_default_app():
    if not DB_PATH.exists():
        raise RuntimeError(f"数据库不存在：{DB_PATH}，请先运行 py src/init_db.py")

    layer = load_semantic_layer(BASE_DIR.parent / "config")
    toolbox = build_tools(DB_PATH, layer, SCHEMA_PATH)

    client = OpenAICompatibleClient.from_env()
    replay_mode = client is None or os.getenv("FORCE_REPLAY") == "1"
    if replay_mode:
        client = load_replay_client()

    agent = AgentLoop(client, toolbox, max_rounds=8)
    return create_app(agent, SessionStore(), replay_mode=replay_mode)


app = build_default_app()
