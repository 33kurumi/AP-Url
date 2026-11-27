"""开发/免安装入口：python run.py <子命令> ...

装好了 `pip install -e .` 之后也可以直接用 `apurl` 命令。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apurl.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
