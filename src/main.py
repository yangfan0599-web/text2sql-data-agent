"""
最小 LLM 链路验证。

目标：跑通 "HTTP 请求 -> 读配置 -> 调 LLM -> 返回 JSON" 这条链路。
不涉及 SQL 解析和查询执行，只为确认服务骨架和环境配置是通的。
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from openai import OpenAI
from pydantic import BaseModel

# 1. 把项目根目录 .env 里的键值对读进环境变量。
#    显式指定路径，避免"必须在某个目录下启动"的隐式依赖。
#    必须在创建 OpenAI 客户端之前执行，否则读不到 API_KEY。
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR.parent / ".env")

# 2. 配置：从环境变量取值。取不到就是 None，后面会显式报错。
API_KEY = os.getenv("API_KEY")
BASE_URL = os.getenv("BASE_URL")
MODEL = os.getenv("MODEL", "deepseek-chat")

# 3. 客户端。api_key 为 None 时 openai 库会在调用时才报错，
#    所以我们提前拦截，给出更清楚的提示。
client = OpenAI(api_key=API_KEY, base_url=BASE_URL) if API_KEY else None

app = FastAPI(title="Text2SQL DataAgent")


# 4. 请求体模型。FastAPI 靠它自动做参数校验和生成文档。
class AskRequest(BaseModel):
    question: str


# 5. 响应体模型。声明清楚返回什么，前端和测试都好对齐。
class AskResponse(BaseModel):
    question: str
    answer: str
    model: str


@app.post("/ask", response_model=AskResponse)
def ask(req: AskRequest) -> AskResponse:
    # 6. 配置缺失时快速失败，不把问题拖到调用 LLM 那一刻。
    if client is None:
        raise HTTPException(
            status_code=500,
            detail="未读取到 API_KEY，请检查项目根目录下的 .env 文件",
        )

    # 7. 调 LLM。messages 是对话格式，system 定角色，user 传问题。
    completion = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": "你是一个数据领域的助手，回答简洁准确。"},
            {"role": "user", "content": req.question},
        ],
    )

    # 8. 从返回结构里取出文本内容。
    answer = completion.choices[0].message.content

    return AskResponse(question=req.question, answer=answer, model=MODEL)
