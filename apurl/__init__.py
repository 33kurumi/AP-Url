"""AP-Url：蓝色星原抽卡记录读屏采集。"""
__version__ = "0.1.0"

# 便携运行时新增的依赖放在项目内；系统已安装的依赖仍按正常路径加载。
import sys
from pathlib import Path

_packages = Path(__file__).resolve().parent.parent / "runtime" / "packages"
if _packages.is_dir():
    sys.path.insert(0, str(_packages))
