"""PulseCast 图形界面的配色、字体与自绘控件。

支持深色（dark）与亮色（light）两套调色板，通过 ``set_palette`` 动态切换。
界面重建前调用 ``sync_module`` 可把最新颜色同步到已 ``from .widgets import``
导入常量的业务模块中。
"""

from __future__ import annotations

import os
import sys
import tkinter as tk
import tkinter.font as tkfont
import tkinter.ttk as ttk
from typing import Any, Callable, Iterable, Sequence

from .dpi import enable_dpi_awareness, system_dpi


def _detect_ui_scale() -> float:
    """当前界面缩放系数：可用环境变量 PULSECAST_UI_SCALE 覆盖（测试/调试用）。"""
    raw = os.environ.get("PULSECAST_UI_SCALE", "").strip()
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return max(1.0, min(3.0, round(value, 4)))
        except ValueError:
            pass
    dpi = system_dpi()
    if dpi:
        return round(max(1.0, min(3.0, dpi / 96.0)), 4)
    return 1.0


# 在读取 DPI 之前先声明进程 DPI 感知，保证 125% / 150% 等缩放下不再被系统位图放大
enable_dpi_awareness()
UI_SCALE = _detect_ui_scale()


def sc(value: float) -> int:
    """把 96 DPI 逻辑像素换算为当前缩放下的物理像素（整数，保证清晰对齐）。"""
    return int(round(value * UI_SCALE))


def scf(value: float) -> float:
    """同 sc，但返回浮点数（用于圆弧半径、线宽等）。"""
    return round(value * UI_SCALE, 3)

# --------------------------------------------------------------------------- 调色板
# 深色保持原控制台配色；亮色为新增的浅色主题，所有 token 在 set_palette 时
# 以同名大写模块常量暴露（如 W.BG / W.CARD / W.ACCENT_TEXT）。
PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "BG": "#080B12",
        "PANEL": "#0E1320",
        "PANEL_2": "#121A2A",
        "CARD": "#101725",
        "CARD_SUB": "#0C1220",
        "CARD_HOVER": "#172033",
        "FIELD_BG": "#0B111D",
        "BORDER": "#1F2A3D",
        "BORDER_LIGHT": "#2C3A54",
        "TEXT": "#F2F6FC",
        "TEXT_SOFT": "#C7D1E2",
        "MUTED": "#8492AA",
        "DIM": "#5C6A82",
        "RED": "#FF4D6D",
        "RED_DARK": "#D93657",
        "ORANGE": "#FF8A4C",
        "GREEN": "#35D6A2",
        "AMBER": "#FFC857",
        "BLUE": "#55A8FF",
        "PURPLE": "#A78BFA",
        # 语义色
        "ACCENT_TEXT": "#FFB3C0",
        "BADGE_BG": "#22141C",
        "URL_FG": "#FFB0BE",
        "URL_OFF": "#7A6A73",
        "INPUT_DISABLED_BG": "#0B1220",
        "SOFT_LABEL": "#93A1B9",
        "SUCCESS_TEXT": "#63E0B6",
        "WARN_TEXT": "#FFCA63",
        "ERROR_TEXT": "#FF7B8E",
        "DIVIDER": "#1A2538",
        "DIVIDER_SOFT": "#1D2A3F",
        "CARD_BORDER": "#1B2639",
        "GRID": "#1C2639",
        "GRID_SOFT": "#151E2E",
        "AXIS": "#28354C",
        "CHART_LABEL": "#63728C",
        "CHART_LABEL_ALT": "#55647C",
        "CHART_EMPTY": "#6B7B95",
        "CHART_EMPTY_HINT": "#3D4A60",
        "CHART_EMPTY_AXIS": "#64738C",
        "TRACK": "#1B2639",
        "TRACK_SOFT": "#243149",
        "HEART_GLOW_1": "#111827",
        "HEART_GLOW_2": "#131926",
        "HEART_IDLE_1": "#33405A",
        "HEART_IDLE_2": "#2C3850",
        "HEART_IDLE_3": "#3C4558",
        "NUM_STALE": "#6C7A92",
        "NUM_OFF": "#3C4A61",
        "UNIT_OFF": "#44536B",
        "ZONE_IDLE": "#4B5A73",
        "ZONE_LIVE": "#FF9BAE",
        "PILL_LIVE_FG": "#FFE3E8",
        "PILL_OFF_FILL": "#141C2B",
        "PILL_OFF_OUTLINE": "#3A475D",
        "PILL_OFF_FG": "#9AA8BF",
        "TIP_ACCENT": "#E8B96A",
        "TIP_MUTED": "#5F6E86",
        "FEED_OK": "#8FDCC4",
        "LOG_BG": "#0A101B",
        "LOG_SELECT": "#2E4060",
        "LOG_TIME": "#5C6B84",
        "LOG_INFO": "#A7B4CA",
        "SWATCH_OUTLINE": "#3B4A65",
        "SWATCH_OUTLINE_HOVER": "#6E82A6",
        "INPUT_ERROR_BORDER": "#8A3145",
        "CHIP_BG": "#0F1726",
        "CHIP_HOVER": "#162033",
        "CHIP_BORDER": "#223049",
        "CHIP_HOVER_BORDER": "#33435F",
        "HISTORY_HOVER": "#131C2D",
        "HISTORY_HOVER_BORDER": "#2E3D57",
        "EMPTY_ICON_1": "#1E2C43",
        "EMPTY_ICON_2": "#263854",
        "EMPTY_FOOT": "#4C5C76",
        "TREND_UP": "#FFB05C",
        "ZONE_RANGE": "#5F6E87",
        "FOOT_TEXT": "#4B5A73",
        "BTN_DISABLED_FILL": "#141C2B",
        "BTN_DISABLED_FG": "#4E5C74",
        "BTN_DISABLED_OUTLINE": "#1B2537",
        "TAB_HOVER_FG": "#D5DEEE",
        "TAB_SELECTED_BG": "#172033",
        "TAB_SELECTED_OUTLINE": "#2D3C56",
        "TAB_SELECTED_FG": "#FFFFFF",
        "TAB_HOVER_BG": "#111927",
        "TAB_DOT_IDLE": "#4C5C77",
        "TAB_TEXT_IDLE": "#8D9BB3",
        "TILE_SELECTED_BG": "#261A27",
        "TILE_SELECTED_TITLE": "#FFFFFF",
        "TILE_SELECTED_SUB": "#D0AEB9",
        "TILE_HOVER_BG": "#162033",
        "TILE_HOVER_OUTLINE": "#33435F",
        "TILE_HOVER_TITLE": "#ECF1FA",
        "TILE_HOVER_SUB": "#8D9BB3",
        "TILE_BG": "#0F1726",
        "TILE_OUTLINE": "#223049",
        "TILE_TITLE": "#D4DDEC",
        "TILE_SUB": "#76859F",
        "PRESET_SELECTED_BG": "#221A28",
        "PRESET_SELECTED_LABEL": "#FFFFFF",
        "PRESET_HOVER_BG": "#151E2F",
        "PRESET_HOVER_OUTLINE": "#33425E",
        "PRESET_BG": "#0E1625",
        "PRESET_OUTLINE": "#1E2A3D",
        "PRESET_LABEL": "#B7C3D8",
        "PILL_UI_BG": "#111827",
        "PILL_UI_OUTLINE": "#222E43",
        "PILL_UI_TEXT": "#D4DDEC",
        "BTN_SECONDARY_FILL": "#172033",
        "BTN_SECONDARY_HOVER": "#202C43",
        "BTN_SECONDARY_PRESS": "#121A2A",
        "BTN_SECONDARY_FG": "#E6EDF8",
        "BTN_SECONDARY_OUTLINE": "#2A3750",
        "BTN_SOFT_FILL": "#151E2F",
        "BTN_SOFT_HOVER": "#1D2A40",
        "BTN_SOFT_PRESS": "#101827",
        "BTN_SOFT_FG": "#DCE6F5",
        "BTN_SOFT_OUTLINE": "#24314A",
        "BTN_GHOST_HOVER": "#151D2D",
        "BTN_GHOST_PRESS": "#101724",
        "BTN_GHOST_FG": "#A9B6CB",
        "BTN_TAB_HOVER": "#121927",
        "BTN_TAB_PRESS": "#0E1523",
        "PRIMARY_FILL": "#FF4D6D",
        "PRIMARY_HOVER": "#FF6482",
        "PRIMARY_PRESS": "#E23A59",
        "BTN_SUCCESS_FILL": "#21B487",
        "BTN_SUCCESS_HOVER": "#2ACB99",
        "BTN_SUCCESS_PRESS": "#19966F",
        "BTN_DANGER_FILL": "#FF4D6D",
        "BTN_DANGER_HOVER": "#FF6482",
        "BTN_DANGER_PRESS": "#E23A59",
        "SWITCH_OFF": "#2A3549",
        "SWITCH_OFF_HOVER": "#33405A",
        "SLIDER_DISABLED": "#3E4B62",
        "SLIDER_KNOB_OFF": "#3A4558",
        "SEG_BG": "#0B111D",
        "SEG_OUTLINE": "#1E2A3D",
        "SEG_HOVER": "#141D2E",
        "SEG_DISABLED": "#3A4558",
        "SEG_DISABLED_FG": "#4F5D74",
        "SEG_FG": "#9AA8C0",
        "SCROLL_THUMB": "#27344B",
        "SCROLL_THUMB_HOVER": "#3C4D6B",
        "SCROLL_THUMB_PRESS": "#4A5D80",
        "TREE_TEXT": "#D6DFEF",
        "TREE_SELECTED_BG": "#3B2030",
        "TREE_SELECTED_FG": "#FFFFFF",
        "TREE_HEAD_BG": "#121B2C",
        "TREE_HEAD_FG": "#93A1B9",
        "TREE_HEAD_ACTIVE_BG": "#19253A",
    },
    "light": {
        "BG": "#EEF2F8",
        "PANEL": "#FFFFFF",
        "PANEL_2": "#F7F9FC",
        "CARD": "#FFFFFF",
        "CARD_SUB": "#F5F8FC",
        "CARD_HOVER": "#E8EEF7",
        "FIELD_BG": "#FFFFFF",
        "BORDER": "#D7E0EC",
        "BORDER_LIGHT": "#BFCBDB",
        "TEXT": "#17212F",
        "TEXT_SOFT": "#334155",
        "MUTED": "#64748B",
        "DIM": "#8B98AA",
        "RED": "#E84563",
        "RED_DARK": "#C93454",
        "ORANGE": "#EE7A3C",
        "GREEN": "#0E9E74",
        "AMBER": "#C98700",
        "BLUE": "#2F7FE0",
        "PURPLE": "#7C5CE0",
        # 语义色
        "ACCENT_TEXT": "#C92A54",
        "BADGE_BG": "#FCE4EA",
        "URL_FG": "#C92A54",
        "URL_OFF": "#98A2B3",
        "INPUT_DISABLED_BG": "#EDF1F7",
        "SOFT_LABEL": "#5F6F85",
        "SUCCESS_TEXT": "#0E9F74",
        "WARN_TEXT": "#B45309",
        "ERROR_TEXT": "#D93657",
        "DIVIDER": "#E2E8F0",
        "DIVIDER_SOFT": "#E5EBF3",
        "CARD_BORDER": "#DCE4EF",
        "GRID": "#E6EDF5",
        "GRID_SOFT": "#EEF2F8",
        "AXIS": "#B7C4D6",
        "CHART_LABEL": "#728199",
        "CHART_LABEL_ALT": "#7C8AA0",
        "CHART_EMPTY": "#6B7B92",
        "CHART_EMPTY_HINT": "#98A6B8",
        "CHART_EMPTY_AXIS": "#78869B",
        "TRACK": "#E3E9F2",
        "TRACK_SOFT": "#E1E8F2",
        "HEART_GLOW_1": "#FEF8F9",
        "HEART_GLOW_2": "#FDF1F3",
        "HEART_IDLE_1": "#C6D0DE",
        "HEART_IDLE_2": "#D2DAE6",
        "HEART_IDLE_3": "#B8C4D5",
        "NUM_STALE": "#78869C",
        "NUM_OFF": "#A6B2C4",
        "UNIT_OFF": "#8B99AD",
        "ZONE_IDLE": "#8493A8",
        "ZONE_LIVE": "#D6335C",
        "PILL_LIVE_FG": "#B4234D",
        "PILL_OFF_FILL": "#EEF2F8",
        "PILL_OFF_OUTLINE": "#C3CFDF",
        "PILL_OFF_FG": "#6B7B92",
        "TIP_ACCENT": "#A15D06",
        "TIP_MUTED": "#6F7F96",
        "FEED_OK": "#0E9F74",
        "LOG_BG": "#F8FAFC",
        "LOG_SELECT": "#D3E2F5",
        "LOG_TIME": "#8B98AB",
        "LOG_INFO": "#475569",
        "SWATCH_OUTLINE": "#C7D2E0",
        "SWATCH_OUTLINE_HOVER": "#93A3B8",
        "INPUT_ERROR_BORDER": "#D93657",
        "CHIP_BG": "#FFFFFF",
        "CHIP_HOVER": "#F1F5FB",
        "CHIP_BORDER": "#D7E0EC",
        "CHIP_HOVER_BORDER": "#B8C6D8",
        "HISTORY_HOVER": "#F1F5FB",
        "HISTORY_HOVER_BORDER": "#B8C6D8",
        "EMPTY_ICON_1": "#D5DFEC",
        "EMPTY_ICON_2": "#C1CFE1",
        "EMPTY_FOOT": "#94A3B8",
        "TREND_UP": "#D97706",
        "ZONE_RANGE": "#64748B",
        "FOOT_TEXT": "#8A97AB",
        "BTN_DISABLED_FILL": "#EDF1F7",
        "BTN_DISABLED_FG": "#A3B0C2",
        "BTN_DISABLED_OUTLINE": "#DEE5EF",
        "TAB_HOVER_FG": "#334155",
        "TAB_SELECTED_BG": "#E7EEF8",
        "TAB_SELECTED_OUTLINE": "#C7D4E6",
        "TAB_SELECTED_FG": "#17212F",
        "TAB_HOVER_BG": "#EEF3FA",
        "TAB_DOT_IDLE": "#A7B4C6",
        "TAB_TEXT_IDLE": "#64748B",
        "TILE_SELECTED_BG": "#FDECEF",
        "TILE_SELECTED_TITLE": "#8C1D3E",
        "TILE_SELECTED_SUB": "#9F5A6B",
        "TILE_HOVER_BG": "#F4F7FB",
        "TILE_HOVER_OUTLINE": "#B9C7D9",
        "TILE_HOVER_TITLE": "#1F2937",
        "TILE_HOVER_SUB": "#64748B",
        "TILE_BG": "#FFFFFF",
        "TILE_OUTLINE": "#D7E0EC",
        "TILE_TITLE": "#334155",
        "TILE_SUB": "#7A889C",
        "PRESET_SELECTED_BG": "#FCE9ED",
        "PRESET_SELECTED_LABEL": "#8C1D3E",
        "PRESET_HOVER_BG": "#F3F6FB",
        "PRESET_HOVER_OUTLINE": "#B9C7D9",
        "PRESET_BG": "#FFFFFF",
        "PRESET_OUTLINE": "#D7E0EC",
        "PRESET_LABEL": "#4F5E73",
        "PILL_UI_BG": "#FFFFFF",
        "PILL_UI_OUTLINE": "#D7E0EC",
        "PILL_UI_TEXT": "#334155",
        "BTN_SECONDARY_FILL": "#FFFFFF",
        "BTN_SECONDARY_HOVER": "#EEF3FA",
        "BTN_SECONDARY_PRESS": "#E4EBF5",
        "BTN_SECONDARY_FG": "#334155",
        "BTN_SECONDARY_OUTLINE": "#CBD5E1",
        "BTN_SOFT_FILL": "#F1F5FB",
        "BTN_SOFT_HOVER": "#E7EEF7",
        "BTN_SOFT_PRESS": "#DFE8F3",
        "BTN_SOFT_FG": "#334155",
        "BTN_SOFT_OUTLINE": "#D2DCEA",
        "BTN_GHOST_HOVER": "#EEF3FA",
        "BTN_GHOST_PRESS": "#E5ECF5",
        "BTN_GHOST_FG": "#5F6F85",
        "BTN_TAB_HOVER": "#EEF3FA",
        "BTN_TAB_PRESS": "#E5ECF5",
        "PRIMARY_FILL": "#E84563",
        "PRIMARY_HOVER": "#F25C77",
        "PRIMARY_PRESS": "#D13A57",
        "BTN_SUCCESS_FILL": "#16A374",
        "BTN_SUCCESS_HOVER": "#1DB584",
        "BTN_SUCCESS_PRESS": "#128C63",
        "BTN_DANGER_FILL": "#E84563",
        "BTN_DANGER_HOVER": "#F25C77",
        "BTN_DANGER_PRESS": "#D13A57",
        "SWITCH_OFF": "#CBD5E1",
        "SWITCH_OFF_HOVER": "#BCC9D9",
        "SLIDER_DISABLED": "#B8C4D5",
        "SLIDER_KNOB_OFF": "#C4CFDD",
        "SEG_BG": "#EDF1F7",
        "SEG_OUTLINE": "#D3DDEA",
        "SEG_HOVER": "#E4ECF6",
        "SEG_DISABLED": "#C3CEDC",
        "SEG_DISABLED_FG": "#A5B1C2",
        "SEG_FG": "#64748B",
        "SCROLL_THUMB": "#C7D2E0",
        "SCROLL_THUMB_HOVER": "#B1C0D4",
        "SCROLL_THUMB_PRESS": "#9FB0C7",
        "TREE_TEXT": "#334155",
        "TREE_SELECTED_BG": "#FADCE3",
        "TREE_SELECTED_FG": "#1F2937",
        "TREE_HEAD_BG": "#EEF3FA",
        "TREE_HEAD_FG": "#5F6F85",
        "TREE_HEAD_ACTIVE_BG": "#E2EAF5",
    },
}

PALETTE_TOKENS: tuple[str, ...] = tuple(PALETTES["dark"].keys())
CURRENT_THEME = "dark"

FONT_UI = "Microsoft YaHei UI"
FONT_NUM = "Bahnschrift"
FONT_MONO = "Cascadia Mono"

PRESET_COLORS = {
    "crimson": ("#FF4D6D", "#FFB05C", "#FF3B6B"),
    "aurora": ("#3DF5D0", "#4EA8FF", "#55F2E0"),
    "sunset": ("#FFC15E", "#FF6B5E", "#FF8A4C"),
    "sakura": ("#FF9BCF", "#FFC59E", "#FF78B7"),
    "violet": ("#C39BFF", "#FF74D4", "#C77DFF"),
    "emerald": ("#86FFB9", "#42E0DB", "#5CF2A7"),
    "gold": ("#F7D774", "#F0A66A", "#FFD166"),
    "mono": ("#FFFFFF", "#D5DFEA", "#8FA0B8"),
}

# 由 set_palette 在模块导入时填充；先声明供类型检查与静态分析使用
BG = PANEL = PANEL_2 = CARD = CARD_SUB = CARD_HOVER = FIELD_BG = ""
BORDER = BORDER_LIGHT = TEXT = TEXT_SOFT = MUTED = DIM = ""
RED = RED_DARK = ORANGE = GREEN = AMBER = BLUE = PURPLE = ""
_BUTTON_KINDS: dict[str, dict[str, Any]] = {}


def _build_button_kinds() -> dict[str, dict[str, Any]]:
    return {
        "primary": {"fill": PRIMARY_FILL, "hover": PRIMARY_HOVER, "press": PRIMARY_PRESS, "fg": "#FFFFFF", "outline": ""},
        "success": {"fill": BTN_SUCCESS_FILL, "hover": BTN_SUCCESS_HOVER, "press": BTN_SUCCESS_PRESS, "fg": "#FFFFFF", "outline": ""},
        "danger": {"fill": BTN_DANGER_FILL, "hover": BTN_DANGER_HOVER, "press": BTN_DANGER_PRESS, "fg": "#FFFFFF", "outline": ""},
        "secondary": {"fill": BTN_SECONDARY_FILL, "hover": BTN_SECONDARY_HOVER, "press": BTN_SECONDARY_PRESS, "fg": BTN_SECONDARY_FG, "outline": BTN_SECONDARY_OUTLINE},
        "soft": {"fill": BTN_SOFT_FILL, "hover": BTN_SOFT_HOVER, "press": BTN_SOFT_PRESS, "fg": BTN_SOFT_FG, "outline": BTN_SOFT_OUTLINE},
        "ghost": {"fill": None, "hover": BTN_GHOST_HOVER, "press": BTN_GHOST_PRESS, "fg": BTN_GHOST_FG, "outline": ""},
        "tab": {"fill": None, "hover": BTN_TAB_HOVER, "press": BTN_TAB_PRESS, "fg": MUTED, "outline": ""},
    }


def set_palette(name: str) -> str:
    """切换当前调色板（dark / light）并刷新模块级颜色常量。"""
    global CURRENT_THEME, _BUTTON_KINDS
    key = name if name in PALETTES else "dark"
    CURRENT_THEME = key
    g = globals()
    for token, value in PALETTES[key].items():
        g[token] = value
    _BUTTON_KINDS = _build_button_kinds()
    return key


def palette_globals() -> dict[str, str]:
    """返回当前调色板的大写 token → 颜色值映射。"""
    data = PALETTES[CURRENT_THEME]
    return {token: data[token] for token in PALETTE_TOKENS}


def sync_module(module: Any) -> None:
    """把当前调色板同步到通过 ``from .widgets import ...`` 导入常量的模块。"""
    for name, value in palette_globals().items():
        if hasattr(module, name):
            setattr(module, name, value)


def ui_font(size: int = 10, weight: str = "normal") -> tuple[str, int, str]:
    return (FONT_UI, size, weight)


def num_font(size: int = 12, weight: str = "bold") -> tuple[str, int, str]:
    return (FONT_NUM, size, weight)


def mono_font(size: int = 9, weight: str = "normal") -> tuple[str, int, str]:
    return (FONT_MONO, size, weight)


# --------------------------------------------------------------------------- 颜色与绘图工具
def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        return 255, 255, 255


def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, int(round(c)))) for c in rgb)


def mix(c1: str, c2: str, t: float) -> str:
    a, b = _hex_to_rgb(c1), _hex_to_rgb(c2)
    return _rgb_to_hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))


def lighten(color: str, amount: float = 0.12) -> str:
    return mix(color, "#FFFFFF", amount)


def darken(color: str, amount: float = 0.12) -> str:
    return mix(color, "#000000", amount)


def round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float, **kw: Any) -> int:
    """在 Canvas 上绘制圆角矩形（平滑多边形）。"""
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=24, **kw)


def setup_styles(root: tk.Misc) -> None:
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    style.configure(
        "Pulse.Vertical.TScrollbar",
        troughcolor=CARD, background=SCROLL_THUMB, darkcolor=SCROLL_THUMB, lightcolor=SCROLL_THUMB,
        bordercolor=CARD, arrowcolor=CARD, relief="flat", width=sc(8), gripcount=0,
    )
    style.map(
        "Pulse.Vertical.TScrollbar",
        background=[("active", SCROLL_THUMB_HOVER), ("pressed", SCROLL_THUMB_PRESS)],
    )
    style.configure(
        "Pulse.Treeview",
        background=FIELD_BG, fieldbackground=FIELD_BG, foreground=TREE_TEXT,
        borderwidth=0, relief="flat", rowheight=sc(26), font=ui_font(9),
    )
    style.map(
        "Pulse.Treeview",
        background=[("selected", TREE_SELECTED_BG)],
        foreground=[("selected", TREE_SELECTED_FG)],
    )
    style.configure(
        "Pulse.Treeview.Heading",
        background=TREE_HEAD_BG, foreground=TREE_HEAD_FG, relief="flat", borderwidth=0,
        font=ui_font(8, "bold"), padding=(sc(6), sc(5)),
    )
    style.map("Pulse.Treeview.Heading", background=[("active", TREE_HEAD_ACTIVE_BG)])
    try:
        style.layout("Pulse.Treeview", [("Pulse.Treeview.treearea", {"sticky": "nswe"})])
    except tk.TclError:
        pass


# --------------------------------------------------------------------------- 渐变图片（PIL 可选）
try:
    from PIL import Image, ImageDraw, ImageTk  # type: ignore

    _PIL_OK = True
except Exception:  # pragma: no cover
    _PIL_OK = False


def gradient_image(width: int, height: int, colors: Sequence[str], radius: int = 10, horizontal: bool = True) -> Any:
    """生成带圆角蒙版的渐变图片，返回 ImageTk.PhotoImage 或 None。"""
    if not _PIL_OK:
        return None
    scale = 2
    w, h = width * scale, height * scale
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = img.load()
    stops = [_hex_to_rgb(c) for c in colors]
    n = len(stops) - 1
    for y in range(h):
        for x in range(w):
            t = (x / max(1, w - 1)) if horizontal else (y / max(1, h - 1))
            if horizontal:
                t = max(0.0, min(1.0, t * 0.75 + (y / max(1, h - 1)) * 0.25))
            pos = t * n
            i = min(n - 1, int(pos))
            f = pos - i
            c0, c1 = stops[i], stops[i + 1]
            px[x, y] = (
                int(c0[0] + (c1[0] - c0[0]) * f),
                int(c0[1] + (c1[1] - c0[1]) * f),
                int(c0[2] + (c1[2] - c0[2]) * f),
                255,
            )
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius * scale, fill=255)
    img.putalpha(mask)
    img = img.resize((width, height), Image.LANCZOS)
    return ImageTk.PhotoImage(img)


def logo_image(size: int = 46) -> Any:
    """生成应用图标的 PIL 图像：渐变圆角方形 + 白色心形；PIL 不可用时返回 None。"""
    if not _PIL_OK:
        return None
    s = 4
    W = size * s
    img = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    px = img.load()
    c1, c2 = _hex_to_rgb("#FF3B6B"), _hex_to_rgb("#FF9A4C")
    for y in range(W):
        for x in range(W):
            t = max(0.0, min(1.0, (x * 0.55 + y * 0.45) / (W - 1)))
            px[x, y] = (
                int(c1[0] + (c2[0] - c1[0]) * t),
                int(c1[1] + (c2[1] - c1[1]) * t),
                int(c1[2] + (c2[2] - c1[2]) * t),
                255,
            )
    mask = Image.new("L", (W, W), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W - 1, W - 1), radius=int(W * 0.28), fill=255)
    img.putalpha(mask)
    d = ImageDraw.Draw(img)

    # 心形：三次贝塞尔曲线（顶部双瓣圆润、中央凹口、底部收尖），比圆+三角更接近标准心形
    def cubic(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float], n: int = 36) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for i in range(n + 1):
            t = i / n
            mt = 1.0 - t
            out.append((
                mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t ** 3 * p3[0],
                mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t ** 3 * p3[1],
            ))
        return out

    segments = (
        ((0.50, 0.86), (0.42, 0.78), (0.09, 0.58), (0.09, 0.35)),
        ((0.09, 0.35), (0.09, 0.19), (0.21, 0.10), (0.35, 0.10)),
        ((0.35, 0.10), (0.43, 0.10), (0.48, 0.14), (0.50, 0.21)),
        ((0.50, 0.21), (0.52, 0.14), (0.57, 0.10), (0.65, 0.10)),
        ((0.65, 0.10), (0.79, 0.10), (0.91, 0.19), (0.91, 0.35)),
        ((0.91, 0.35), (0.91, 0.58), (0.58, 0.78), (0.50, 0.86)),
    )
    pts: list[tuple[float, float]] = []
    for p0, p1, p2, p3 in segments:
        pts.extend(cubic(p0, p1, p2, p3)[:-1])
    cx, cy, k = W * 0.5, W * 0.512, W * 0.84
    poly = [(cx + (x - 0.5) * k, cy + (y - 0.5) * k) for x, y in pts]
    d.polygon(poly, fill=(255, 255, 255, 255))
    img = img.resize((size, size), Image.LANCZOS)
    return img


def make_logo_image(size: int = 46) -> Any:
    """渐变圆角方形 + 白色心形，返回 ImageTk.PhotoImage 或 None。"""
    img = logo_image(size)
    if img is None:
        return None
    return ImageTk.PhotoImage(img)


# --------------------------------------------------------------------------- 按钮
class RoundedButton(tk.Canvas):
    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        kind: str = "primary",
        width: int | None = None,
        height: int = 36,
        font: tuple | None = None,
        bg: str | None = None,
        radius: int | None = None,
        padx: int = 16,
        **kw: Any,
    ):
        self._bg = bg or str(master.cget("bg"))
        self._font = font or ui_font(10, "bold")
        self._auto_width = width is None
        self._padx = sc(padx)
        self._text = text
        self._command = command
        self._state = "normal"
        self._hover = False
        self._pressed = False
        self._kind = kind
        self._selected = False
        height = sc(height)
        if width is None:
            f = tkfont.Font(font=self._font)
            width = f.measure(text) + self._padx * 2 + sc(6)
        else:
            width = sc(width)
        self._height = height
        self._radius = sc(radius) if radius is not None else min(sc(12), height // 2)
        super().__init__(master, width=width, height=height, bg=self._bg, highlightthickness=0, bd=0, cursor="hand2", **kw)
        self._colors = dict(_BUTTON_KINDS.get(kind, _BUTTON_KINDS["primary"]))
        self._apply_kind_colors()
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def _apply_kind_colors(self) -> None:
        base = dict(_BUTTON_KINDS.get(self._kind, _BUTTON_KINDS["primary"]))
        if base["fill"] is None:
            base["fill"] = self._bg
        self._colors = base

    def _draw(self) -> None:
        self.delete("all")
        w = int(self.winfo_reqwidth())
        h = self._height
        c = self._colors
        fill = c["fill"]
        fg = c["fg"]
        outline = c["outline"]
        if self._state == "disabled":
            fill = BTN_DISABLED_FILL if c["fill"] != self._bg else self._bg
            fg = BTN_DISABLED_FG
            outline = BTN_DISABLED_OUTLINE
        elif self._pressed and self._hover:
            fill = c["press"]
        elif self._hover:
            fill = c["hover"]
            if self._kind == "tab" and not self._selected:
                fg = TAB_HOVER_FG
        if self._kind == "tab" and self._selected:
            fill = TAB_SELECTED_BG
            fg = TAB_SELECTED_FG
            outline = TAB_SELECTED_OUTLINE
        if fill and fill != self._bg:
            round_rect(self, 1, 1, w - 1, h - 1, self._radius, fill=fill, outline=outline or fill, width=1)
            if self._kind in ("primary", "success", "danger"):
                # 顶部微弱高光
                round_rect(self, sc(3), sc(2), w - sc(3), h * 0.5, self._radius * 0.6, fill=lighten(fill, 0.10), outline="")
        elif outline:
            round_rect(self, 1, 1, w - 1, h - 1, self._radius, fill=fill, outline=outline, width=1)
        self.create_text(w / 2, h / 2 + 0.5, text=self._text, fill=fg, font=self._font)

    def _on_enter(self, _e: Any) -> None:
        if self._state == "disabled":
            return
        self._hover = True
        self._draw()

    def _on_leave(self, _e: Any) -> None:
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e: Any) -> None:
        if self._state == "disabled":
            return
        self._pressed = True
        self._draw()

    def _on_release(self, e: Any) -> None:
        if self._state == "disabled":
            return
        was = self._pressed
        self._pressed = False
        inside = 0 <= e.x <= self.winfo_reqwidth() and 0 <= e.y <= self._height
        self._hover = inside
        self._draw()
        if was and inside and self._command:
            self._command()

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self._apply_kind_colors()
        self._draw()

    def set_text(self, text: str, kind: str | None = None) -> None:
        if text == self._text and (kind is None or kind == self._kind):
            return
        self._text = text
        if kind:
            self._kind = kind
            self._apply_kind_colors()
        if self._auto_width:
            f = tkfont.Font(font=self._font)
            new_w = f.measure(text) + self._padx * 2 + sc(6)
            if new_w != int(self.winfo_reqwidth()):
                self.configure(width=new_w)
        self._draw()

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._state = "normal" if enabled else "disabled"
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()

    def is_enabled(self) -> bool:
        return self._state != "disabled"

    def is_selected(self) -> bool:
        return bool(self._selected)


# --------------------------------------------------------------------------- 开关
class ToggleSwitch(tk.Canvas):
    def __init__(
        self,
        master: tk.Misc,
        value: bool = False,
        command: Callable[[bool], None] | None = None,
        bg: str | None = None,
        on_color: str | None = None,
    ):
        self._bg = bg or str(master.cget("bg"))
        super().__init__(master, width=sc(44), height=sc(24), bg=self._bg, highlightthickness=0, bd=0, cursor="hand2")
        self.var = tk.BooleanVar(master=self, value=bool(value))
        self._command = command
        self._on_color = on_color or RED
        self._hover = False
        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self._draw()

    def _set_hover(self, value: bool) -> None:
        self._hover = value
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        on = bool(self.var.get())
        track = self._on_color if on else (SWITCH_OFF_HOVER if self._hover else SWITCH_OFF)
        round_rect(self, sc(2), sc(3), sc(42), sc(21), sc(9), fill=track, outline=track)
        cx = sc(32) if on else sc(12)
        self.create_oval(cx - sc(7), sc(5), cx + sc(7), sc(19), fill="#FFFFFF", outline="")
        if on:
            self.create_oval(cx - sc(2), sc(10), cx + sc(2), sc(14), fill=darken(self._on_color, 0.05), outline="")

    def _toggle(self, _e: Any = None) -> None:
        self.var.set(not self.var.get())
        self._draw()
        if self._command:
            self._command(bool(self.var.get()))

    def get(self) -> bool:
        return bool(self.var.get())

    def set(self, value: bool) -> None:
        self.var.set(bool(value))
        self._draw()


# --------------------------------------------------------------------------- 滑块
class RoundSlider(tk.Canvas):
    def __init__(
        self,
        master: tk.Misc,
        value: int = 50,
        from_: int = 0,
        to: int = 100,
        command: Callable[[int], None] | None = None,
        width: int = 280,
        height: int = 28,
        bg: str | None = None,
        accent: str | None = None,
        disabled_color: str | None = None,
    ):
        self._bg = bg or str(master.cget("bg"))
        super().__init__(master, width=sc(width), height=sc(height), bg=self._bg, highlightthickness=0, bd=0, cursor="hand2")
        self._from = int(from_)
        self._to = int(to)
        self._value = int(max(from_, min(to, int(value))))
        self._command = command
        self._accent = accent or RED
        self._disabled_color = disabled_color or SLIDER_DISABLED
        self._disabled = False
        self._hover = False
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._click)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<ButtonRelease-1>", lambda e: self._release())

    def _set_hover(self, v: bool) -> None:
        self._hover = v
        self._draw()

    def _release(self) -> None:
        self._hover = True
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = max(self.winfo_width(), int(self.winfo_reqwidth()))
        h = int(self.winfo_reqheight())
        if w <= 2:
            w = int(self.winfo_reqwidth())
        half = scf(2.5)
        left, right, cy = sc(9), w - sc(9), h / 2
        round_rect(self, left, cy - half, right, cy + half, scf(2.5), fill=TRACK_SOFT, outline="")
        frac = (self._value - self._from) / max(1, self._to - self._from)
        kx = left + (right - left) * frac
        color = self._disabled_color if self._disabled else self._accent
        if kx > left + sc(1):
            round_rect(self, left, cy - half, kx, cy + half, scf(2.5), fill=color, outline="")
        r = scf(7.5) if (self._hover and not self._disabled) else scf(6.5)
        knob_fill = SLIDER_KNOB_OFF if self._disabled else "#FFFFFF"
        self.create_oval(kx - r, cy - r, kx + r, cy + r, fill=knob_fill, outline=color, width=max(2, sc(3)))
        if not self._disabled:
            dot = scf(2.2)
            self.create_oval(kx - dot, cy - dot, kx + dot, cy + dot, fill=color, outline="")

    def _set_from_x(self, x: float, invoke: bool = True) -> None:
        if self._disabled:
            return
        w = max(self.winfo_width(), int(self.winfo_reqwidth()))
        left, right = sc(9), w - sc(9)
        frac = max(0.0, min(1.0, (x - left) / max(1, right - left)))
        val = int(round(self._from + frac * (self._to - self._from)))
        if val != self._value:
            self._value = val
            self._draw()
            if invoke and self._command:
                self._command(val)

    def _click(self, e: Any) -> None:
        self._hover = True
        self._set_from_x(e.x)

    def _drag(self, e: Any) -> None:
        self._set_from_x(e.x)

    def get(self) -> int:
        return int(self._value)

    def set(self, value: int, invoke: bool = False) -> None:
        v = int(max(self._from, min(self._to, int(round(value)))))
        changed = v != self._value
        self._value = v
        self._draw()
        if invoke and changed and self._command:
            self._command(v)

    def set_enabled(self, enabled: bool) -> None:
        self._disabled = not enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()


# --------------------------------------------------------------------------- 分段控件
class SegmentedControl(tk.Canvas):
    def __init__(
        self,
        master: tk.Misc,
        options: Sequence[tuple[str, str]],
        value: str,
        command: Callable[[str], None] | None = None,
        height: int = 34,
        bg: str | None = None,
        accent: str | None = None,
        font: tuple | None = None,
        width: int = 280,
    ):
        self._bg = bg or str(master.cget("bg"))
        super().__init__(master, width=sc(width), height=sc(height), bg=self._bg, highlightthickness=0, bd=0, cursor="hand2")
        self.options = list(options)
        self.value = value
        self._command = command
        self._font = font or ui_font(9, "bold")
        self._accent = accent or RED
        self._hover_idx = -1
        self._disabled = False
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._leave())
        self._draw()

    def _seg_geom(self) -> tuple[float, float, float]:
        w = max(self.winfo_width(), int(self.winfo_reqwidth()))
        pad = scf(3.0)
        seg = (w - pad * 2) / max(1, len(self.options))
        return pad, seg, w

    def _draw(self) -> None:
        self.delete("all")
        if not self.options:
            return
        h = int(self.winfo_reqheight())
        pad, seg, w = self._seg_geom()
        round_rect(self, 0.5, 0.5, w - 0.5, h - 0.5, sc(10), fill=SEG_BG, outline=SEG_OUTLINE, width=1)
        for i, (val, label) in enumerate(self.options):
            x1 = pad + i * seg
            x2 = x1 + seg
            active = val == self.value
            if active:
                fill = SEG_DISABLED if self._disabled else self._accent
                round_rect(self, x1 + sc(1), pad + sc(1), x2 - sc(1), h - pad - sc(1), sc(8), fill=fill, outline=fill)
                fg = "#FFFFFF"
            else:
                if self._hover_idx == i and not self._disabled:
                    round_rect(self, x1 + sc(1), pad + sc(1), x2 - sc(1), h - pad - sc(1), sc(8), fill=SEG_HOVER, outline="")
                fg = SEG_DISABLED_FG if self._disabled else SEG_FG
            self.create_text((x1 + x2) / 2, h / 2 + 0.5, text=label, fill=fg, font=self._font)

    def _click(self, e: Any) -> None:
        if self._disabled:
            return
        _pad, seg, _w = self._seg_geom()
        idx = int((e.x - _pad) // max(1.0, seg))
        idx = max(0, min(len(self.options) - 1, idx))
        val = self.options[idx][0]
        if val != self.value:
            self.value = val
            self._draw()
            if self._command:
                self._command(val)

    def _motion(self, e: Any) -> None:
        _pad, seg, _w = self._seg_geom()
        idx = int((e.x - _pad) // max(1.0, seg))
        idx = max(0, min(len(self.options) - 1, idx))
        if idx != self._hover_idx:
            self._hover_idx = idx
            self._draw()

    def _leave(self) -> None:
        self._hover_idx = -1
        self._draw()

    def set(self, value: str) -> None:
        self.value = value
        self._draw()

    def set_enabled(self, enabled: bool) -> None:
        self._disabled = not enabled
        self.configure(cursor="hand2" if enabled else "arrow")
        self._draw()


# --------------------------------------------------------------------------- 可选卡片
class ChoiceTile(tk.Canvas):
    def __init__(
        self,
        master: tk.Misc,
        title: str,
        subtitle: str,
        value: str,
        command: Callable[[str], None] | None = None,
        width: int = 94,
        height: int = 56,
        bg: str | None = None,
        accent: str | None = None,
    ):
        self._bg = bg or str(master.cget("bg"))
        width, height = sc(width), sc(height)
        super().__init__(master, width=width, height=height, bg=self._bg, highlightthickness=0, bd=0, cursor="hand2")
        self._title = title
        self._subtitle = subtitle
        self.value = value
        self._command = command
        self._selected = False
        self._hover = False
        self._accent = accent or RED
        self._fixed_w = width
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = self._fixed_w
        h = int(self.winfo_reqheight())
        if self._selected:
            fill, outline, title_fg, sub_fg = TILE_SELECTED_BG, self._accent, TILE_SELECTED_TITLE, TILE_SELECTED_SUB
        elif self._hover:
            fill, outline, title_fg, sub_fg = TILE_HOVER_BG, TILE_HOVER_OUTLINE, TILE_HOVER_TITLE, TILE_HOVER_SUB
        else:
            fill, outline, title_fg, sub_fg = TILE_BG, TILE_OUTLINE, TILE_TITLE, TILE_SUB
        round_rect(self, 1, 1, w - 1, h - 1, sc(11), fill=fill, outline=outline, width=1.4 if self._selected else 1)
        self.create_text(w / 2, h / 2 - sc(8), text=self._title, fill=title_fg, font=ui_font(9, "bold"))
        self.create_text(w / 2, h / 2 + sc(10), text=self._subtitle, fill=sub_fg, font=ui_font(7))

    def _click(self, _e: Any) -> None:
        if self._command:
            self._command(self.value)

    def _enter(self, _e: Any) -> None:
        self._hover = True
        self._draw()

    def _leave(self, _e: Any) -> None:
        self._hover = False
        self._draw()

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._draw()

    def is_selected(self) -> bool:
        return bool(self._selected)


# --------------------------------------------------------------------------- 状态胶囊
class StatusPill(tk.Canvas):
    def __init__(self, master: tk.Misc, text: str = "", color: str | None = None, bg: str | None = None, height: int = 30):
        color = color or MUTED
        bg = bg or BG
        height = sc(height)
        super().__init__(master, width=sc(120), height=height, bg=bg, highlightthickness=0, bd=0)
        self._text = text
        self._color = color
        self._height = height
        self._font = ui_font(9, "normal")
        self.set(text, color)

    def set(self, text: str, color: str | None = None) -> None:
        if color:
            self._color = color
        self._text = text
        f = tkfont.Font(font=self._font)
        w = sc(12) + sc(8) + sc(7) + f.measure(text) + sc(13)
        self.configure(width=w)
        self.delete("all")
        h = self._height
        round_rect(self, 1, 1, w - 1, h - 1, (h - 2) / 2, fill=PILL_UI_BG, outline=PILL_UI_OUTLINE, width=1)
        self.create_oval(sc(11), h / 2 - scf(3.5), sc(18), h / 2 + scf(3.5), fill=self._color, outline="")
        self.create_text(sc(25), h / 2 + 0.5, text=text, anchor="w", fill=PILL_UI_TEXT, font=self._font)


# --------------------------------------------------------------------------- 预设配色卡片
class PresetCard(tk.Canvas):
    def __init__(
        self,
        master: tk.Misc,
        preset_id: str,
        label: str,
        colors: Sequence[str],
        command: Callable[[str], None] | None = None,
        width: int = 68,
        height: int = 62,
        bg: str | None = None,
    ):
        self._bg = bg or CARD_SUB
        self._colors = list(colors)
        width, height = sc(width), sc(height)
        super().__init__(master, width=width, height=height, bg=self._bg, highlightthickness=0, bd=0, cursor="hand2")
        self.preset_id = preset_id
        self._label = label
        self._selected = False
        self._hover = False
        self._cw, self._ch = width, height
        self._command = command
        self._img = None
        self._make_art()
        self.bind("<Button-1>", lambda e: self._command and self._command(self.preset_id))
        self.bind("<Enter>", lambda e: self._hover_set(True))
        self.bind("<Leave>", lambda e: self._hover_set(False))
        self._draw()

    def _make_art(self) -> None:
        self._img = gradient_image(self._cw - sc(12), sc(30), self._colors, radius=sc(8), horizontal=True)

    def _hover_set(self, v: bool) -> None:
        self._hover = v
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._cw, self._ch
        if self._selected:
            fill, outline, label_fg = PRESET_SELECTED_BG, RED, PRESET_SELECTED_LABEL
        elif self._hover:
            fill, outline, label_fg = PRESET_HOVER_BG, PRESET_HOVER_OUTLINE, PRESET_LABEL
        else:
            fill, outline, label_fg = PRESET_BG, PRESET_OUTLINE, PRESET_LABEL
        round_rect(self, 1, 1, w - 1, h - 1, sc(11), fill=fill, outline=outline, width=1.5 if self._selected else 1)
        if self._img is not None:
            self.create_image(sc(6), sc(7), image=self._img, anchor="nw")
        else:
            round_rect(self, sc(6), sc(7), w - sc(6), sc(37), sc(8), fill=self._colors[0], outline="")
        # 强调色小点
        self.create_oval(w - sc(17), sc(11), w - sc(11), sc(17), fill=self._colors[2], outline="#FFFFFF")
        self.create_text(w / 2, h - sc(13), text=self._label, fill=label_fg, font=ui_font(8, "bold" if self._selected else "normal"))

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._draw()

    def is_selected(self) -> bool:
        return bool(self._selected)


# --------------------------------------------------------------------------- 标签页按钮
class TabButton(tk.Canvas):
    def __init__(self, master: tk.Misc, text: str, command: Callable[[], None], width: int = 116, height: int = 36, bg: str | None = None):
        bg = bg or BG
        width, height = sc(width), sc(height)
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._text = text
        self._command = command
        self._cw, self._ch = width, height
        self._selected = False
        self._hover = False
        self.bind("<Button-1>", lambda e: self._command())
        self.bind("<Enter>", lambda e: self._hover_set(True))
        self.bind("<Leave>", lambda e: self._hover_set(False))
        self._draw()

    def _hover_set(self, v: bool) -> None:
        self._hover = v
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._cw, self._ch
        if self._selected:
            round_rect(self, 1, 1, w - 1, h - 1, sc(11), fill=TAB_SELECTED_BG, outline=TAB_SELECTED_OUTLINE, width=1)
            self.create_oval(sc(13), h / 2 - sc(3), sc(19), h / 2 + sc(3), fill=RED, outline="")
            self.create_text(sc(25), h / 2 + 0.5, anchor="w", text=self._text, fill=TAB_SELECTED_FG, font=ui_font(9, "bold"))
        else:
            if self._hover:
                round_rect(self, 1, 1, w - 1, h - 1, sc(11), fill=TAB_HOVER_BG, outline="")
            self.create_oval(sc(13), h / 2 - scf(2.5), sc(18), h / 2 + scf(2.5), fill=TAB_DOT_IDLE, outline="")
            self.create_text(sc(25), h / 2 + 0.5, anchor="w", text=self._text, fill=TAB_TEXT_IDLE, font=ui_font(9))

    def set_selected(self, selected: bool) -> None:
        self._selected = bool(selected)
        self._draw()


# --------------------------------------------------------------------------- 滚动容器
class ScrollFrame(tk.Frame):
    def __init__(self, master: tk.Misc, bg: str | None = None, fill_height: bool = False, **kw: Any):
        """fill_height=True 时，内容不足一屏时内部容器会拉伸到视口高度，便于子页纵向铺满。"""
        bg = bg or CARD
        super().__init__(master, bg=bg, **kw)
        self.bg = bg
        self.fill_height = bool(fill_height)
        self._view_w = 0
        self._view_h = 0
        self._win_h = 0
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview, style="Pulse.Vertical.TScrollbar")
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y", padx=(sc(5), 0))
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._cwin = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)

    def _sync_window(self) -> None:
        """按视口高度与内容需求高度调整内部窗口高度，避免出现可拉伸却未撑满的留白。"""
        if not self.fill_height or self._view_h <= 0:
            return
        need = max(self._view_h, self.inner.winfo_reqheight())
        if need != self._win_h:
            self._win_h = need
            self.canvas.itemconfigure(self._cwin, height=need)

    def refresh(self) -> None:
        """重算内部窗口高度与滚动区域；子内容请求尺寸变化但实际尺寸未变时可主动调用。"""
        self._sync_window()
        height = max(1, self.inner.winfo_height(), self.inner.winfo_reqheight(), self._win_h)
        width = max(1, self.inner.winfo_width(), self._view_w)
        self.canvas.configure(scrollregion=(0, 0, width, height))
        self._update_scrollbar(height)

    def _on_inner(self, _e: Any) -> None:
        self._sync_window()
        self.refresh()

    def _on_canvas(self, e: Any) -> None:
        self._view_w, self._view_h = e.width, e.height
        self.canvas.itemconfigure(self._cwin, width=e.width)
        self._sync_window()
        self.refresh()

    def _update_scrollbar(self, content_h: int) -> None:
        view_h = max(1, self.canvas.winfo_height())
        if content_h <= view_h + 2:
            self.vsb.pack_forget()
            self.canvas.yview_moveto(0)
        else:
            if not self.vsb.winfo_ismapped():
                self.vsb.pack(side="right", fill="y", padx=(sc(5), 0))
            first, last = self.canvas.yview()
            self.vsb.set(first, last)

    def scroll(self, units: int) -> None:
        content_h = self.inner.winfo_reqheight()
        if content_h <= self.canvas.winfo_height() + 2:
            return
        self.canvas.yview_scroll(units, "units")


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


# 初始化默认深色调色板
set_palette("dark")
