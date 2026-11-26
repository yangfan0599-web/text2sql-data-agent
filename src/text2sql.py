"""四版 Prompt 对比实验：Schema 注入能解决什么、不能解决什么。

实验设计（同一组问题，只改 Prompt）：
    V1 裸奔：只给问题，不给表结构
    V2 注入 Schema：给 DDL
    V3 Schema + 安全/规范约束
    V4 在 V3 上再加时间口径、指标口径、SQL 方言

每版生成 SQL 后都会真的执行一次（只读沙箱），
所以输出不只"看起来对不对"，而是"能不能跑通、报什么错"。

运行：
    py src/text2sql.py                # 结果写入 docs/results/
    py src/text2sql.py --no-run       # 只生成 SQL，不做执行校验

注意：
    本实验需要项目根目录的 .env（API_KEY / BASE_URL / MODEL），
    或从环境变量注入，不要把密钥写进代码。
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from sql_runner import DB_PATH, SCHEMA_PATH, clean_sql, execute_sql  # noqa: E402

load_dotenv(BASE_DIR.parent / ".env")

MODEL = os.getenv("MODEL", "deepseek-chat")
_client = None


def get_client() -> OpenAI:
    global _client
    if _client is None:
        api_key = os.getenv("API_KEY")
        if not api_key:
            raise RuntimeError("未读取到 API_KEY，请在项目根目录创建 .env（参考 .env.example）")
        _client = OpenAI(api_key=api_key, base_url=os.getenv("BASE_URL"))
    return _client


def load_schema() -> str:
    """表结构既用于建表，也原样塞进 Prompt —— 一物两用，改一处即可。"""
    return SCHEMA_PATH.read_text(encoding="utf-8")


# ============================================================
# 四个版本的 Prompt
# ============================================================
def build_prompt_v1(question: str, schema: str) -> str:
    """V1 裸奔：什么参照物都不给。预期模型只能瞎猜表名和字段名。"""
    return f"请根据用户的问题写一条 SQL 查询语句。\n\n用户问题：{question}"


def build_prompt_v2(question: str, schema: str) -> str:
    """V2 注入 Schema：把建表语句给模型，让它有参照物。"""
    return f"""你是一个数据仓库 SQL 专家。请根据下面的表结构，把用户的自然语言问题转换成一条 SQL 查询语句。

【表结构】
{schema}

【要求】
只输出 SQL，不要输出任何解释文字，不要用 markdown 代码块包裹。

用户问题：{question}"""


def build_prompt_v3(question: str, schema: str) -> str:
    """V3 加强：在 V2 基础上加安全和命名约束。

    V2 只告诉模型"表长什么样"（结构）；
    V3 还告诉模型"该怎么用"（规范）—— 这是语义层思想的萌芽。
    """
    return f"""你是一个数据仓库 SQL 专家。请根据下面的表结构，把用户的自然语言问题转换成一条 SQL 查询语句。

【表结构】
{schema}

【安全与规范约束】
1. 只允许生成 SELECT 查询，禁止 INSERT / UPDATE / DELETE / DROP / CREATE / ALTER / TRUNCATE。
2. 所有查询必须加 LIMIT，最多返回 1000 行。
3. 时间筛选请使用 dt 字段。注意：dwd_article.dt 表示文章发布时间，dwd_interaction.dt 表示互动发生时间，两者含义不同，不要混用。
4. dwd_author.is_active 是整数类型，1 表示活跃，0 表示不活跃，不要用 'Y'/'N' 或 true/false 比较。
5. 类目字段统一是 cate_name，不要使用 category 等其他名称。

【输出要求】
只输出 SQL，不要输出任何解释文字，不要用 markdown 代码块包裹。SQL 结尾不要加分号。

用户问题：{question}"""


def build_prompt_v4(question: str, schema: str) -> str:
    """V4：V3 + 时间口径 + 指标口径 + 方言声明。

    V3 已经有了结构和安全约束，但实测仍有两类错误：
      - "最近7天"算成了 8 天（口径歧义）
      - MySQL / SQLite 语法随机切换（方言不定）
    这两类都不是"多给表结构"能解决的。

    V4 的做法：把"怎么算"从"让模型推断"改成"直接告诉它"，
    模型只负责识别用哪条口径，不负责自己算日期。
    """
    return f"""你是一个数据仓库 SQL 专家。请根据下面的表结构，把用户的自然语言问题转换成一条 SQL 查询语句。

【表结构】
{schema}

【目标数据库】
SQLite。请严格使用 SQLite 语法：
- 当前日期用 date('now')
- 日期加减用 date('now', '-1 day') 这种形式
- 禁止使用 MySQL 的 date_sub / current_date()，也禁止使用 Hive 的 date_sub(current_date(), n)

【时间口径规范】（必须严格遵守，不要自行推断）
- "今天"    → dt = date('now')
- "昨天"    → dt = date('now', '-1 day')
- "最近7天" → dt >= date('now', '-6 day') AND dt <= date('now')   （含今天在内共 7 天）
- "上周"    → dt >= date('now', '-13 day') AND dt <= date('now', '-7 day')
- "本月"    → dt >= date('now', 'start of month')

【指标口径规范】（必须严格遵守）
- "发文量" = COUNT(*) over dwd_article，不需要去重
- "活跃作者数" = COUNT(DISTINCT author_id) FROM dwd_author WHERE is_active = 1
- "互动量" = SUM(like_cnt + comment_cnt + collect_cnt) FROM dwd_interaction

【其他约束】
1. 只允许生成 SELECT 查询，禁止 INSERT / UPDATE / DELETE / DROP / CREATE / ALTER / TRUNCATE。
2. 所有查询必须加 LIMIT，最多返回 1000 行。
3. 注意区分两个 dt：dwd_article.dt 是文章发布时间，dwd_interaction.dt 是互动发生时间。
4. dwd_author.is_active 是整数，1 = 活跃，0 = 不活跃。
5. 类目字段统一是 cate_name。
6. 不要使用 FULL OUTER JOIN（SQLite 不支持），需要时用 LEFT JOIN 配合 UNION 替代。

【输出要求】
只输出 SQL，不要输出任何解释文字，不要用 markdown 代码块包裹。SQL 结尾不要加分号。

用户问题：{question}"""


VERSIONS = [
    ("V1 裸奔（不给表结构）", build_prompt_v1),
    ("V2 注入 Schema", build_prompt_v2),
    ("V3 Schema + 约束", build_prompt_v3),
    ("V4 Schema + 约束 + 口径规范", build_prompt_v4),
]

QUESTIONS = [
    "昨天二次元类目有多少篇新文章？",          # 单表统计 + 筛选
    "最近7天每天的发文量趋势",                  # 分组 + 时间范围（口径歧义）
    "统计一下摄影类目的活跃作者数",              # 换表 + is_active 的坑
    "最近7天发文量和互动量的关系",              # 多表关联 + 两个同名 dt 的坑
]


def gen_sql(prompt: str) -> str:
    """生成 SQL。temperature=0：生成 SQL 要稳定，不能有随机性。"""
    resp = get_client().chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": "你是数据仓库 SQL 专家，输出简洁准确。"},
            {"role": "user", "content": prompt},
        ],
        temperature=0,
    )
    return resp.choices[0].message.content


def run_experiment(db_path: Path = DB_PATH, do_run: bool = True) -> list[dict]:
    """跑完 4 个问题 × 4 个版本，返回结构化结果。"""
    schema = load_schema()
    results = []

    for q_index, question in enumerate(QUESTIONS, 1):
        for version_name, builder in VERSIONS:
            item = {
                "question_index": q_index,
                "question": question,
                "version": version_name,
                "sql": "",
                "raw": "",
                "ok": None,
                "error_kind": None,
                "error": None,
                "row_count": None,
                "elapsed_ms": None,
            }
            started = time.perf_counter()
            try:
                raw = gen_sql(builder(question, schema))
                item["raw"] = raw
                item["sql"] = clean_sql(raw)
                if do_run:
                    outcome = execute_sql(item["sql"], db_path)
                    item.update(
                        ok=outcome["ok"],
                        error_kind=outcome["error_kind"],
                        error=outcome["error"],
                        row_count=outcome["row_count"],
                    )
            except Exception as exc:  # 模型/网络失败也要留痕，不能伪造结果
                item.update(ok=False, error_kind="llm", error=f"{type(exc).__name__}: {exc}")
            item["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
            results.append(item)
            print(
                f"[Q{q_index}] {version_name:<26} "
                f"{'OK' if item['ok'] else (item['error_kind'] or '-')}"
                f"  {item['elapsed_ms']}ms"
            )
    return results


def summarize(results: list[dict]) -> dict[str, tuple[int, int]]:
    """按版本统计（可执行数, 总数）。

    文档里的数字必须从结果算出来，不能手抄 —— 手抄会漂移，而这张表是整份展示的核心证据。
    """
    counts: dict[str, tuple[int, int]] = {}
    for r in results:
        ok, total = counts.get(r["version"], (0, 0))
        counts[r["version"]] = (ok + (1 if r["ok"] else 0), total + 1)
    return counts


def _fence(text: str) -> str:
    """选比内容里最长反引号串更长的围栏。

    模型输出常自带 ```，固定三反引号会让它提前闭合，把后面的标题吞进代码块。
    """
    return "````" if "```" in text else "```"


def render_markdown(results: list[dict]) -> str:
    """把结果渲染成可读的 Markdown（含汇总表、原始 SQL 与执行状态）。"""
    summary = summarize(results)
    total_ok = sum(ok for ok, _ in summary.values())
    total_all = sum(total for _, total in summary.values())

    lines = [
        "# 四版 Prompt 对比实验 · 原始记录",
        "",
        f"> 生成时间：{datetime.now():%Y-%m-%d %H:%M}　模型：{MODEL}　数据库：SQLite（模拟数仓）",
        "> 执行状态由只读沙箱给出；`OK` 只代表 SQL 能跑通，**不代表口径正确**。",
        "",
        f"**可执行：{total_ok}/{total_all}**",
        "",
        "| 版本 | 可执行 / 总数 |",
        "|---|---|",
    ]
    for version, (ok, total) in summary.items():
        lines.append(f"| {version} | {ok}/{total} |")
    lines.append("")

    for q_index in sorted({r["question_index"] for r in results}):
        rows = [r for r in results if r["question_index"] == q_index]
        lines += [f"## 问题 {q_index}：{rows[0]['question']}", ""]
        for r in rows:
            status = (
                f"✅ 跑通（{r['row_count']} 行）" if r["ok"] else f"❌ {r['error_kind']}"
            )
            lines += [f"### {r['version']} — {status}", ""]
            if r["error"]:
                lines += [f"错误信息：`{r['error']}`", ""]
            fence = _fence(r["sql"])
            lines += [f"{fence}sql", r["sql"] or "-- (空)", fence, ""]
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-run", action="store_true", help="只生成 SQL，不做执行校验")
    parser.add_argument("--out", default=str(BASE_DIR.parent / "docs" / "results"))
    args = parser.parse_args()

    results = run_experiment(do_run=not args.no_run)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    (out_dir / f"experiment-{stamp}.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    md_path = out_dir / f"experiment-{stamp}.md"
    md_path.write_text(render_markdown(results), encoding="utf-8")

    total = len(results)
    ok = sum(1 for r in results if r["ok"])
    print(f"\n完成：{ok}/{total} 条 SQL 执行通过")
    print(f"结果已写入 {md_path}")


if __name__ == "__main__":
    main()
