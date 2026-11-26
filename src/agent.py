"""Agent 工具调用循环。

契约：
    - 决策权归模型：调用哪个工具、调几次，由它根据工具返回自己决定
    - 约束权归代码：工具内部的只读/白名单/LIMIT 在 tools.py 与 sql_runner.py 里强制
    - 失败不编造：轮次用尽或查询失败时，明确告知用户最后一次错误
"""

import json
import re

from llm import LLMClient
from sql_runner import clean_sql
from tools import Toolbox

SYSTEM_PROMPT = """你是一个数据仓库问数助手，负责把用户的自然语言问题变成可执行的查询，并解读结果。

工作方式：
1. 写 SQL 前先用 search_metrics 检索指标、时间口径、维度定义；不确定字段时用 describe_table 看表结构。
2. 用 query_database 执行查询。只能访问工具说明里列出的表，只允许 SELECT。
3. 查询失败时读错误信息，修正后可以重试。
4. 追问如果没有说明时间和维度，沿用上一个问题里的时间和维度。
5. 时间口径严格使用 search_metrics 返回的表达式。不要把"数据里最新的分区"当成"昨天"或"今天"。
6. 完成查询后必须调用 submit_answer 提交最终回答：
   - answer：中文结论，先给结论再给关键数字，只使用真实查询结果里的数据；
   - supporting_sql：支撑这个结论的那条 SQL，必须与你实际执行过的 SQL 完全一致。
7. 如果无法完成查询，仍然调用 submit_answer，在 answer 里说明原因，不要猜测数字，也不要编造表名或字段。
8. 不要用相同参数重复调用同一个工具；同一类错误连续两次后，直接用 submit_answer 说明原因。
"""

SUBMIT_TOOL = {
    "type": "function",
    "function": {
        "name": "submit_answer",
        "description": (
            "提交最终回答，并声明支撑它的那条 SQL。"
            "这是本轮对话的最后一步，调用后不会再执行其它工具。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "answer": {"type": "string", "description": "给用户看的中文结论"},
                "supporting_sql": {
                    "type": "string",
                    "description": "支撑结论的 SQL，必须与实际执行过的某条完全一致",
                },
            },
            "required": ["answer", "supporting_sql"],
        },
    },
}


class AgentLoop:
    def __init__(self, client: LLMClient, toolbox: Toolbox, max_rounds: int = 8):
        self.client = client
        self.toolbox = toolbox
        self.max_rounds = max_rounds

    def run(self, history: list[dict], user_text: str) -> dict:
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        messages += history
        messages.append({"role": "user", "content": user_text})

        tools = self.toolbox.schemas() + [SUBMIT_TOOL]
        trace: list[dict] = []
        queries: list[dict] = []
        sql = rows = columns = None

        for round_no in range(1, self.max_rounds + 1):
            response = self.client.chat(messages, tools)
            calls = response.get("tool_calls") or []

            if not calls:
                # 没有 submit_answer 就等于没有声明支撑数据：不把上一条查询结果顶上来
                return {
                    "answer": (response.get("content") or "").strip(),
                    "trace": trace,
                    "sql": None,
                    "rows": None,
                    "columns": None,
                    "queries": queries,
                    "rounds": round_no,
                }

            messages.append(
                {
                    "role": "assistant",
                    "content": response.get("content") or "",
                    "tool_calls": calls,
                }
            )

            for call in calls:
                function = call.get("function", {})
                name = function.get("name", "")
                arguments = _parse_arguments(function.get("arguments"))

                if name == "submit_answer":
                    answer = str(arguments.get("answer", "")).strip()
                    sql, rows, columns = _resolve_supporting_sql(
                        arguments.get("supporting_sql"), queries
                    )
                    trace.append(
                        {"tool": name, "args": arguments, "result": {"ok": True}}
                    )
                    return {
                        "answer": answer,
                        "trace": trace,
                        "sql": sql,
                        "rows": rows,
                        "columns": columns,
                        "queries": queries,
                        "rounds": round_no,
                    }

                result = self.toolbox.call(name, arguments)
                trace.append({"tool": name, "args": arguments, "result": result})

                if name == "query_database" and result.get("ok"):
                    queries.append(
                        {
                            "sql": result.get("sql"),
                            "rows": result.get("rows"),
                            "columns": result.get("columns"),
                        }
                    )
                    sql = result.get("sql")
                    rows = result.get("rows")
                    columns = result.get("columns")

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "name": name,
                        "content": json.dumps(result, ensure_ascii=False, default=str),
                    }
                )

        last_error = next(
            (t["result"].get("error") for t in reversed(trace) if t["result"].get("error")),
            "没有可用的错误信息",
        )
        return {
            "answer": (
                f"未能在 {self.max_rounds} 轮内生成可执行查询。"
                f"最后一次错误：{last_error}"
            ),
            "trace": trace,
            "sql": None,
            "rows": None,
            "columns": None,
            "queries": queries,
            "rounds": self.max_rounds,
        }


def _normalize_sql(sql: str) -> str:
    normalized = re.sub(r"\s+", " ", clean_sql(str(sql))).strip().rstrip(";").lower()
    # 工具会自动补 LIMIT，模型声明时通常不带；比较时忽略末尾的 LIMIT
    return re.sub(r"\s+limit\s+\d+\s*$", "", normalized).strip()


def _resolve_supporting_sql(supporting, queries: list[dict]):
    """按模型声明的 supporting_sql 找到对应结果。

    没声明、或声明了但没执行过，一律不返回数据 ——
    模型省略一个字段就能拿到上一条查询结果，正是要避免的"看似可追溯"。
    """
    if not queries or not supporting:
        return None, None, None

    target = _normalize_sql(supporting)
    for query in reversed(queries):  # 同一条 SQL 执行过多次时，取最近一次
        if _normalize_sql(query["sql"]) == target:
            return query["sql"], query["rows"], query["columns"]
    return None, None, None


def _parse_arguments(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
