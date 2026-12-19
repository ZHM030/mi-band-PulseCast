"""主题预设、显示配置默认值与校验规则。"""

from __future__ import annotations

import copy
import re
from typing import Any

PRESET_ORDER = [
    "crimson",
    "aurora",
    "sunset",
    "sakura",
    "violet",
    "emerald",
    "gold",
    "mono",
]

# 每套预设给出主色、渐变终点色、强调色、文字色、卡片底色和背景建议色。
PRESETS: dict[str, dict[str, Any]] = {
    "crimson": {
        "label": "绯红脉冲",
        "primary": "#FF4D6D",
        "secondary": "#FFB05C",
        "accent": "#FF3B6B",
        "textColor": "#FFFFFF",
        "cardColor": "#100A14",
        "backgroundColor": "#0D0710",
        "bgGradientA": "#210B16",
        "bgGradientB": "#0A0F20",
        "gradient": True,
    },
    "aurora": {
        "label": "极光青蓝",
        "primary": "#3DF5D0",
        "secondary": "#4EA8FF",
        "accent": "#55F2E0",
        "textColor": "#F4FCFF",
        "cardColor": "#071521",
        "backgroundColor": "#05101A",
        "bgGradientA": "#06212B",
        "bgGradientB": "#071426",
        "gradient": True,
    },
    "sunset": {
        "label": "落日熔金",
        "primary": "#FFC15E",
        "secondary": "#FF6B5E",
        "accent": "#FF8A4C",
        "textColor": "#FFF9F0",
        "cardColor": "#1A100B",
        "backgroundColor": "#160C08",
        "bgGradientA": "#2B170B",
        "bgGradientB": "#180B14",
        "gradient": True,
    },
    "sakura": {
        "label": "樱粉柔光",
        "primary": "#FF9BCF",
        "secondary": "#FFC59E",
        "accent": "#FF78B7",
        "textColor": "#FFF7FB",
        "cardColor": "#1B0E18",
        "backgroundColor": "#170B13",
        "bgGradientA": "#2B1220",
        "bgGradientB": "#151126",
        "gradient": True,
    },
    "violet": {
        "label": "霓虹紫夜",
        "primary": "#C39BFF",
        "secondary": "#FF74D4",
        "accent": "#C77DFF",
        "textColor": "#FCF5FF",
        "cardColor": "#120A20",
        "backgroundColor": "#0D0718",
        "bgGradientA": "#1E0D3A",
        "bgGradientB": "#0B102A",
        "gradient": True,
    },
    "emerald": {
        "label": "森野极光",
        "primary": "#86FFB9",
        "secondary": "#42E0DB",
        "accent": "#5CF2A7",
        "textColor": "#F2FFF8",
        "cardColor": "#071711",
        "backgroundColor": "#05110D",
        "bgGradientA": "#0A2A1E",
        "bgGradientB": "#071A22",
        "gradient": True,
    },
    "gold": {
        "label": "黑金典雅",
        "primary": "#F7D774",
        "secondary": "#F0A66A",
        "accent": "#FFD166",
        "textColor": "#FFFAEE",
        "cardColor": "#151008",
        "backgroundColor": "#100C07",
        "bgGradientA": "#241B0C",
        "bgGradientB": "#120E09",
        "gradient": True,
    },
    "mono": {
        "label": "纯白极简",
        "primary": "#FFFFFF",
        "secondary": "#D5DFEA",
        "accent": "#FFFFFF",
        "textColor": "#FFFFFF",
        "cardColor": "#0D1017",
        "backgroundColor": "#0A0C11",
        "bgGradientA": "#1B2130",
        "bgGradientB": "#0B0D13",
        "gradient": False,
    },
}

LAYOUTS = ["glass", "overlay", "minimal", "solo", "ring", "ecg"]
LAYOUT_LABELS = {
    "glass": "玻璃卡片",
    "overlay": "纯净叠加",
    "minimal": "极简数字",
    "solo": "纯数字",
    "ring": "能量光环",
    "ecg": "心电监护",  # 版式标识沿用 ecg 以兼容既有配置
}
FONT_FAMILIES = ["modern", "serif", "mono", "rounded"]
FONT_LABELS = {
    "modern": "现代无衬线",
    "serif": "优雅衬线",
    "mono": "等宽数字",
    "rounded": "圆润亲和",
}
BACKGROUND_MODES = ["transparent", "solid", "gradient"]
BG_LABELS = {
    "transparent": "透明",
    "solid": "纯色",
    "gradient": "渐变",
}

DISPLAY_DEFAULTS: dict[str, Any] = {
    "preset": "crimson",
    "layout": "glass",
    "primary": "#FF4D6D",
    "secondary": "#FFB05C",
    "accent": "#FF3B6B",
    "textColor": "#FFFFFF",
    "cardColor": "#100A14",
    "gradient": True,
    "gradientAngle": 115,
    "fontScale": 100,
    "fontFamily": "modern",
    "showHeart": True,
    "showData": True,
    "showUnit": True,
    "showLabel": True,
    "showWave": True,
    "showZone": True,
    "showStatus": True,
    "animate": True,
    "glow": 65,
    "backgroundMode": "transparent",
    "backgroundColor": "#0D0710",
    "bgGradientA": "#210B16",
    "bgGradientB": "#0A0F20",
    "backgroundOpacity": 100,
    "cardOpacity": 72,
    "borderGlow": True,
}

COLOR_KEYS = [
    "primary",
    "secondary",
    "accent",
    "textColor",
    "cardColor",
    "backgroundColor",
    "bgGradientA",
    "bgGradientB",
]
BOOL_KEYS = [
    "gradient",
    "showHeart",
    "showData",
    "showUnit",
    "showLabel",
    "showWave",
    "showZone",
    "showStatus",
    "animate",
    "borderGlow",
]
INT_RANGES = {
    "gradientAngle": (0, 180),
    "fontScale": (70, 150),
    "glow": (0, 100),
    "backgroundOpacity": (0, 100),
    "cardOpacity": (0, 100),
}
ENUM_KEYS = {
    "layout": LAYOUTS,
    "fontFamily": FONT_FAMILIES,
    "backgroundMode": BACKGROUND_MODES,
}

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def normalize_hex(value: Any, fallback: str = "#FFFFFF") -> str:
    """把颜色值规范为 #RRGGBB 大写形式，非法值返回 fallback。"""
    if not isinstance(value, str):
        return fallback
    m = _HEX_RE.match(value.strip())
    if not m:
        return fallback
    h = m.group(1).upper()
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return "#" + h


def clamp_int(value: Any, lo: int, hi: int, fallback: int) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError
        n = int(round(float(value)))
    except (TypeError, ValueError):
        return fallback
    return max(lo, min(hi, n))


def normalize_display(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """将任意字典规范为合法的完整显示配置。

    base 为可选的现有合法配置：raw 中缺失或非法的字段会保留 base 中的值，
    而不是回落到全局默认值（用于局部更新时避免把已有配置冲掉）。
    """
    defaults = copy.deepcopy(DISPLAY_DEFAULTS)
    if isinstance(base, dict):
        defaults.update(copy.deepcopy(base))
    if not isinstance(raw, dict):
        return defaults
    out = copy.deepcopy(defaults)
    for key in COLOR_KEYS:
        if key in raw:
            out[key] = normalize_hex(raw[key], defaults[key])
    for key, (lo, hi) in INT_RANGES.items():
        if key in raw:
            out[key] = clamp_int(raw[key], lo, hi, defaults[key])
    for key, choices in ENUM_KEYS.items():
        if key in raw and raw[key] in choices:
            out[key] = raw[key]
    for key in BOOL_KEYS:
        if key in raw and isinstance(raw[key], bool):
            out[key] = raw[key]
    preset = raw.get("preset", defaults["preset"])
    if isinstance(preset, str) and (preset == "custom" or preset in PRESETS):
        out["preset"] = preset
    else:
        out["preset"] = defaults["preset"]
    return out


def detect_preset(display: dict[str, Any]) -> str:
    """根据配色字段识别当前显示配置对应的预设，无法匹配时返回 "custom"。"""
    keys = ("primary", "secondary", "accent", "textColor", "cardColor",
            "backgroundColor", "bgGradientA", "bgGradientB", "gradient")
    for pid in PRESET_ORDER:
        p = PRESETS[pid]
        if all(display.get(k) == p[k] for k in keys):
            return pid
    return "custom"


def apply_preset(display: dict[str, Any], preset_id: str) -> dict[str, Any]:
    """在现有显示配置上应用一套配色预设，保留版式、字号等偏好。"""
    preset = PRESETS.get(preset_id)
    d = normalize_display(display, base=display if isinstance(display, dict) else None)
    if not preset:
        return d
    for key in ("primary", "secondary", "accent", "textColor", "cardColor",
                "backgroundColor", "bgGradientA", "bgGradientB", "gradient"):
        d[key] = preset[key]
    d["preset"] = preset_id
    return d


def preset_public() -> list[dict[str, Any]]:
    """返回给前端/界面使用的预设列表。"""
    items = []
    for pid in PRESET_ORDER:
        p = PRESETS[pid]
        items.append({"id": pid, **{k: p[k] for k in (
            "label", "primary", "secondary", "accent", "textColor",
            "cardColor", "backgroundColor", "bgGradientA", "bgGradientB", "gradient")}})
    return items
