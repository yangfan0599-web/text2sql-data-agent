"""运行评测：真实模型跑 20 条问题，结果写入 docs/eval/。

用法：
    py scripts/evaluate.py                 # 全量
    py scripts/evaluate.py --limit 5       # 先跑前 5 条
    py scripts/evaluate.py --delay 1       # 每条之间停 1 秒，降低触发限流的概率
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from agent import AgentLoop  # noqa: E402
from evaluation import render_markdown, run_evaluation  # noqa: E402
from llm import OpenAICompatibleClient  # noqa: E402
from semantic import load_semantic_layer  # noqa: E402
from sql_runner import DB_PATH, SCHEMA_PATH  # noqa: E402
from tools import build_tools  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--delay", type=float, default=0.0)
    parser.add_argument("--questions", default=str(ROOT / "tests" / "eval" / "questions.json"))
    parser.add_argument("--out-dir", default=str(ROOT / "docs" / "eval"))
    args = parser.parse_args()

    client = OpenAICompatibleClient.from_env()
    if client is None:
        print("未读取到 API_KEY，评测需要真实模型。请先配置 .env。", file=sys.stderr)
        return 2
    if not DB_PATH.exists():
        print(f"数据库不存在：{DB_PATH}，请先运行 py src/init_db.py", file=sys.stderr)
        return 2

    data = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    questions = data["questions"]
    if args.limit:
        questions = questions[: args.limit]

    toolbox = build_tools(DB_PATH, load_semantic_layer(ROOT / "config"), SCHEMA_PATH)
    agent = AgentLoop(client, toolbox, max_rounds=8)

    def progress(index, total, record):
        mark = "✓" if record["matched"] else "✗"
        print(f"[{index}/{total}] {mark} {record['id']} {record['question']}")

    started = time.time()
    if args.delay:
        original_run = agent.run

        def slow_run(history, text):
            result = original_run(history, text)
            time.sleep(args.delay)
            return result

        agent.run = slow_run  # type: ignore[method-assign]

    records = run_evaluation(agent, questions, DB_PATH, progress=progress)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md = render_markdown(records, MODEL_NAME, datetime.now().strftime("%Y-%m-%d %H:%M"))
    md_path = out_dir / f"eval-{stamp}.md"
    md_path.write_text(md, encoding="utf-8")
    (out_dir / f"eval-{stamp}.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    print(f"\n耗时 {time.time() - started:.1f}s，结果已写入 {md_path}")
    return 0


MODEL_NAME = os.getenv("MODEL", "deepseek-chat")

if __name__ == "__main__":
    raise SystemExit(main())
