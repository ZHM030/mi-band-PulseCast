"""配置读写与校验。"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
from pathlib import Path
from typing import Any

from .paths import data_dir
from .themes import DISPLAY_DEFAULTS, normalize_display
from .workout import DEFAULT_PROFILE, validate_profile

BASE_DIR = data_dir()
CONFIG_PATH = BASE_DIR / "pulsecast_config.json"
LEGACY_MAC_PATH = BASE_DIR / "mac.txt"
PLACEHOLDER_MAC = "A1:B2:C3:D4:E5:F6"

# 桌面透明悬浮窗设置：是否显示、窗口置顶、位置锁定、逻辑尺寸与逻辑坐标（None = 首次自动定位）
FLOATING_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "topmost": True,
    "locked": False,
    "width": 360,
    "height": 176,
    "x": None,
    "y": None,
}
FLOATING_MIN_W, FLOATING_MIN_H = 160, 80
FLOATING_MAX_W, FLOATING_MAX_H = 1280, 900

APP_DEFAULTS: dict[str, Any] = {
    "receiver": {
        "mac": "",              # 空字符串 = 自动锁定首个有效的小米手环
        "demo_mode": False,     # 演示模式：用模拟数据驱动页面，便于预览
        "stale_seconds": 30,    # 超过该秒数没有数据则判定信号中断（未开启手环运动模式时约 20 秒上报一次）
    },
    "server": {
        "host": "127.0.0.1",
        "port": 3030,           # 直播显示页面与兼容 /heartrate 文本接口
        "feed_enabled": True,   # 兼容旧版 TXT.TO.HRCounter 的 JSON 心率源
        "feed_port": 2548,
    },
    "display": copy.deepcopy(DISPLAY_DEFAULTS),
    "appearance": {
        "theme": "dark",        # dark | light | system（跟随系统亮色/深色模式）
    },
    "logging": {
        "live_hr": False,       # 是否在运行日志逐条记录实时心率数据（默认关闭，避免淹没关键日志）
    },
    "floating": copy.deepcopy(FLOATING_DEFAULTS),
    "workout": {
        "profile": copy.deepcopy(DEFAULT_PROFILE),  # 年龄 / 身高 / 体重 / 静息心率，用于热量与训练效果估算
    },
}

THEME_MODES = ("dark", "light", "system")

_MAC_HEX = re.compile(r"^[0-9A-F]{12}$")


def normalize_mac(value: Any) -> str:
    """把 MAC 规范为 AA:BB:CC:DD:EE:FF；空字符串表示自动识别；非法返回 None。"""
    if value is None:
        return ""
    s = str(value).strip().upper().replace("-", ":")
    if s == "":
        return ""
    hexonly = re.sub(r"[^0-9A-F]", "", s)
    if len(hexonly) == 12 and _MAC_HEX.match(hexonly):
        return ":".join(hexonly[i:i + 2] for i in range(0, 12, 2))
    return None


def _read_legacy_mac() -> str:
    """首次启动时尝试沿用旧版 mac.txt 中的真实 MAC，忽略示例占位值。"""
    try:
        raw = LEGACY_MAC_PATH.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""
    mac = normalize_mac(raw)
    if mac and mac != PLACEHOLDER_MAC:
        return mac
    return ""


def validate_receiver(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(base or APP_DEFAULTS["receiver"])
    if "mac" in src:
        mac = normalize_mac(src.get("mac"))
        if mac is None:
            raise ValueError("MAC 地址格式不正确，应为 AA:BB:CC:DD:EE:FF 或留空自动识别")
        out["mac"] = mac
    if "demo_mode" in src:
        out["demo_mode"] = bool(src["demo_mode"])
    if "stale_seconds" in src:
        try:
            v = int(round(float(src["stale_seconds"])))
        except (TypeError, ValueError):
            raise ValueError("信号超时时间必须是 5–60 之间的整数秒")
        out["stale_seconds"] = max(5, min(60, v))
    out["mac"] = normalize_mac(out.get("mac", "")) or ""
    return out


def validate_server(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(base or APP_DEFAULTS["server"])
    if "port" in src:
        try:
            port = int(src["port"])
        except (TypeError, ValueError):
            raise ValueError("页面端口必须是 1024–65535 之间的整数")
        if not (1024 <= port <= 65535):
            raise ValueError("页面端口必须是 1024–65535 之间的整数")
        out["port"] = port
    if "feed_port" in src:
        try:
            feed_port = int(src["feed_port"])
        except (TypeError, ValueError):
            raise ValueError("兼容源端口必须是 1024–65535 之间的整数")
        if not (1024 <= feed_port <= 65535):
            raise ValueError("兼容源端口必须是 1024–65535 之间的整数")
        out["feed_port"] = feed_port
    if "feed_enabled" in src:
        out["feed_enabled"] = bool(src["feed_enabled"])
    return out


def validate_appearance(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(base or APP_DEFAULTS["appearance"])
    if "theme" in src:
        theme = str(src.get("theme") or "").strip().lower()
        if theme not in THEME_MODES:
            raise ValueError("界面主题必须是 dark / light / system")
        out["theme"] = theme
    return out


def validate_logging(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(base or APP_DEFAULTS["logging"])
    if "live_hr" in src:
        out["live_hr"] = bool(src["live_hr"])
    return out


def validate_workout(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(base or APP_DEFAULTS["workout"])
    if "profile" in src:
        out["profile"] = validate_profile(src["profile"], out.get("profile"))
    return out


def validate_floating(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """规整桌面悬浮窗配置：开关布尔化，尺寸限制在可用区间，坐标允许 None 或整数。"""
    src = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(base or FLOATING_DEFAULTS)
    for key in ("enabled", "topmost", "locked"):
        if key in src:
            out[key] = bool(src[key])
    for key, (lo, hi) in (("width", (FLOATING_MIN_W, FLOATING_MAX_W)), ("height", (FLOATING_MIN_H, FLOATING_MAX_H))):
        if key in src:
            try:
                if isinstance(src[key], bool):
                    raise ValueError
                n = int(round(float(src[key])))
            except (TypeError, ValueError):
                continue
            out[key] = max(lo, min(hi, n))
    for key in ("x", "y"):
        if key in src:
            v = src[key]
            if v is None or v == "":
                out[key] = None
                continue
            try:
                if isinstance(v, bool):
                    raise ValueError
                out[key] = int(round(float(v)))
            except (TypeError, ValueError):
                continue
    return out


class ConfigManager:
    """线程安全的配置管理器，写入时原子落盘。"""

    def __init__(self, path: Path | str = CONFIG_PATH):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: dict[str, Any] = {}
        self.last_save_error: str | None = None
        self.load()

    def load(self) -> dict[str, Any]:
        with self._lock:
            loaded: dict[str, Any] = {}
            fresh = False
            if self.path.exists():
                try:
                    loaded = json.loads(self.path.read_text(encoding="utf-8-sig"))
                    if not isinstance(loaded, dict):
                        loaded = {}
                except (OSError, ValueError):
                    loaded = {}
            else:
                fresh = True
            data = copy.deepcopy(APP_DEFAULTS)
            try:
                data["receiver"] = validate_receiver(loaded.get("receiver"), data["receiver"])
            except ValueError:
                pass
            try:
                data["server"] = validate_server(loaded.get("server"), data["server"])
            except ValueError:
                pass
            data["display"] = normalize_display(loaded.get("display"))
            try:
                data["appearance"] = validate_appearance(loaded.get("appearance"), data["appearance"])
            except ValueError:
                pass
            try:
                data["logging"] = validate_logging(loaded.get("logging"), data["logging"])
            except ValueError:
                pass
            try:
                data["workout"] = validate_workout(loaded.get("workout"), data["workout"])
            except ValueError:
                pass
            data["floating"] = validate_floating(loaded.get("floating"), data["floating"])
            if fresh and not data["receiver"]["mac"]:
                data["receiver"]["mac"] = _read_legacy_mac()
            self._data = data
            if fresh:
                self.save()
            return copy.deepcopy(self._data)

    def get(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def save(self) -> bool:
        with self._lock:
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            try:
                tmp.write_text(
                    json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
                os.replace(tmp, self.path)
                self.last_save_error = None
                return True
            except OSError as exc:
                self.last_save_error = str(exc)
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                return False

    def update_receiver(self, raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data["receiver"] = validate_receiver(raw, self._data["receiver"])
            self.save()
            return copy.deepcopy(self._data["receiver"])

    def update_server(self, raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data["server"] = validate_server(raw, self._data["server"])
            self.save()
            return copy.deepcopy(self._data["server"])

    def get_display(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data["display"])

    def update_display(self, partial: dict[str, Any], save: bool = True) -> dict[str, Any]:
        """只接受显示配置中的已知字段，未给出的字段保持不变。"""
        with self._lock:
            merged = copy.deepcopy(self._data["display"])
            if isinstance(partial, dict):
                for key in DISPLAY_DEFAULTS:
                    if key in partial:
                        merged[key] = partial[key]
            # 颜色/枚举/数值变化后若不再与预设一致，预设标记为 custom
            # 以现有配置作为回退基准：部分更新中的非法字段保留原值而不是重置为默认
            old = self._data["display"]
            new = normalize_display(merged, base=old)
            if "preset" not in partial:
                from .themes import PRESETS, detect_preset
                pid = new.get("preset")
                preset = PRESETS.get(pid)
                if preset:
                    color_keys = ("primary", "secondary", "accent", "textColor",
                                  "cardColor", "backgroundColor", "bgGradientA",
                                  "bgGradientB", "gradient")
                    if any(new[k] != preset[k] for k in color_keys):
                        new["preset"] = "custom"
                elif pid == "custom":
                    # 手动把颜色改回与某个预设完全一致时，自动重新识别预设
                    new["preset"] = detect_preset(new)
            self._data["display"] = new
            if save:
                self.save()
            return copy.deepcopy(new)

    def reset_display(self) -> dict[str, Any]:
        with self._lock:
            self._data["display"] = copy.deepcopy(DISPLAY_DEFAULTS)
            self.save()
            return copy.deepcopy(self._data["display"])

    def get_appearance(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data["appearance"])

    def update_appearance(self, theme: str) -> dict[str, Any]:
        with self._lock:
            self._data["appearance"] = validate_appearance({"theme": theme}, self._data["appearance"])
            self.save()
            return copy.deepcopy(self._data["appearance"])

    def update_logging(self, partial: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data["logging"] = validate_logging(partial, self._data["logging"])
            self.save()
            return copy.deepcopy(self._data["logging"])

    def get_floating(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data["floating"])

    def update_floating(self, partial: dict[str, Any]) -> dict[str, Any]:
        """局部更新悬浮窗配置（enabled / topmost / locked / width / height / x / y），非法字段忽略。"""
        with self._lock:
            self._data["floating"] = validate_floating(partial, self._data["floating"])
            self.save()
            return copy.deepcopy(self._data["floating"])

    def get_workout(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data["workout"])

    def update_workout_profile(self, raw: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data["workout"] = validate_workout({"profile": raw}, self._data["workout"])
            self.save()
            return copy.deepcopy(self._data["workout"])
