"""模块可导入性测试：没有密钥时，导入不应该崩溃。

公开仓库里任何人 clone 下来都会先 import，这一步不能依赖 .env。
"""

import os
import subprocess
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"

MODULES = ["main", "prompts", "sql_runner", "init_db", "text2sql"]


class ImportWithoutKeyTest(unittest.TestCase):
    def test_import_does_not_require_api_key(self):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("API_KEY", "OPENAI_API_KEY", "BASE_URL", "MODEL")
        }
        code = (
            f"import sys; sys.path.insert(0, {str(SRC)!r}); "
            f"import {', '.join(MODULES)}; print('ok')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(SRC.parent),
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
