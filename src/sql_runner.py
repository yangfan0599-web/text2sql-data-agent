"""SQL 清洗与只读执行。

职责边界：
    - clean_sql：把模型输出清洗成一条可执行的 SQL（不信任模型输出）
    - execute_sql：在只读沙箱里执行，返回结构化结果（不信任模型生成的 SQL）

安全设计是三层，缺一不可：
    1. 语句白名单：只接受 SELECT / WITH 开头
    2. SQLite 只读连接：mode=ro，从文件层面禁止写入
    3. authorizer 回调：只放行读操作，PRAGMA / INSERT / DDL 一律拒绝
即使前两层被绕过，第三层也会在 SQLite 引擎内部拦下。
"""

import re
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SCHEMA_PATH = BASE_DIR / "schema.sql"
DB_PATH = BASE_DIR / "analytics.db"

# 默认步数预算。合法但计算量大的查询实测可到数十万步（例如多 CTE 关联约 8 万步），
# 100k 的旧默认会误杀正常查询；500 万步仍能在秒级内截断死循环。
DEFAULT_STEP_BUDGET = 5_000_000

# 单行最大字节数：防止递归复制字符串 / randomblob 这类查询吃光内存
MAX_VALUE_BYTES = 10_000_000

# authorizer 白名单：只允许读表和调用函数
_ALLOWED_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}

# 只有真正的 CTE 开头才算 WITH（"With the following query:" 这类前言不算）
_SQL_START = re.compile(
    r"\bSELECT\b|\bWITH\s+(?:RECURSIVE\s+)?[\w\"`\[\]]+\s*(?:\([^)]*\))?\s+AS\s*\(",
    re.IGNORECASE,
)


def clean_sql(text: str) -> str:
    """从模型输出里抠出 SQL 本体。

    模型常见的三种"杂质"：markdown 代码块、前置解释语、结尾分号。
    注意：模型把解释文字写在 SQL **后面**时，这里不做处理（启发式判断容易误删），
    这类残留会在执行时报语法错，属于"不信任模型输出"的真实形态之一。
    """
    sql = text.strip()

    # 去掉 ```sql / ``` 包裹
    if sql.startswith("```"):
        parts = sql.split("\n", 1)
        sql = parts[1] if len(parts) > 1 else ""
        if sql.rstrip().endswith("```"):
            sql = sql.rstrip()[:-3]

    # 去掉前置解释语：从第一个真正的 SELECT / CTE 开头截取
    match = _SQL_START.search(sql)
    if match:
        sql = sql[match.start():]

    return sql.strip().rstrip(";").strip()


def _fail(kind: str, message: str) -> dict:
    return {
        "ok": False,
        "columns": [],
        "rows": [],
        "row_count": 0,
        "truncated": False,
        "error": message,
        "error_kind": kind,
    }


def execute_sql(
    sql: str,
    db_path: Path,
    max_rows: int = 1000,
    step_budget: int = DEFAULT_STEP_BUDGET,
    allowed_tables: set[str] | None = None,
) -> dict:
    """在只读沙箱中执行一条 SQL。

    allowed_tables 不为 None 时，authorizer 只放行这些表的读操作。
    表级授权放在 SQLite 编译阶段，引号、子查询、逗号连接、CTE 都绕不过去，
    比在字符串里正则匹配表名可靠得多。

    返回 {"ok", "columns", "rows", "row_count", "truncated", "error", "error_kind"}。
    error_kind 取值：blocked / sql / timeout / db / unknown。
    """
    sql = clean_sql(sql)
    if not sql:
        return _fail("blocked", "空 SQL")

    first_token = sql.split(None, 1)[0].upper().lstrip("(")
    if first_token not in ("SELECT", "WITH"):
        return _fail("blocked", f"只允许 SELECT / WITH，实际是 {first_token}")

    db_path = Path(db_path)
    if not db_path.exists():
        return _fail("db", f"数据库不存在：{db_path}")

    try:
        conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        return _fail("db", str(exc))

    try:
        def _authorize(action: int, arg1, arg2, dbname, trigger) -> int:
            if action not in _ALLOWED_ACTIONS:
                return sqlite3.SQLITE_DENY
            if (
                allowed_tables is not None
                and action == sqlite3.SQLITE_READ
                and str(arg1).lower() not in allowed_tables
            ):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        conn.set_authorizer(_authorize)

        # 资源上限：只限制步数不够 —— 递归复制字符串、randomblob 这类查询
        # 每行就能吃掉大量内存，而步数几乎不增长。
        conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_VALUE_BYTES)
        conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)

        # 进度回调：SQLite 每执行约 50 条虚拟机指令调用一次。
        # 累计超过预算就返回非 0，中断查询 —— 挡住递归 CTE 这类死循环。
        spent = {"ops": 0}

        def _guard() -> int:
            spent["ops"] += 50
            return 1 if spent["ops"] > step_budget else 0

        conn.set_progress_handler(_guard, 50)

        cur = conn.execute(sql)
        fetched = cur.fetchmany(max_rows + 1)
        truncated = len(fetched) > max_rows
        rows = [tuple(r) for r in fetched[:max_rows]]
        columns = [d[0] for d in cur.description] if cur.description else []

        return {
            "ok": True,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "error": None,
            "error_kind": None,
        }

    except sqlite3.ProgrammingError as exc:
        # 典型：多条语句、参数不匹配 —— 一律当作策略拒绝
        return _fail("blocked", str(exc))
    except sqlite3.OperationalError as exc:
        msg = str(exc)
        if "interrupted" in msg:
            return _fail("timeout", "查询超出执行步数预算，已中断")
        if "not authorized" in msg:
            return _fail("blocked", msg)
        return _fail("sql", msg)
    except sqlite3.DatabaseError as exc:
        msg = str(exc)
        kind = "blocked" if ("not authorized" in msg or "prohibited" in msg) else "sql"
        return _fail(kind, msg)
    except sqlite3.Error as exc:
        return _fail("unknown", str(exc))
    finally:
        conn.close()
