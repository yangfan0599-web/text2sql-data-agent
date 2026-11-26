"""语义层的配置加载与检索测试。"""

import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

import semantic  # noqa: E402

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"


class LoadTest(unittest.TestCase):
    def test_loads_three_kinds(self):
        layer = semantic.load_semantic_layer(CONFIG_DIR)
        kinds = {e["kind"] for e in layer.entries}
        self.assertEqual(kinds, {"metric", "time_range", "dimension"})
        self.assertGreaterEqual(len(layer.entries), 10)

    def test_missing_file_raises_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                semantic.load_semantic_layer(Path(tmp))


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.layer = semantic.load_semantic_layer(CONFIG_DIR)

    def test_matches_metric_and_time_together(self):
        names = [e["name"] for e in self.layer.search("最近7天 发文量")]
        self.assertIn("最近7天", names)
        self.assertIn("发文量", names)

    def test_matches_alias(self):
        names = [e["name"] for e in self.layer.search("近一周 文章数")]
        self.assertIn("最近7天", names)
        self.assertIn("发文量", names)

    def test_respects_top_k(self):
        self.assertLessEqual(len(self.layer.search("发文量 互动量 活跃作者", top_k=2)), 2)

    def test_empty_keyword_returns_nothing(self):
        self.assertEqual(self.layer.search("   "), [])

    def test_matches_without_spaces(self):
        # 中文口语没有空格："最近7天二次元品类文章的互动量"
        names = [e["name"] for e in self.layer.search("最近7天二次元品类文章的互动量", top_k=5)]
        self.assertIn("最近7天", names)
        self.assertIn("互动量", names)
        self.assertIn("品类", names)

    def test_top_k_zero_returns_empty(self):
        self.assertEqual(self.layer.search("发文量", top_k=0), [])

    def test_negative_top_k_does_not_slice_from_end(self):
        self.assertEqual(self.layer.search("发文量", top_k=-1), [])

    def test_unrelated_keyword_returns_nothing(self):
        self.assertEqual(self.layer.search("天气怎么样"), [])


if __name__ == "__main__":
    unittest.main()
