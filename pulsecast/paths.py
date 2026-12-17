"""运行路径解析：统一源码运行与打包运行（PyInstaller）的资源、数据目录。"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    """是否运行在 PyInstaller 等打包环境中。"""
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """只读资源目录（web/、pulsecast/assets/ 等）。

    源码运行时为项目根目录；打包后为解包目录（onedir 默认 ``_internal``，
    onefile 为临时解包目录）。
    """
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", None) or Path(sys.executable).resolve().parent)
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    """可写数据目录（pulsecast_config.json、workout_history.json、mac.txt）。

    源码运行时为项目根目录；打包后为可执行文件所在目录（便携数据）。
    """
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent
