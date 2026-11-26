"""结果渲染与汇总的测试：归档文件要能在 GitHub 上正确显示，数字不能靠手抄。"""

import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

import text2sql  # noqa: E402


def make_result(question_index=1, version="V1 裸奔", sql="SELECT 1", ok=False, error=None):
    return {
        "question_index": question_index,
        "question": "测试问题",
        "version": version,
        "sql": sql,
        "raw": sql,
        "ok": ok,
        "error_kind": None if ok else "sql",
        "error": error,
        "row_count": 1 if ok else 0,
        "elapsed_ms": 1,
    }


class RenderMarkdownTest(unittest.TestCase):
    def test_fence_longer_than_content_fences(self):
        # V1 的输出里常残留模型自己的 ```，固定三反引号会把后面的标题吞掉
        results = [make_result(sql="SELECT 1\n```\n说明文字")]
        md = text2sql.render_markdown(results)
        self.assertIn("````sql", md)
        self.assertIn("### V1 裸奔", md)

    def test_summary_counts_come_from_results(self):
        results = [
            make_result(version="V1 裸奔", ok=False),
            make_result(version="V1 裸奔", ok=True),
            make_result(version="V2 注入 Schema", ok=True),
        ]
        md = text2sql.render_markdown(results)
        self.assertIn("| V1 裸奔 | 1/2 |", md)
        self.assertIn("| V2 注入 Schema | 1/1 |", md)


class SummarizeTest(unittest.TestCase):
    def test_summarize_groups_by_version_in_order(self):
        results = [
            make_result(version="V1 裸奔", ok=False),
            make_result(version="V2 注入 Schema", ok=True),
            make_result(version="V1 裸奔", ok=True),
        ]
        summary = text2sql.summarize(results)
        self.assertEqual(summary["V1 裸奔"], (1, 2))
        self.assertEqual(summary["V2 注入 Schema"], (1, 1))


if __name__ == "__main__":
    unittest.main()
