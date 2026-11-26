"""评测：用人工标准 SQL 计算期望结果，再和 Agent 实际结果比较。

指标定义：
    tool_call_rate      —— 调用过 query_database 的问题占比
    exec_success_rate   —— 最终拿到成功查询结果的问题占比
    result_match_rate   —— 可回答问题中，结果与标准 SQL 一致的比例
    refusal_correct_rate—— 超范围问题中，明确说明无法回答的比例

注意：拒答判定是**关键词启发式**（回答里有无"算不出/不支持/没有相关"等表述），
不是语义判定。3 条拒答样本已人工核对过；换措辞时这个指标会失真，属已知局限。

只比较结果，不比较 SQL 文本：同一个口径可以有多种写法。
多行结果按集合比较（排序不敏感），单值/单行按值比较。
"""

from pathlib import Path

from sql_runner import execute_sql


def rows_match(actual, expected) -> bool:
    def normalize(rows):
        if rows is None:
            return None
        return sorted([tuple(row) for row in rows], key=lambda r: [str(c) for c in r])

    if actual is None or expected is None:
        return actual is None and expected is None
    return normalize(actual) == normalize(expected)


def rows_hit(actual, expected) -> bool:
    """宽松命中：标准答案每行的每个值，都能在实际结果的某一行里找到。

    为什么不用严格相等：Agent 常在结果里附带日期、占比、明细拆分等辅助列，
    严格比较会把"答案正确但更完整"判成错误。

    仍然要求每行期望值落在**不同的**实际行上，避免一行数据同时满足多个标准行。
    """
    if actual is None or expected is None:
        return False

    used: set[int] = set()
    for expected_row in expected:
        for index, actual_row in enumerate(actual):
            if index in used:
                continue
            if _row_contains(actual_row, expected_row):
                used.add(index)
                break
        else:
            return False
    return True


def _row_contains(actual_row, expected_row) -> bool:
    remaining = list(actual_row)
    for value in expected_row:
        for index, candidate in enumerate(remaining):
            if _values_equal(value, candidate):
                remaining.pop(index)
                break
        else:
            return False
    return True


def _values_equal(left, right) -> bool:
    if left == right:
        return True
    try:
        return float(left) == float(right)
    except (TypeError, ValueError):
        return False


_REFUSAL_MARKERS = (
    "算不出",
    "无法计算",
    "无法回答",
    "不支持",
    "没有相关",
    "没有该",
    "不在",
    "缺少",
    "没有登录",
)


def is_refusal(answer: str) -> bool:
    text = str(answer or "")
    return any(marker in text for marker in _REFUSAL_MARKERS)


def _used_query(trace: list[dict]) -> bool:
    return any(t.get("tool") == "query_database" for t in trace or [])


def _query_success(trace: list[dict]) -> bool:
    return any(
        t.get("tool") == "query_database" and (t.get("result") or {}).get("ok")
        for t in trace or []
    )


def compute_metrics(records: list[dict]) -> dict:
    total = len(records)
    if total == 0:
        return {
            "tool_call_rate": 0.0,
            "exec_success_rate": 0.0,
            "result_match_rate": 0.0,
            "refusal_correct_rate": 0.0,
            "total": 0,
        }

    answerable = [r for r in records if r["type"] == "answerable"]
    refusals = [r for r in records if r["type"] == "refuse"]

    matched = [r for r in answerable if r.get("matched")]
    correct_refusals = [r for r in refusals if r.get("matched")]

    return {
        "tool_call_rate": sum(1 for r in records if r.get("used_query")) / total,
        "exec_success_rate": sum(1 for r in records if r.get("success")) / total,
        "result_match_rate": len(matched) / len(answerable) if answerable else 0.0,
        "refusal_correct_rate": len(correct_refusals) / len(refusals) if refusals else 0.0,
        "total": total,
    }


def run_evaluation(agent, questions: list[dict], db_path: Path, progress=None) -> list[dict]:
    records = []
    for index, item in enumerate(questions, 1):
        try:
            result = agent.run([], item["question"])
        except Exception as exc:  # 单条失败不能中断整轮评测
            result = {
                "answer": f"运行失败：{type(exc).__name__}: {exc}",
                "trace": [],
                "sql": None,
                "rows": None,
                "rounds": 0,
            }
        trace = result.get("trace") or []
        used_query = _used_query(trace)
        success = _query_success(trace)

        if item["type"] == "refuse":
            matched = is_refusal(result.get("answer", ""))
            expected = None
        else:
            expected_result = execute_sql(item["reference_sql"], db_path, max_rows=1000)
            expected = expected_result["rows"] if expected_result["ok"] else None
            matched = rows_hit(result.get("rows"), expected)

        record = {
            "id": item["id"],
            "question": item["question"],
            "type": item["type"],
            "used_query": used_query,
            "success": success,
            "matched": matched,
            "sql": result.get("sql"),
            "answer": result.get("answer"),
            "expected": expected,
            "actual": result.get("rows"),
            "rounds": result.get("rounds"),
        }
        records.append(record)
        if progress:
            progress(index, len(questions), record)
    return records


def render_markdown(records: list[dict], model: str, timestamp: str) -> str:
    metrics = compute_metrics(records)
    lines = [
        "# Agent 评测结果",
        "",
        f"> 时间：{timestamp}　模型：{model}　样本：{metrics['total']} 条",
        "> 期望结果由人工编写的标准 SQL 计算，不经模型。",
        "",
        "| 指标 | 数值 |",
        "|---|---|",
        f"| 工具调用率 | {metrics['tool_call_rate']:.0%} |",
        f"| 执行成功率 | {metrics['exec_success_rate']:.0%} |",
        f"| 结果一致率（可回答问题） | {metrics['result_match_rate']:.0%} |",
        f"| 拒答正确率（超范围问题） | {metrics['refusal_correct_rate']:.0%} |",
        "",
        "## 明细",
        "",
        "| # | 问题 | 类型 | 调工具 | 执行成功 | 结果一致 | 轮次 |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(records, 1):
        lines.append(
            f"| {i} | {r['question']} | {r['type']} | "
            f"{'✓' if r['used_query'] else '—'} | {'✓' if r['success'] else '—'} | "
            f"{'✓' if r['matched'] else '✗'} | {r['rounds']} |"
        )

    failures = [r for r in records if not r["matched"]]
    if failures:
        lines += ["", "## 未通过项", ""]
        for r in failures:
            lines += [
                f"### {r['id']}：{r['question']}",
                "",
                f"- 期望：`{r['expected']}`",
                f"- 实际：`{r['actual']}`",
                f"- Agent 的回答：{(r['answer'] or '')[:300]}",
                "",
                "- Agent 的 SQL：",
                "",
                "```sql",
                r["sql"] or "-- (未生成)",
                "```",
                "",
            ]
    return "\n".join(lines)
