"""开发/免安装入口：python run.py <子命令> ...

装好了 `pip install -e .` 之后也可以直接用 `apurl` 命令。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# runtime\AP-Url.exe 是解释器副本，靠 _pth 配路径（隔离模式），
# 这种模式下 .pth 里的钩子不会自动跑，所以 pywin32 的 dll 目录要手动注册。
try:
    import pywin32_bootstrap  # noqa: F401
except Exception:
    pass

from apurl.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
