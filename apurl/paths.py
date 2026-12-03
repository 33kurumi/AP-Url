"""路径解析：把「包内只读资源」和「用户数据目录」分开。

打包成 exe 后，`__file__` 指向 PyInstaller 的解压目录（_internal），
用户数据如果也写在那里，找起来很难受。所以：
- 包内资源（词典、角色目录和头像索引）→ 解压目录 data/templates/，只读
- 账号记录与状态 → exe 同级 data/user/<UID>/，可写可备份
- 全局偏好与规则 → data/settings/；旧平铺文件在启动时校验迁移
"""

from __future__ import annotations

import sys
from pathlib import Path


def pkg_root() -> Path:
    return Path(__file__).resolve().parent.parent


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def data_dir() -> Path:
    """用户数据目录。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent / "data"
    return pkg_root() / "data"


def asset(relative: str) -> Path:
    """包内资源路径。"""
    return pkg_root() / relative
