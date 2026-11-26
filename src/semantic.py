"""语义层：把业务说法映射到指标、时间口径和维度。

设计要点（来自四版 Prompt 实验的结论）：
    口径必须显式定义，且**按问题检索**后只注入相关的 2~3 条，
    而不是把整份配置塞进 Prompt —— 后者就是 V4 暴露的膨胀天花板。

这里用别名做字符匹配，不引入向量检索：零外部依赖、离线可跑。
代价是说法差异特别大时召回弱，属于已知取舍。
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

# 文件名固定，缺一个就报错，避免"少加载一类还在跑"
_CONFIG_FILES = {
    "metrics.yaml": "metric",
    "time_ranges.yaml": "time_range",
    "dimensions.yaml": "dimension",
}


@dataclass
class SemanticLayer:
    entries: list[dict]

    def search(self, keyword: str, top_k: int = 3) -> list[dict]:
        """按关键词检索口径，返回得分最高的若干条。

        中文提问通常没有空格（"最近7天二次元品类文章的互动量"），
        所以除了按空格切词，还要判断口径名称/别名是否直接出现在问题里。
        """
        text = str(keyword).strip()
        if not text:
            return []
        top_k = max(0, int(top_k))
        if top_k == 0:
            return []
        tokens = [t for t in text.replace("，", " ").replace(",", " ").split() if t]

        scored = []
        for index, entry in enumerate(self.entries):
            score = max(_token_score(token, entry) for token in tokens) if tokens else 0
            score = max(score, _substring_score(text, entry))
            if score:
                scored.append((score, index, entry))

        scored.sort(key=lambda item: (-item[0], item[1]))
        return [entry for _, _, entry in scored[:top_k]]


def _substring_score(text: str, entry: dict) -> int:
    name = str(entry.get("name", ""))
    aliases = [str(a) for a in entry.get("aliases", []) or []]

    if name and name in text:
        return 3
    if any(alias and alias in text for alias in aliases):
        return 2
    return 0


def _token_score(token: str, entry: dict) -> int:
    """名称完全匹配 > 别名命中 > 名称包含。"""
    name = str(entry.get("name", ""))
    aliases = [str(a) for a in entry.get("aliases", []) or []]

    if token == name:
        return 3
    if any(token == alias for alias in aliases):
        return 2
    if any(token in alias for alias in aliases):
        return 2
    if token in name:
        return 1
    return 0


def load_semantic_layer(config_dir: Path) -> SemanticLayer:
    entries: list[dict] = []
    for filename, kind in _CONFIG_FILES.items():
        path = Path(config_dir) / filename
        if not path.exists():
            raise FileNotFoundError(f"缺少语义层配置：{path}")
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or []
        for item in data:
            entries.append({"kind": kind, **item})
    return SemanticLayer(entries)
