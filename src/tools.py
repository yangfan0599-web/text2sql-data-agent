"""Agent 可调用的三个工具。

设计原则：
    1. 表名白名单从 schema.sql 解析，不手写第二份
    2. 表级授权交给 SQLite authorizer（编译期生效），不在字符串里正则猜表名
    3. 任何异常都转成 {"ok": False, "error": ...} 回给模型，让它自己改
"""

import re
from dataclasses import dataclass
from pathlib import Path

from semantic import SemanticLayer
from sql_runner import clean_sql, execute_sql

MAX_ROWS = 200
DEFAULT_TOP_K = 3

_CONSTRAINT_PREFIXES = ("PRIMARY", "CONSTRAINT", "CHECK", "UNIQUE", "FOREIGN", "KEY")

_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)[`\"\]]?\s*\((.*?)\)\s*;",
    re.IGNORECASE | re.DOTALL,
)


def parse_schema(schema_path: Path) -> dict[str, list[dict]]:
    """把建表语句解析成 {表名: [{name, type, comment}]}。"""
    text = Path(schema_path).read_text(encoding="utf-8")
    tables: dict[str, list[dict]] = {}
    for match in _CREATE_TABLE_RE.finditer(text):
        table, body = match.group(1).lower(), match.group(2)
        columns = []
        for raw_line in body.splitlines():
            line, comment = raw_line.strip(), ""
            if "--" in line:
                line, comment = (part.strip() for part in line.split("--", 1))
            if not line:
                continue
            if line.split()[0].upper() in _CONSTRAINT_PREFIXES:
                continue  # 表级约束不是列
            parts = line.split()
            columns.append(
                {
                    "name": parts[0].strip('`"[]'),
                    "type": parts[1].rstrip(",") if len(parts) > 1 else "",
                    "comment": comment,
                }
            )
        tables[table] = columns
    return tables


def _strip_literals_and_comments(sql: str) -> str:
    """去掉字符串字面量和注释，避免把里面的 LIMIT 字样当成真 LIMIT。"""
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:  # 转义的引号
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(" ")
        elif sql.startswith("--", i):
            i = sql.find("\n", i)
            if i == -1:
                break
            out.append(" ")
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _strip_trailing_comment(sql: str) -> str:
    """去掉语句末尾的行注释/块注释，否则追加的 LIMIT 会落在注释里。"""
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            quote, i = ch, i + 1
            while i < n:
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
        elif sql.startswith("--", i):
            end = sql.find("\n", i)
            if end == -1:
                return sql[:i].rstrip()
            i = end
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end == -1:
                return sql[:i].rstrip()
            i = end + 2
            if i >= n:
                return sql[: sql.rfind("/*")].rstrip()
        else:
            i += 1
    return sql


@dataclass
class Toolbox:
    db_path: Path
    layer: SemanticLayer
    tables: dict[str, list[dict]]

    @property
    def allowed_tables(self) -> set[str]:
        return set(self.tables)

    def schemas(self) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": "search_metrics",
                    "description": "检索指标、时间口径、维度定义。写 SQL 前先用它确认业务口径。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "keyword": {"type": "string", "description": "业务词，如『最近7天 发文量』"},
                            "top_k": {"type": "integer", "minimum": 1, "maximum": 5},
                        },
                        "required": ["keyword"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "describe_table",
                    "description": "查看某张表的列名、类型和注释。表名必须来自可用表列表。",
                    "parameters": {
                        "type": "object",
                        "properties": {"table_name": {"type": "string"}},
                        "required": ["table_name"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "query_database",
                    "description": (
                        "在只读沙箱中执行一条 SELECT 查询。"
                        f"只允许访问 {', '.join(sorted(self.tables))}；"
                        f"没有 LIMIT 会自动补 LIMIT {MAX_ROWS}。"
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {"sql": {"type": "string"}},
                        "required": ["sql"],
                    },
                },
            },
        ]

    def call(self, name: str, arguments: dict) -> dict:
        try:
            if name == "search_metrics":
                return self._search_metrics(arguments or {})
            if name == "describe_table":
                return self._describe_table(arguments or {})
            if name == "query_database":
                return self._query_database(arguments or {})
            return {"ok": False, "error": f"未知工具：{name}"}
        except Exception as exc:  # 工具内部异常也不能冒到 Agent 循环外
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---------- 具体工具 ----------
    def _search_metrics(self, args: dict) -> dict:
        keyword = str(args.get("keyword", "")).strip()
        if not keyword:
            return {"ok": False, "error": "keyword 不能为空"}
        try:
            top_k = int(args.get("top_k", DEFAULT_TOP_K))
        except (TypeError, ValueError):
            top_k = DEFAULT_TOP_K
        top_k = max(1, min(5, top_k))

        entries = self.layer.search(keyword, top_k=top_k)
        if not entries:
            return {
                "ok": False,
                "error": f"未检索到与「{keyword}」相关的口径，请换关键词，或说明业务含义后由用户确认",
            }
        return {"ok": True, "entries": entries}

    def _describe_table(self, args: dict) -> dict:
        table = str(args.get("table_name", "")).strip().strip('`"[]').lower()
        if table not in self.tables:
            return {
                "ok": False,
                "error": f"表 {table or '(空)'} 不在白名单。可用表：{', '.join(sorted(self.tables))}",
            }
        return {"ok": True, "table": table, "columns": self.tables[table]}

    def _query_database(self, args: dict) -> dict:
        raw = str(args.get("sql", ""))
        sql = clean_sql(raw)
        if not sql:
            return {"ok": False, "error": "sql 不能为空"}

        first = sql.split(None, 1)[0].upper().lstrip("(")
        if first not in ("SELECT", "WITH"):
            return {"ok": False, "error": f"只允许 SELECT / WITH，实际是 {first}"}

        if not re.search(r"\bLIMIT\b", _strip_literals_and_comments(sql), re.IGNORECASE):
            # 先剥掉末尾注释，避免追加的 LIMIT 落进注释里
            sql = f"{_strip_trailing_comment(sql)} LIMIT {MAX_ROWS}"

        result = execute_sql(
            sql,
            self.db_path,
            max_rows=MAX_ROWS,
            allowed_tables=self.allowed_tables,
        )
        result["sql"] = sql
        error_text = str(result.get("error", ""))
        if not result["ok"] and (
            "not authorized" in error_text
            or "prohibited" in error_text
            or "no such table" in error_text
        ):
            # 无论是越权还是压根不存在，都把可用表回给模型，让它自己改写法
            result["error"] = (
                f"{error_text}。只能访问：{', '.join(sorted(self.tables))}"
            )
        return result


def build_tools(db_path: Path, layer: SemanticLayer, schema_path: Path) -> Toolbox:
    return Toolbox(db_path=Path(db_path), layer=layer, tables=parse_schema(schema_path))
