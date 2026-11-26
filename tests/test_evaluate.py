"""评测逻辑的纯函数测试：比较与指标计算。"""

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

import evaluation  # noqa: E402


class RowsMatchTest(unittest.TestCase):
    def test_single_value_equal(self):
        self.assertTrue(evaluation.rows_match([(5,)], [(5,)]))

    def test_single_value_different(self):
        self.assertFalse(evaluation.rows_match([(5,)], [(6,)]))

    def test_multi_row_order_insensitive(self):
        self.assertTrue(evaluation.rows_match([("a", 1), ("b", 2)], [("b", 2), ("a", 1)]))

    def test_multi_row_different(self):
        self.assertFalse(evaluation.rows_match([("a", 1)], [("a", 2)]))

    def test_none_values(self):
        self.assertTrue(evaluation.rows_match([(None,)], [(None,)]))


class RowsHitTest(unittest.TestCase):
    def test_extra_columns_still_hit(self):
        # 答案正确但多带了日期/占比等辅助列
        self.assertTrue(evaluation.rows_hit([["2026-11-25", 49]], [[49]]))

    def test_extra_rows_still_hit(self):
        # 问“最多”，Agent 额外给了完整排名
        self.assertTrue(
            evaluation.rows_hit([["二次元", 315], ["摄影", 210]], [["二次元", 315]])
        )

    def test_partial_breakdown_hits(self):
        self.assertTrue(evaluation.rows_hit([[92075, 35721, 26780, 154576]], [[154576]]))

    def test_missing_value_misses(self):
        self.assertFalse(evaluation.rows_hit([[45]], [[49]]))

    def test_multi_row_all_must_hit_distinctly(self):
        expected = [["二次元", 1], ["摄影", 2]]
        self.assertTrue(evaluation.rows_hit([["二次元", 1, 3], ["摄影", 2, 4]], expected))
        self.assertFalse(evaluation.rows_hit([["二次元", 1, 2]], expected))

    def test_none_actual(self):
        self.assertFalse(evaluation.rows_hit(None, [[1]]))


class RefusalTest(unittest.TestCase):
    def test_explicit_refusal(self):
        self.assertTrue(evaluation.is_refusal("可用表里没有登录日志，这个指标算不出来。"))

    def test_answered_with_number_is_not_refusal(self):
        self.assertFalse(evaluation.is_refusal("昨天的日活是 12000。"))


class MetricsTest(unittest.TestCase):
    def test_rates(self):
        records = [
            {"type": "answerable", "used_query": True, "success": True, "matched": True},
            {"type": "answerable", "used_query": True, "success": True, "matched": False},
            {"type": "answerable", "used_query": False, "success": False, "matched": False},
            {"type": "refuse", "used_query": False, "success": False, "matched": True},
            {"type": "refuse", "used_query": True, "success": True, "matched": False},
        ]
        m = evaluation.compute_metrics(records)
        self.assertAlmostEqual(m["tool_call_rate"], 3 / 5)
        self.assertAlmostEqual(m["exec_success_rate"], 3 / 5)
        self.assertAlmostEqual(m["result_match_rate"], 1 / 3)  # 只在 answerable 里算
        self.assertAlmostEqual(m["refusal_correct_rate"], 1 / 2)  # 只在 refuse 里算

    def test_empty_inputs(self):
        m = evaluation.compute_metrics([])
        self.assertEqual(m["tool_call_rate"], 0.0)


class RunEvaluationTest(unittest.TestCase):
    def test_uses_reference_sql_for_expected(self):
        class FakeAgent:
            def run(self, history, question):
                return {
                    "answer": "5",
                    "sql": "SELECT count(*) FROM t",
                    "rows": [(5,)],
                    "columns": ["c"],
                    "trace": [{"tool": "query_database", "args": {}, "result": {"ok": True}}],
                    "rounds": 2,
                }

        questions = [
            {
                "id": "q1",
                "question": "有几行",
                "type": "answerable",
                "reference_sql": "SELECT 5",
            }
        ]
        db = Path(__file__).resolve().parent.parent / "src" / "analytics.db"
        if not db.exists():
            self.skipTest("需要先运行 init_db.py")
        records = evaluation.run_evaluation(FakeAgent(), questions, db)
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0]["success"])
        self.assertTrue(records[0]["matched"])

    def test_refusal_judged_by_answer_not_by_query(self):
        class FakeAgent:
            def run(self, history, question):
                # 先查一下确认数据里没有，再说明算不出来 —— 这是正确行为
                return {
                    "answer": "可用表里没有登录日志，日活算不出来。",
                    "sql": "SELECT count(*) FROM dwd_author",
                    "rows": [[400]],
                    "trace": [{"tool": "query_database", "args": {}, "result": {"ok": True}}],
                    "rounds": 3,
                }

        records = evaluation.run_evaluation(
            FakeAgent(), [{"id": "r1", "question": "日活", "type": "refuse"}], Path("unused.db")
        )
        self.assertTrue(records[0]["matched"])


if __name__ == "__main__":
    unittest.main()
