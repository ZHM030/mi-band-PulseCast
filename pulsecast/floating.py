"""桌面透明悬浮窗：显示实时心率，样式跟随网页展示配置。

实现要点：
- Windows 下为无边框置顶 Toplevel 启用 WS_EX_LAYERED，通过 UpdateLayeredWindow 提交逐像素
  Alpha 的 RGBA 画面：透明区域与柔和投影都是真正的半透明像素，不再依赖色键（-transparentcolor），
  因此文字、圆角、环形与曲线边缘均保持平滑抗锯齿，没有黑边；非 Windows 平台回退为色键透明。
- 画面由 Pillow 2x 超采样绘制并按预乘 Alpha 缩放，支持网页端全部 6 种展示版式（玻璃卡片 /
  纯净叠加 / 极简数字 / 纯数字 / 能量光环 / 心电监护），读取网页显示配置中的配色、渐变、字号、
  字体、背景与元素开关，桌面控制台或页面编辑器修改样式后立即同步。
- 鼠标悬停在悬浮窗上时，右上角显示“置顶 / 锁定”快捷按钮，右下角显示缩放手柄；
  未锁定时按住任意位置拖动可移动位置，拖动手柄可调整大小，锁定后禁止移动与缩放。
- Windows 下悬停、点击与拖拽由 16 ms 定时轮询系统光标位置与按键状态驱动（不依赖
  分层窗口的像素级命中测试，透明版式的透明区域也能稳定悬停、点击按钮与拖拽手柄），
  提交分层画面时把 Alpha 下限抬到 1/255，避免点击穿透到桌面；其他平台仍用 Tk 事件。
- 多显示器：位置限制、拖动与配置恢复以整个虚拟桌面（所有显示器合并范围，可为负坐标）
  为边界，悬浮窗可从主屏拖到任意一块副屏，并至少保留 48 逻辑像素可见。
"""

from __future__ import annotations

import copy
import math
import os
import sys
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Sequence

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk

from .chart import smooth_steps, split_segments
from .config import (
    FLOATING_DEFAULTS,
    FLOATING_MAX_H,
    FLOATING_MAX_W,
    FLOATING_MIN_H,
    FLOATING_MIN_W,
    validate_floating,
)
from .themes import normalize_display
from .widgets import UI_SCALE, sc

KEY_COLOR = "#010203"          # 非 Windows 回退用的透明色键（不出现在任何主题配色中）
WINDOW_ALPHA = 0.96            # 色键回退模式下的整体透明度
TOOLBAR_MARGIN = 7.0
TOOLBAR_H = 22.0
TOOLBAR_W = 44.0
TOOLBAR_GAP = 4.0
GRIP_SIZE = 20.0


# =========================================================================== Windows 逐像素透明分层窗口
_WIN32_LAYERED_READY = False
if sys.platform == "win32":
    try:
        import ctypes
        from ctypes import wintypes

        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

        class _BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
            ]

        class _BLENDFUNCTION(ctypes.Structure):
            _fields_ = [
                ("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte),
            ]

        _user32.GetDC.restype = wintypes.HDC
        _user32.GetDC.argtypes = [wintypes.HWND]
        _user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        _user32.GetAncestor.restype = wintypes.HWND
        _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        _user32.GetWindowLongW.restype = ctypes.c_long
        _user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        _user32.SetWindowLongW.restype = ctypes.c_long
        _user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        _user32.UpdateLayeredWindow.restype = wintypes.BOOL
        _user32.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            ctypes.POINTER(wintypes.SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
            wintypes.DWORD, ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
        ]
        _gdi32.CreateCompatibleDC.restype = wintypes.HDC
        _gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        _gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        _gdi32.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        _gdi32.SelectObject.restype = wintypes.HGDIOBJ
        _gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        _gdi32.DeleteDC.argtypes = [wintypes.HDC]
        _user32.GetCursorPos.restype = wintypes.BOOL
        _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        _user32.GetAsyncKeyState.restype = ctypes.c_short
        _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        _user32.GetSystemMetrics.restype = ctypes.c_int
        _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        _WIN32_LAYERED_READY = True
    except Exception:  # noqa: BLE001
        _WIN32_LAYERED_READY = False

_WS_EX_LAYERED = 0x00080000
_GWL_EXSTYLE = -20
_GA_ROOT = 2
_ULW_ALPHA = 0x02
_AC_SRC_OVER = 0x00
_AC_SRC_ALPHA = 0x01


def _layered_hwnd(win: tk.Misc) -> int | None:
    """取 Tk 顶层窗口真正承载 WS_EX_LAYERED 的外层 HWND。"""
    if not _WIN32_LAYERED_READY:
        return None
    try:
        wid = int(win.winfo_id())
        root = _user32.GetAncestor(wid, _GA_ROOT)
        hwnd = int(root or wid)
        ex = int(_user32.GetWindowLongW(hwnd, _GWL_EXSTYLE))
        if not (ex & _WS_EX_LAYERED):
            _user32.SetWindowLongW(hwnd, _GWL_EXSTYLE, ex | _WS_EX_LAYERED)
        return hwnd
    except Exception:  # noqa: BLE001
        return None


def _premultiplied_bgra(img: Image.Image) -> bytes:
    """RGBA（直通 Alpha）转预乘 Alpha 的 BGRA 字节流，供 UpdateLayeredWindow 使用。"""
    r, g, b, a = img.split()
    pre = Image.merge("RGBA", (
        ImageChops.multiply(r, a),
        ImageChops.multiply(g, a),
        ImageChops.multiply(b, a),
        a,
    ))
    return pre.tobytes("raw", "BGRA")


def _layered_blit(hwnd: int, img: Image.Image, x: int, y: int) -> bool:
    """把 RGBA 图像以逐像素 Alpha 提交到分层窗口（含位置与尺寸）。"""
    if not _WIN32_LAYERED_READY:
        return False
    w, h = img.size
    if w <= 0 or h <= 0:
        return False
    screen_dc = None
    mem_dc = None
    hbmp = None
    old = None
    try:
        data = _premultiplied_bgra(img)
        screen_dc = _user32.GetDC(None)
        mem_dc = _gdi32.CreateCompatibleDC(screen_dc)
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            return False
        old = _gdi32.SelectObject(mem_dc, hbmp)
        ctypes.memmove(bits, data, len(data))
        pt_dst = wintypes.POINT(int(x), int(y))
        size = wintypes.SIZE(w, h)
        pt_src = wintypes.POINT(0, 0)
        blend = _BLENDFUNCTION(_AC_SRC_OVER, 0, 255, _AC_SRC_ALPHA)
        ok = _user32.UpdateLayeredWindow(
            hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(size),
            mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), _ULW_ALPHA,
        )
        return bool(ok)
    except Exception:  # noqa: BLE001
        return False
    finally:
        try:
            if mem_dc is not None and old is not None:
                _gdi32.SelectObject(mem_dc, old)
        except Exception:  # noqa: BLE001
            pass
        try:
            if hbmp:
                _gdi32.DeleteObject(hbmp)
        except Exception:  # noqa: BLE001
            pass
        try:
            if mem_dc:
                _gdi32.DeleteDC(mem_dc)
        except Exception:  # noqa: BLE001
            pass
        try:
            if screen_dc:
                _user32.ReleaseDC(None, screen_dc)
        except Exception:  # noqa: BLE001
            pass


def _composite_on_key(img: Image.Image) -> Image.Image:
    """非 Windows 回退：把 RGBA 合成到色键底色上，供 -transparentcolor 抠除。"""
    base = Image.new("RGB", img.size, _hex_rgb(KEY_COLOR))
    base.paste(img.convert("RGB"), mask=img.getchannel("A"))
    return base


# =========================================================================== Windows 输入读取（轮询）
_VK_LBUTTON = 0x01
_VK_RBUTTON = 0x02


def _cursor_px() -> tuple[int, int] | None:
    """当前鼠标的屏幕坐标（物理像素）；非 Windows 或读取失败时返回 None。"""
    if not _WIN32_LAYERED_READY:
        return None
    try:
        pt = wintypes.POINT()
        if _user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:  # noqa: BLE001
        pass
    return None


def _button_down(vk: int) -> bool:
    """鼠标按键当前是否处于按下状态（全局按键状态，不依赖窗口消息路由）。"""
    if not _WIN32_LAYERED_READY:
        return False
    try:
        return bool(_user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:  # noqa: BLE001
        return False


def _window_covers(hwnd: int, px: int, py: int) -> bool:
    """光标点最上层的窗口是否就是悬浮窗（hwnd）本身：被其他窗口遮挡时返回 False。"""
    if not _WIN32_LAYERED_READY or not hwnd:
        return True
    try:
        hit = _user32.WindowFromPoint(wintypes.POINT(int(px), int(py)))
        return bool(hit) and int(_user32.GetAncestor(hit, _GA_ROOT)) == int(hwnd)
    except Exception:  # noqa: BLE001
        return True


# =========================================================================== 多显示器（虚拟桌面）范围
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79


def _virtual_screen_px(win: tk.Misc | None = None) -> tuple[int, int, int, int] | None:
    """整个虚拟桌面（所有显示器合并范围）的物理像素矩形 (x, y, w, h)；x/y 可为负。

    Windows 下用 GetSystemMetrics(SM_*VIRTUALSCREEN)：主屏在右、副屏在左/上方时
    原点为负坐标，Tk 的 winfo_screenwidth 只覆盖主屏，无法用于多屏。
    """
    if _WIN32_LAYERED_READY:
        try:
            x = int(_user32.GetSystemMetrics(_SM_XVIRTUALSCREEN))
            y = int(_user32.GetSystemMetrics(_SM_YVIRTUALSCREEN))
            w = int(_user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
            h = int(_user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
            if w > 0 and h > 0:
                return x, y, w, h
        except Exception:  # noqa: BLE001
            pass
    if win is not None:
        try:
            vx, vy = int(win.winfo_vrootx()), int(win.winfo_vrooty())
            vw, vh = int(win.winfo_vrootwidth()), int(win.winfo_vrootheight())
            if vw > 0 and vh > 0:
                return vx, vy, vw, vh
        except tk.TclError:
            pass
    return None


def virtual_screen_logical(win: tk.Misc | None = None) -> tuple[float, float, float, float]:
    """整个虚拟桌面（含所有显示器）的逻辑坐标范围 (x, y, w, h)；取不到时退回 1920×1080。"""
    rect = _virtual_screen_px(win)
    if rect is None:
        return 0.0, 0.0, 1920.0 / UI_SCALE, 1080.0 / UI_SCALE
    vx, vy, vw, vh = rect
    return vx / UI_SCALE, vy / UI_SCALE, vw / UI_SCALE, vh / UI_SCALE


def _hittable(img: Image.Image) -> Image.Image:
    """把 Alpha=0 的像素抬到 1/255（视觉上仍透明），让整个窗口矩形都可命中鼠标。

    逐像素透明分层窗口的透明像素会把鼠标交给桌面，部分不透明区域又会被系统判给
    非 Tk 的包装窗口，导致悬停按钮、缩放手柄时收不到 Tk 事件或点击漏到桌面。
    输入本身由轮询读取，这里只保证按键不会穿透到下层窗口。
    """
    r, g, b, a = img.split()
    lo = a.point(lambda v: 1 if v <= 0 else v)
    return Image.merge("RGBA", (r, g, b, lo))


# =========================================================================== 颜色与字体工具
def _hex_rgb(value: Any, fallback: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    if not isinstance(value, str):
        return fallback
    s = value.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6:
        return fallback
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return fallback


def _mix(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


def _rgba(c: tuple[int, int, int], a: float) -> tuple[int, int, int, int]:
    return c[0], c[1], c[2], max(0, min(255, int(round(a * 255))))


_GRAD_CACHE: dict[tuple[Any, ...], Image.Image] = {}


def _gradient_rgb(size: tuple[int, int], c1: tuple[int, int, int], c2: tuple[int, int, int], angle: float) -> Image.Image:
    """线性渐变（CSS 角度：0° 向上、90° 向右、180° 向下），缓存结果避免动画时重复计算。"""
    W, H = max(1, int(size[0])), max(1, int(size[1]))
    key = (W, H, c1, c2, round(float(angle), 1))
    cached = _GRAD_CACHE.get(key)
    if cached is not None:
        return cached
    g = 16
    rad = math.radians(float(angle))
    dx, dy = math.sin(rad), -math.cos(rad)
    vals = [x * dx + y * dy for x in (0.0, 1.0) for y in (0.0, 1.0)]
    lo, hi = min(vals), max(vals)
    span = max(1e-6, hi - lo)
    data = bytearray(g * g * 3)
    idx = 0
    for j in range(g):
        y = j / (g - 1)
        for i in range(g):
            x = i / (g - 1)
            t = (x * dx + y * dy - lo) / span
            t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
            data[idx] = int(round(c1[0] + (c2[0] - c1[0]) * t))
            data[idx + 1] = int(round(c1[1] + (c2[1] - c1[1]) * t))
            data[idx + 2] = int(round(c1[2] + (c2[2] - c1[2]) * t))
            idx += 3
    small = Image.frombytes("RGB", (g, g), bytes(data))
    img = small.resize((W, H), Image.BICUBIC)
    if len(_GRAD_CACHE) > 96:
        _GRAD_CACHE.clear()
    _GRAD_CACHE[key] = img
    return img


def _cubic(p0, p1, p2, p3, n=20):
    out = []
    for i in range(n + 1):
        t = i / n
        mt = 1.0 - t
        out.append((
            mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t ** 3 * p3[0],
            mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t ** 3 * p3[1],
        ))
    return out


def _build_heart_points() -> list[tuple[float, float]]:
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
        pts.extend(_cubic(p0, p1, p2, p3)[:-1])
    return pts


_HEART_RAW = _build_heart_points()

_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_FONT_FILES: dict[tuple[str, bool], list[str]] = {
    ("ui", True): ["msyhbd.ttc", "msyh.ttc", "simhei.ttf"],
    ("ui", False): ["msyh.ttc", "msyhbd.ttc", "simhei.ttf"],
    ("modern", True): ["bahnschrift.ttf", "segoeuib.ttf", "arialbd.ttf"],
    ("modern", False): ["bahnschrift.ttf", "segoeui.ttf", "arial.ttf"],
    ("serif", True): ["georgiab.ttf", "georgia.ttf", "timesbd.ttf"],
    ("serif", False): ["georgia.ttf", "times.ttf"],
    ("mono", True): ["CascadiaMono.ttf", "consolab.ttf", "courbd.ttf"],
    ("mono", False): ["CascadiaMono.ttf", "consola.ttf", "cour.ttf"],
    ("rounded", True): ["trebucbd.ttf", "verdanab.ttf", "segoeuib.ttf", "msyhbd.ttc"],
    ("rounded", False): ["trebuc.ttf", "verdana.ttf", "segoeui.ttf", "msyh.ttc"],
}
_FONT_PATH_CACHE: dict[tuple[str, bool], str | None] = {}


def _font_path(family: str, bold: bool) -> str | None:
    key = (family, bool(bold))
    if key in _FONT_PATH_CACHE:
        return _FONT_PATH_CACHE[key]
    chosen: str | None = None
    for name in _FONT_FILES.get(key, _FONT_FILES[("ui", bool(bold))]):
        path = _FONT_DIR / name
        if path.is_file():
            chosen = str(path)
            break
    _FONT_PATH_CACHE[key] = chosen
    return chosen


# =========================================================================== 绘图工具
class _Art:
    """超采样绘制画布：输入逻辑坐标，输出物理像素图像（透明区域使用色键填充）。"""

    SS = 2

    def __init__(self, w_logical: float, h_logical: float):
        self.lw = max(1.0, float(w_logical))
        self.lh = max(1.0, float(h_logical))
        self.out_w = max(1, int(round(self.lw * UI_SCALE)))
        self.out_h = max(1, int(round(self.lh * UI_SCALE)))
        self.W = self.out_w * self.SS
        self.H = self.out_h * self.SS
        self.sx = self.W / self.lw
        self.sy = self.H / self.lh
        self.s = (self.sx + self.sy) / 2.0
        self.img = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        self._fonts: dict[tuple[str, bool, int], ImageFont.FreeTypeFont] = {}
        self._draw = ImageDraw.Draw(self.img)

    # ---------- 坐标换算
    def box(self, x1: float, y1: float, x2: float, y2: float) -> tuple[float, float, float, float]:
        return x1 * self.sx, y1 * self.sy, x2 * self.sx, y2 * self.sy

    def bp(self, v: float) -> float:
        return v * self.s

    def new_layer(self) -> Image.Image:
        return Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))

    def composite(self, layer: Image.Image, blur: float = 0.0) -> None:
        if blur > 0:
            layer = layer.filter(ImageFilter.GaussianBlur(max(0.2, blur)))
        self.img.alpha_composite(layer)

    def _paste(self, sprite: Image.Image, dx: int, dy: int) -> None:
        sw, sh = sprite.size
        x0, y0 = max(0, dx), max(0, dy)
        x1, y1 = min(self.W, dx + sw), min(self.H, dy + sh)
        if x1 <= x0 or y1 <= y0:
            return
        crop = sprite.crop((x0 - dx, y0 - dy, x1 - dx, y1 - dy))
        self.img.alpha_composite(crop, (x0, y0))

    # ---------- 字体与文本
    def _font(self, family: str, size_px: float, bold: bool = True) -> ImageFont.FreeTypeFont:
        px = max(6, int(round(size_px)))
        key = (family, bool(bold), px)
        cached = self._fonts.get(key)
        if cached is not None:
            return cached
        path = _font_path(family, bold)
        if path:
            try:
                font = ImageFont.truetype(path, px)
                if family == "modern" and os.path.basename(path).lower() == "bahnschrift.ttf":
                    for name in (("Bold", "SemiBold", "Regular") if bold else ("Regular", "SemiLight")):
                        try:
                            font.set_variation_by_name(name)
                            break
                        except Exception:
                            continue
                self._fonts[key] = font
                return font
            except Exception:
                pass
        font = ImageFont.load_default()
        self._fonts[key] = font
        return font

    def measure(self, text: str, size: float, family: str = "ui", bold: bool = True) -> tuple[float, float]:
        font = self._font(family, size * self.s, bold)
        try:
            bbox = self._draw.textbbox((0, 0), text, font=font, anchor="ls")
        except Exception:
            return len(text) * size * 0.6, size
        return max(0.0, (bbox[2] - bbox[0]) / self.sx), max(0.0, (bbox[3] - bbox[1]) / self.sy)

    def text(
        self,
        text: str,
        x: float,
        y: float,
        size: float,
        *,
        fill: tuple[int, int, int] | None = None,
        gradient: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None,
        angle: float = 115.0,
        family: str = "ui",
        bold: bool = True,
        opacity: float = 1.0,
        anchor: str = "lm",
        glow: tuple[tuple[int, int, int], float, float] | None = None,
        shadow: tuple[tuple[float, float], float, float] | None = None,
        outline: tuple[tuple[int, int, int], float] | None = None,
    ) -> tuple[float, float, float, float]:
        """绘制文本（可渐变填充 / 外发光 / 阴影），返回逻辑坐标下的实际包围盒 (left, top, w, h)。"""
        size_px = max(6.0, size * self.s)
        font = self._font(family, size_px, bold)
        try:
            raw = self._draw.textbbox((0, 0), text, font=font, anchor="ls")
        except Exception:
            raw = (0, 0, int(len(text) * size_px * 0.6), int(size_px))
        l, t, r, b = raw
        cw, ch = max(1, int(round(r - l))), max(1, int(round(b - t)))
        max_blur = 0.0
        max_off = 0.0
        if glow:
            max_blur = max(max_blur, glow[1] * self.s)
        if shadow:
            max_blur = max(max_blur, shadow[1] * self.s)
            max_off = max(abs(shadow[0][0] * self.sx), abs(shadow[0][1] * self.sy))
        outline_px = max(1, int(round(outline[1] * self.s))) if outline else 0
        pad = int(math.ceil(max_blur * 2.6 + max_off)) + outline_px + 2
        sw, sh = cw + pad * 2, ch + pad * 2
        mask = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(mask).text((pad - l, pad - t), text, font=font, fill=255, anchor="ls")

        sprite = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        if outline:
            omask = Image.new("L", (sw, sh), 0)
            ImageDraw.Draw(omask).text(
                (pad - l, pad - t), text, font=font, fill=255, anchor="ls",
                stroke_width=outline_px, stroke_fill=255,
            )
            ocol = outline[0]
            ol = Image.new("RGBA", (sw, sh), _rgba(ocol, 1.0))
            ol.putalpha(omask.point(lambda v: int(min(255, v * opacity))))
            sprite.alpha_composite(ol)
        if glow:
            gcol, gblur, gstr = glow
            gm = mask.filter(ImageFilter.GaussianBlur(max(0.3, gblur * self.s))).point(
                lambda v: int(min(255, v * gstr))
            )
            gl = Image.new("RGBA", (sw, sh), _rgba(gcol, 1.0))
            gl.putalpha(gm)
            sprite.alpha_composite(gl)
        if shadow:
            # 柔和投影分两层：窄而实的接触阴影 + 宽而淡的环境阴影，小字号也能在浅色壁纸上读清，
            # 但不会像硬描边那样突兀
            (dx, dy), sblur, sstr = shadow
            ox, oy = int(round(dx * self.sx)), int(round(dy * self.sy))
            for factor, mult in ((0.36, 0.80), (1.0, 0.82)):
                sm = Image.new("L", (sw, sh), 0)
                sm.paste(mask, (ox, oy))
                sm = sm.filter(ImageFilter.GaussianBlur(max(0.3, sblur * factor * self.s))).point(
                    lambda v, m=mult: int(min(255, v * sstr * m * opacity))
                )
                sl = Image.new("RGBA", (sw, sh), (0, 0, 0, 255))
                sl.putalpha(sm)
                sprite.alpha_composite(sl)

        if gradient:
            col_img = _gradient_rgb((sw, sh), gradient[0], gradient[1], angle)
        else:
            col_img = Image.new("RGB", (sw, sh), fill or (255, 255, 255))
        fg = col_img.convert("RGBA")
        fg.putalpha(mask.point(lambda v: int(min(255, v * opacity))))
        sprite.alpha_composite(fg)

        x_px, y_px = x * self.sx, y * self.sy
        h_anchor, v_anchor = (anchor + "m")[:2] if len(anchor) == 1 else anchor[:2]
        left = x_px if h_anchor == "l" else (x_px - cw / 2.0 if h_anchor == "m" else x_px - cw)
        top = y_px if v_anchor == "t" else (y_px - ch / 2.0 if v_anchor == "m" else y_px - ch)
        self._paste(sprite, int(round(left - pad)), int(round(top - pad)))
        return left / self.sx, top / self.sy, cw / self.sx, ch / self.sy

    # ---------- 形状
    def rounded(
        self,
        layer: Image.Image,
        box: tuple[float, float, float, float],
        radius: float,
        *,
        fill: tuple[int, int, int] | None = None,
        alpha: float = 1.0,
        outline: tuple[int, int, int] | None = None,
        outline_alpha: float = 1.0,
        width: float = 1.0,
    ) -> None:
        x1, y1, x2, y2 = self.box(*box)
        if x2 - x1 <= 0 or y2 - y1 <= 0:
            return
        rad = max(0.0, min(self.bp(radius), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
        ImageDraw.Draw(layer).rounded_rectangle(
            (x1, y1, x2, y2),
            radius=rad,
            fill=_rgba(fill, alpha) if fill is not None else None,
            outline=_rgba(outline, outline_alpha) if outline is not None else None,
            width=max(1, int(round(self.bp(width)))) if outline is not None else 0,
        )

    def gradient_rounded(
        self,
        layer: Image.Image,
        box: tuple[float, float, float, float],
        radius: float,
        c1: tuple[int, int, int],
        c2: tuple[int, int, int],
        angle: float,
        *,
        alpha: float = 1.0,
    ) -> None:
        x1, y1, x2, y2 = self.box(*box)
        ix1, iy1 = int(round(max(0.0, x1))), int(round(max(0.0, y1)))
        ix2, iy2 = int(round(min(float(self.W), x2))), int(round(min(float(self.H), y2)))
        w, h = ix2 - ix1, iy2 - iy1
        if w <= 0 or h <= 0:
            return
        grad = _gradient_rgb((w, h), c1, c2, angle)
        mask = Image.new("L", (w, h), 0)
        rad = max(0.0, min(self.bp(radius), w / 2.0, h / 2.0))
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=rad, fill=int(round(255 * max(0.0, min(1.0, alpha)))))
        piece = grad.convert("RGBA")
        piece.putalpha(mask)
        layer.alpha_composite(piece, (ix1, iy1))

    def ellipse(
        self,
        layer: Image.Image,
        box: tuple[float, float, float, float],
        *,
        fill: tuple[int, int, int] | None = None,
        alpha: float = 1.0,
        outline: tuple[int, int, int] | None = None,
        outline_alpha: float = 1.0,
        width: float = 1.0,
    ) -> None:
        x1, y1, x2, y2 = self.box(*box)
        if x2 - x1 <= 0 or y2 - y1 <= 0:
            return
        ImageDraw.Draw(layer).ellipse(
            (x1, y1, x2, y2),
            fill=_rgba(fill, alpha) if fill is not None else None,
            outline=_rgba(outline, outline_alpha) if outline is not None else None,
            width=max(1, int(round(self.bp(width)))) if outline is not None else 0,
        )

    def gradient_ellipse(
        self,
        layer: Image.Image,
        box: tuple[float, float, float, float],
        c1: tuple[int, int, int],
        c2: tuple[int, int, int],
        angle: float,
        *,
        alpha: float = 1.0,
    ) -> None:
        x1, y1, x2, y2 = self.box(*box)
        ix1, iy1 = max(0, int(round(x1))), max(0, int(round(y1)))
        ix2, iy2 = min(self.W, int(round(x2))), min(self.H, int(round(y2)))
        w, h = ix2 - ix1, iy2 - iy1
        if w <= 0 or h <= 0:
            return
        grad = _gradient_rgb((w, h), c1, c2, angle)
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, w - 1, h - 1), fill=int(round(255 * max(0.0, min(1.0, alpha)))))
        piece = grad.convert("RGBA")
        piece.putalpha(mask)
        layer.alpha_composite(piece, (ix1, iy1))

    def line(
        self,
        layer: Image.Image,
        points: Sequence[tuple[float, float]],
        *,
        fill: tuple[int, int, int],
        width: float = 1.0,
        alpha: float = 1.0,
    ) -> None:
        if len(points) < 2:
            return
        xy = [(p[0] * self.sx, p[1] * self.sy) for p in points]
        ImageDraw.Draw(layer).line(xy, fill=_rgba(fill, alpha), width=max(1, int(round(self.bp(width)))), joint="curve")

    # ---------- 心形与圆环
    def heart(
        self,
        cx: float,
        cy: float,
        size: float,
        c1: tuple[int, int, int],
        c2: tuple[int, int, int],
        *,
        opacity: float = 1.0,
        glow: tuple[tuple[int, int, int], float, float] | None = None,
        outline: tuple[tuple[int, int, int], float] | None = None,
    ) -> None:
        sz_px = max(5, int(round(size * self.s)))
        pad = int(round((glow[1] if glow else 0.0) * self.s * 2.6)) + (int(round((outline[1] if outline else 0.0) * self.s)) + 2 if outline else 0) + 2
        sw = sz_px + pad * 2
        mask = Image.new("L", (sw, sw), 0)
        pts = [
            (pad + (px - 0.09) / 0.82 * sz_px, pad + (py - 0.10) / 0.76 * sz_px)
            for px, py in _HEART_RAW
        ]
        ImageDraw.Draw(mask).polygon(pts, fill=255)
        sprite = Image.new("RGBA", (sw, sw), (0, 0, 0, 0))
        if glow:
            gcol, gblur, gstr = glow
            gm = mask.filter(ImageFilter.GaussianBlur(max(0.4, gblur * self.s))).point(
                lambda v: int(min(255, v * gstr))
            )
            gl = Image.new("RGBA", (sw, sw), _rgba(gcol, 1.0))
            gl.putalpha(gm)
            sprite.alpha_composite(gl)
        grad = _gradient_rgb((sw, sw), c1, c2, 135.0).convert("RGBA")
        grad.putalpha(mask.point(lambda v: int(min(255, v * opacity))))
        sprite.alpha_composite(grad)
        if outline:
            ocol, ow = outline
            od = ImageDraw.Draw(sprite)
            ow_px = max(1, int(round(ow * self.s)))
            od.line(pts + [pts[0]], fill=_rgba(ocol, opacity), width=ow_px, joint="curve")
        self._paste(sprite, int(round(cx * self.sx - sw / 2.0)), int(round(cy * self.sy - sw / 2.0)))

    def ring_around(self, cx: float, cy: float, radius: float, color: tuple[int, int, int], alpha: float, width: float) -> None:
        layer = self.new_layer()
        self.ellipse(layer, (cx - radius, cy - radius, cx + radius, cy + radius), outline=color, outline_alpha=alpha, width=width)
        self.composite(layer)

    # ---------- 心率曲线
    def wave(
        self,
        rect: tuple[float, float, float, float],
        snap: dict[str, Any],
        live: bool,
        primary: tuple[int, int, int],
        secondary: tuple[int, int, int],
        *,
        ecg: bool = False,
        dim: bool = False,
        fill_area: bool = True,
    ) -> None:
        x1, y1, x2, y2 = rect
        if x2 - x1 < 6.0 or y2 - y1 < 6.0:
            return
        layer = self.new_layer()
        d = ImageDraw.Draw(layer)
        ax1, ay1, ax2, ay2 = self.box(x1, y1, x2, y2)
        line_unit = max(1, int(round(self.bp(1.0))))

        if ecg:
            for frac in (0.25, 0.5, 0.75):
                gy = ay1 + (ay2 - ay1) * frac
                d.line([(ax1, gy), (ax2, gy)], fill=(255, 255, 255, 16), width=line_unit)
            for frac in (0.25, 0.5, 0.75):
                gx = ax1 + (ax2 - ax1) * frac
                d.line([(gx, ay1), (gx, ay2)], fill=(255, 255, 255, 12), width=line_unit)

        try:
            win = max(20.0, min(180.0, float(snap.get("historyWindow") or 60.0)))
        except (TypeError, ValueError):
            win = 60.0
        try:
            t_now = float(snap.get("serverTime") or time.time())
        except (TypeError, ValueError):
            t_now = time.time()
        t0 = t_now - win
        pts: list[tuple[float, float]] = []
        raw = snap.get("history")
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, (list, tuple)) or len(item) < 2:
                    continue
                try:
                    ts, v = float(item[0]), float(item[1])
                except (TypeError, ValueError):
                    continue
                if ts > 0 and 20.0 <= v <= 260.0 and t0 - 0.01 <= ts <= t_now + 0.05:
                    pts.append((ts, v))
        pts.sort(key=lambda p: p[0])
        if not pts:
            my = (ay1 + ay2) / 2.0
            dash = max(2, int(round(self.bp(3.0))))
            x = ax1
            while x < ax2:
                d.line([(x, my), (min(ax2, x + dash), my)], fill=(255, 255, 255, 26), width=line_unit)
                x += dash * 2
            self.composite(layer)
            return

        segments = split_segments(pts, stale_seconds=snap.get("staleSeconds"))
        if live and segments:
            if segments[0][0][0] > t0 + 0.05:
                segments[0].insert(0, (t0, segments[0][0][1]))
            if segments[-1][-1][0] < t_now - 0.05:
                segments[-1].append((t_now, segments[-1][-1][1]))
        vals = [v for _, v in pts]
        vmin, vmax = min(vals), max(vals)
        span = max(vmax - vmin, 8.0)
        vpad = max(2.0, span * 0.25)
        lo = max(20.0, vmin - vpad)
        hi = min(260.0, vmax + vpad)
        if hi - lo < 10.0:
            mid = (hi + lo) / 2.0
            lo, hi = max(20.0, mid - 5.0), min(260.0, mid + 5.0)

        def mapx(ts: float) -> float:
            return ax1 + (ts - t0) / win * (ax2 - ax1)

        def mapy(v: float) -> float:
            return ay2 - (v - lo) / max(1e-6, hi - lo) * (ay2 - ay1)

        fill_c = _rgba(primary, 0.07 if dim else 0.13)
        line_w = max(1, int(round(self.bp(1.8 if not ecg else 2.0))))
        for seg in segments:
            if len(seg) < 2:
                continue
            px_pts = [(mapx(ts), mapy(v)) for ts, v in seg]
            steps = smooth_steps(px_pts, 8)
            if not steps:
                continue
            path = [steps[0][0]]
            for sub in steps:
                path.extend(sub[1:])
            if fill_area and len(path) >= 2:
                poly = [(path[0][0], ay2)] + path + [(path[-1][0], ay2)]
                d.polygon(poly, fill=fill_c)
            for sub in steps:
                midx = (sub[0][0] + sub[-1][0]) / 2.0
                frac = max(0.0, min(1.0, (midx - ax1) / max(1.0, ax2 - ax1)))
                col = _mix(primary, secondary, frac)
                if dim or not live:
                    col = _mix(col, (120, 120, 132), 0.55)
                flat = [c for p in sub for c in p]
                d.line(flat, fill=_rgba(col, 0.95 if live else 0.55), width=line_w)

        gap_px = (ax2 - ax1) / max(1, len(pts) - 1)
        dot_r = max(self.bp(0.75), min(self.bp(1.9), max(self.bp(0.7), gap_px * 0.24)))
        for ts, v in pts:
            cx, cy = mapx(ts), mapy(v)
            frac = max(0.0, min(1.0, (cx - ax1) / max(1.0, ax2 - ax1)))
            col = _mix(primary, secondary, frac)
            if dim or not live:
                col = _mix(col, (122, 122, 134), 0.5)
            d.ellipse((cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r), fill=_rgba(col, 0.92 if live else 0.55))

        lx, ly = mapx(pts[-1][0]), mapy(pts[-1][1])
        if live:
            r1, r2 = self.bp(4.8), self.bp(2.4)
            d.ellipse((lx - r1, ly - r1, lx + r1, ly + r1), fill=_rgba(secondary, 0.30))
            d.ellipse(
                (lx - r2, ly - r2, lx + r2, ly + r2),
                fill=_rgba(secondary, 1.0),
                outline=_rgba((255, 255, 255), 0.85),
                width=max(1, int(round(self.bp(0.7)))),
            )
        else:
            r3 = self.bp(2.6)
            d.ellipse((lx - r3, ly - r3, lx + r3, ly + r3), fill=_rgba((130, 130, 142), 0.65))
        self.composite(layer)

    def finalize(self) -> Image.Image:
        """2x 超采样降采样为直通 Alpha 的 RGBA（Pillow 11 的 RGBA 缩放自带预乘处理，边缘无暗边/白边）。"""
        return self.img.resize((self.out_w, self.out_h), Image.Resampling.LANCZOS)


# =========================================================================== 悬浮窗界面元素几何
def toolbar_rects(width: float, height: float) -> list[tuple[str, tuple[float, float, float, float]]]:
    """悬停快捷按钮的逻辑矩形：右上角 [置顶] [锁定]。"""
    total = TOOLBAR_W * 2 + TOOLBAR_GAP
    x = max(TOOLBAR_MARGIN * 0.5, width - TOOLBAR_MARGIN - total)
    y = TOOLBAR_MARGIN
    return [
        ("topmost", (x, y, x + TOOLBAR_W, y + TOOLBAR_H)),
        ("locked", (x + TOOLBAR_W + TOOLBAR_GAP, y, x + total, y + TOOLBAR_H)),
    ]


def grip_rect(width: float, height: float) -> tuple[float, float, float, float]:
    return max(0.0, width - GRIP_SIZE), max(0.0, height - GRIP_SIZE), width, height


def _calc_state(display: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    hidden = not bool(display.get("showData", True))
    raw_bpm = snap.get("bpm")
    has_bpm = isinstance(raw_bpm, (int, float)) and not isinstance(raw_bpm, bool)
    bpm = int(round(float(raw_bpm))) if has_bpm else None
    live = bool(snap.get("live")) and has_bpm and not hidden
    recv = str(((snap.get("receiver") or {}).get("state")) or "stopped")
    stale = bool(snap.get("stale")) or recv == "stale"
    if not snap:
        status = "等待信号"
    elif hidden:
        status = "心率已隐藏"
    elif live:
        status = "演示模式" if snap.get("demo") else "实时同步"
    elif recv == "stopped":
        status = "已停止"
    elif recv == "error":
        status = "蓝牙异常"
    elif stale:
        status = "信号中断"
    else:
        status = "等待信号"
    if hidden:
        zone = "—"
    elif not live or bpm is None:
        zone = "待机"
    elif bpm < 100:
        zone = "日常"
    elif bpm < 120:
        zone = "热身"
    elif bpm < 140:
        zone = "燃脂"
    elif bpm < 160:
        zone = "有氧"
    elif bpm < 180:
        zone = "无氧"
    else:
        zone = "极限"
    return {
        "hidden": hidden,
        "live": live,
        "offline": not live,
        "bpm": bpm,
        "stale": stale,
        "recv": recv,
        "status": status,
        "zone": zone,
        "num_text": "--" if (hidden or bpm is None) else str(bpm),
    }


def _beat_phase(live: bool, bpm: int | None, animate: bool, now: float) -> tuple[float, float]:
    """返回 (心跳周期相位 0..1, 心形缩放系数)。"""
    if not (live and bpm and animate):
        return 0.0, 1.0
    period = max(0.32, min(1.5, 60.0 / max(30.0, float(bpm))))
    phase = ((now if now > 0 else time.time()) % period) / period
    scale = 1.0
    if phase < 0.12:
        scale = 1.0 + 0.18 * (phase / 0.12)
    elif phase < 0.24:
        scale = 1.18 - 0.21 * ((phase - 0.12) / 0.12)
    elif phase < 0.38:
        scale = 0.97 + 0.13 * ((phase - 0.24) / 0.14)
    return phase, scale


# =========================================================================== 元信息行布局
def _meta_layout(
    ax: float, ay: float, status_w: float, zone_w: float, *,
    scale: float = 1.0, align: str = "l", zone_text_h: float = 10.0,
    show_status: bool = True, show_zone: bool = True,
) -> dict[str, Any]:
    """统一计算状态圆点 / 状态文字 / 分隔线 / 区间胶囊 / 区间文字的位置。

    背景图形与文字必须共用同一组位置，否则胶囊会与文字错位；返回逻辑坐标。
    """
    dot_r = 3.1 * scale
    gap_dot = 4.2 * scale
    sep_gap = 7.5 * scale
    sep_w = max(1.0, 1.0 * scale)
    pad_x = 7.5 * scale
    pill_h = max(15.0 * scale, zone_text_h + 6.0 * scale)
    pill_w = (zone_w + 2.0 * pad_x) if show_zone else 0.0
    w_status = (2.0 * dot_r + gap_dot + status_w) if show_status else 0.0
    w_sep = (sep_gap * 2.0 + sep_w) if (show_status and show_zone) else 0.0
    total = w_status + w_sep + pill_w
    start = ax - total / 2.0 if align == "m" else (ax - total if align == "r" else ax)
    x = start
    dot_rect = None
    status_x = None
    sep_x = None
    zone_rect = None
    zone_text_x = None
    if show_status:
        dot_x = x + dot_r
        dot_rect = (dot_x - dot_r, ay - dot_r, dot_x + dot_r, ay + dot_r)
        # 状态文字紧随圆点；推动后续元素时必须累加文字宽度，否则胶囊会左移压到文字上
        status_x = x + 2.0 * dot_r + gap_dot
        x = status_x + status_w
    if show_status and show_zone:
        sep_x = x + sep_gap
        x = sep_x + sep_w + sep_gap
    if show_zone:
        zone_rect = (x, ay - pill_h / 2.0, x + pill_w, ay + pill_h / 2.0)
        zone_text_x = x + pad_x
    return {
        "dot_r": dot_r, "gap_dot": gap_dot, "sep_gap": sep_gap, "sep_w": sep_w,
        "pad_x": pad_x, "pill_h": pill_h, "pill_w": pill_w, "total": total,
        "start": start, "dot_rect": dot_rect, "status_x": status_x, "sep_x": sep_x,
        "zone_rect": zone_rect, "zone_text_x": zone_text_x,
    }


# =========================================================================== 完整画面渲染
def render_floating(
    display: dict[str, Any] | None,
    snap: dict[str, Any] | None,
    width: float,
    height: float,
    *,
    hover: bool = False,
    now: float = 0.0,
    pop: float = 0.0,
    locked: bool = False,
    topmost: bool = True,
) -> Image.Image:
    """渲染悬浮窗画面，返回直通 Alpha 的 RGBA 图像（物理像素尺寸）。"""
    d = normalize_display(display or {})
    snap = snap or {}
    w = max(40.0, float(width))
    h = max(32.0, float(height))
    art = _Art(w, h)

    primary = _hex_rgb(d.get("primary"), (255, 77, 109))
    secondary = _hex_rgb(d.get("secondary"), (255, 176, 92))
    accent = _hex_rgb(d.get("accent"), (255, 59, 107))
    text_c = _hex_rgb(d.get("textColor"), (255, 255, 255))
    card_c = _hex_rgb(d.get("cardColor"), (16, 10, 20))
    fs = max(0.5, float(d.get("fontScale", 100)) / 100.0)
    fsl = max(0.5, 1.0 + (float(d.get("fontScale", 100)) - 100.0) / 260.0)
    glow = max(0.0, min(1.0, float(d.get("glow", 65)) / 100.0))
    card_alpha = max(0.0, min(1.0, float(d.get("cardOpacity", 72)) / 100.0))
    bg_alpha = max(0.0, min(1.0, float(d.get("backgroundOpacity", 100)) / 100.0))
    layout = d.get("layout", "glass")
    if layout not in ("glass", "overlay", "minimal", "solo", "ring", "ecg"):
        layout = "glass"
    fam = d.get("fontFamily", "modern")
    angle = float(d.get("gradientAngle", 115))
    num_grad = (primary, secondary) if d.get("gradient", True) else None
    num_fill = text_c
    animate_on = bool(d.get("animate", True))
    state = _calc_state(d, snap)
    live = bool(state["live"])
    offline = bool(state["offline"])
    hidden = bool(state["hidden"])
    phase, beat_scale = _beat_phase(live, state["bpm"], animate_on, now)
    pop = max(0.0, min(1.0, float(pop)))
    num_scale = 1.0 + 0.055 * pop
    num_alpha = 0.30 if (offline or hidden) else 1.0
    dark_bg = (14, 10, 20)
    dim_factor = 0.35 if offline else 1.0

    # ---------------- 画幅背景（纯色 / 渐变）
    if d.get("backgroundMode") in ("solid", "gradient") and bg_alpha > 0.0:
        layer = art.new_layer()
        radius = min(24.0, min(w, h) * 0.16)
        if d.get("backgroundMode") == "solid":
            art.rounded(
                layer, (0, 0, w, h), radius,
                fill=_hex_rgb(d.get("backgroundColor"), (13, 7, 16)), alpha=bg_alpha,
            )
        else:
            art.gradient_rounded(
                layer, (0, 0, w, h), radius,
                _hex_rgb(d.get("bgGradientA"), (33, 11, 22)),
                _hex_rgb(d.get("bgGradientB"), (10, 15, 32)),
                135.0, alpha=bg_alpha,
            )
        art.composite(layer)

    # ---------------- 设计坐标变换
    if layout == "ring":
        base_w, base_h = 320.0, 320.0
    else:
        base_w, base_h = 360.0, 176.0
    k = min(w / base_w, h / base_h)
    ox = (w - base_w * k) / 2.0
    oy = (h - base_h * k) / 2.0

    def X(x: float) -> float:
        return ox + x * k

    def Y(y: float) -> float:
        return oy + y * k

    def K(v: float) -> float:
        return v * k

    show_heart = bool(d.get("showHeart", True))
    show_unit = bool(d.get("showUnit", True))
    show_label = bool(d.get("showLabel", True))
    show_wave = bool(d.get("showWave", True))
    show_zone = bool(d.get("showZone", True))
    show_status = bool(d.get("showStatus", True))

    # 心形：离线时灰度 + 变淡
    hc1, hc2 = accent, primary
    h_opacity = 1.0
    if offline:
        hc1 = _mix(hc1, (128, 128, 128), 0.62)
        hc2 = _mix(hc2, (128, 128, 128), 0.62)
        h_opacity = 0.42
    # 逐像素透明下可以安全使用柔和辉光（不再依赖色键，不会出现黑边或锯齿）
    heart_glow = (accent, 4.2 * K(1.0), 0.48 * glow) if (glow > 0 and not offline) else None
    num_glow = (accent, 5.0 * K(1.0), 0.42 * glow) if (glow > 0 and not offline and not hidden and layout != "solo") else None

    def dim_col(col: tuple[int, int, int]) -> tuple[int, int, int]:
        return _mix(col, (124, 124, 136), 0.55) if offline else col

    key_rgb = _hex_rgb(KEY_COLOR)

    meta_is_overlay = layout == "overlay"

    def draw_meta(
        ax: float, ay: float, *, align: str = "l", base: float = 10.0, scale: float = 1.0,
        with_glow: bool = True, opacity: float = 1.0,
    ) -> None:
        if not (show_status or show_zone):
            return
        st_size = base * fsl * scale
        zn_size = base * 0.9 * fsl * scale
        sw, _sh = art.measure(state["status"], st_size, "ui", True) if show_status else (0.0, 0.0)
        zw, zh = art.measure(state["zone"], zn_size, "ui", True) if show_zone else (0.0, 0.0)
        lay = _meta_layout(
            ax, ay, sw, zw, scale=scale, align=align, zone_text_h=zh,
            show_status=show_status, show_zone=show_zone,
        )

        # 状态圆点（带柔和辉光）、分隔线与区间胶囊：全部使用半透明像素，可直接叠在桌面壁纸上
        shapes = art.new_layer()
        if show_status and lay["dot_rect"] is not None:
            if live:
                pulse = 0.9
                if animate_on:
                    pulse = 0.70 + 0.30 * (0.5 + 0.5 * math.cos(2.0 * math.pi * phase))
                if with_glow and glow > 0:
                    halo = art.new_layer()
                    x1, y1, x2, y2 = lay["dot_rect"]
                    grow = 3.2 * scale
                    art.ellipse(
                        halo, (x1 - grow, y1 - grow, x2 + grow, y2 + grow),
                        fill=accent, alpha=0.42 * glow * pulse * opacity,
                    )
                    art.composite(halo, blur=2.6 * scale)
                art.ellipse(shapes, lay["dot_rect"], fill=accent, alpha=pulse * opacity)
            else:
                art.ellipse(shapes, lay["dot_rect"], fill=(255, 255, 255), alpha=0.35 * opacity)
        if show_status and show_zone and lay["sep_x"] is not None:
            art.line(
                shapes,
                [(lay["sep_x"], ay - 5.5 * scale), (lay["sep_x"], ay + 5.5 * scale)],
                fill=text_c, alpha=0.28 * opacity, width=lay["sep_w"],
            )
        if show_zone and lay["zone_rect"] is not None:
            if offline:
                fill_c, fill_a = (255, 255, 255), 0.06
                outline_c, outline_a = (255, 255, 255), 0.18
            elif meta_is_overlay:
                fill_c, fill_a = (8, 10, 18), 0.42
                outline_c, outline_a = accent, 0.50
            else:
                fill_c, fill_a = accent, 0.15
                outline_c, outline_a = accent, 0.38
            art.rounded(
                shapes, lay["zone_rect"], lay["pill_h"] / 2.0,
                fill=fill_c, alpha=fill_a * opacity,
                outline=outline_c, outline_alpha=outline_a * opacity,
                width=max(0.9, 0.9 * scale),
            )
        art.composite(shapes)

        text_shadow = (
            ((0.0, 2.0 * scale), 5.5 * scale, 0.86 * opacity) if meta_is_overlay and not offline else None
        )
        if show_status and lay["status_x"] is not None:
            art.text(
                state["status"], lay["status_x"], ay, st_size, family="ui", bold=True,
                fill=text_c, opacity=0.94 * opacity, anchor="lm", shadow=text_shadow,
            )
        if show_zone and lay["zone_text_x"] is not None:
            art.text(
                state["zone"], lay["zone_text_x"], ay, zn_size, family="ui", bold=True,
                fill=text_c, opacity=(0.55 if offline else 0.92) * opacity,
                anchor="lm", shadow=text_shadow,
            )

    # ---------------- 各版式绘制
    if layout in ("glass", "overlay"):
        is_glass = layout == "glass"
        if is_glass:
            card = art.new_layer()
            a1 = min(0.98, card_alpha * 1.06)
            a2 = max(0.05, card_alpha * 0.78)
            art.gradient_rounded(
                card, (X(6), Y(6), X(354), Y(170)), K(26),
                _mix(card_c, (255, 255, 255), 0.06), _mix(card_c, (0, 0, 0), 0.12),
                152.0, alpha=(a1 + a2) / 2.0,
            )
            art.composite(card)
            border = art.new_layer()
            bc = _mix(card_c, _mix(primary, accent, 0.42), 0.62 if d.get("borderGlow", True) else 0.34)
            art.rounded(
                border, (X(6), Y(6), X(354), Y(170)), K(26),
                outline=bc, outline_alpha=1.0, width=1.25 * K(1.0),
            )
            art.rounded(
                border, (X(9), Y(9), X(351), Y(167)), K(23),
                outline=_mix(card_c, (255, 255, 255), 0.16), outline_alpha=1.0, width=0.9 * K(1.0),
            )
            art.composite(border)
            txt_shadow = None
            num_shadow = None
        else:
            # 纯净叠加：无底板，文字与数字使用柔和投影保证浅色桌面上的可读性
            txt_shadow = ((0.0, 2.0 * K(1.0)), 6.0 * K(1.0), 0.86)
            num_shadow = ((0.0, 3.0 * K(1.0)), 8.0 * K(1.0), 0.62)

        heart_on = show_heart
        if heart_on:
            if live and animate_on and phase < 0.70:
                rad = K(25.0) * (0.72 + 0.83 * (phase / 0.70))
                fade = 1.0 - phase / 0.70
                art.ring_around(X(42), Y(56), rad, accent, 0.65 * fade, 1.3 * K(1.0))
            art.heart(
                X(42), Y(56), K(44.0) * beat_scale, hc1, hc2,
                opacity=h_opacity, glow=heart_glow,
            )

        num_x = 78.0 if heart_on else 44.0
        num_size = K(70.0) * fs * num_scale
        side_w_est = 0.0
        if show_unit:
            side_w_est = max(side_w_est, art.measure("BPM", K(15.5) * fsl, fam, True)[0])
        if show_label:
            side_w_est = max(side_w_est, art.measure("实时心率", K(10.0) * fsl, "ui", False)[0])
        avail_w = K(336.0 if is_glass else 338.0) - X(num_x) - (K(8.0) + side_w_est if side_w_est > 0 else 0.0)
        nw, nh = art.measure(state["num_text"], num_size, fam, True)
        if nw > avail_w > 0:
            num_size *= max(0.45, avail_w / nw)
        nb = art.text(
            state["num_text"], X(num_x), Y(78.0), num_size,
            gradient=num_grad, fill=num_fill, angle=angle, family=fam,
            opacity=num_alpha, anchor="ls", glow=num_glow,
            shadow=num_shadow,
        )
        side_x = nb[0] + nb[2] + K(8.0)
        if show_unit:
            art.text(
                "BPM", side_x, Y(55.0), K(15.5) * fsl, family=fam, bold=True,
                fill=text_c, opacity=0.95, anchor="ls", shadow=txt_shadow,
            )
        if show_label:
            art.text(
                "实时心率", side_x, Y(72.0), K(10.0) * fsl, family="ui", bold=False,
                fill=text_c, opacity=(0.62 if is_glass else 0.84), anchor="ls", shadow=txt_shadow,
            )
        draw_meta(X(num_x), Y(96.0), align="l", base=10.0, scale=K(1.0))
        if show_wave and not hidden:
            if is_glass:
                wave_rect = (X(27), Y(111), X(333), Y(158))
            else:
                wave_rect = (X(24), Y(114), X(336), Y(162))
            art.wave(
                wave_rect, snap, live, primary, secondary,
                ecg=False, dim=offline, fill_area=is_glass,
            )

    elif layout == "minimal":
        num_size = K(96.0) * fs * num_scale
        nw, nh = art.measure(state["num_text"], num_size, fam, True)
        unit_size = K(16.0) * fsl
        label_size = K(10.0) * fsl
        uw, uh = art.measure("BPM", unit_size, fam, True) if show_unit else (0.0, 0.0)
        lw, lh = art.measure("实时心率", label_size, "ui", False) if show_label else (0.0, 0.0)
        side_gap = K(6.0)
        side_w = (uw if show_unit else 0.0) + (lw if show_label else 0.0) + (side_gap if (show_unit and show_label) else 0.0)
        main_gap = K(10.0) if (show_unit or show_label) else 0.0
        total_w = nw + main_gap + side_w
        max_total = K(360.0) - 2.0 * K(20.0)
        if total_w > max_total > 0:
            num_size *= max(0.45, (max_total - main_gap - side_w) / max(1e-6, nw))
            nw, nh = art.measure(state["num_text"], num_size, fam, True)
            total_w = nw + main_gap + side_w
        x0 = X(180.0) - total_w / 2.0
        cy = Y(88.0)
        soft_shadow = ((0.0, 2.0 * K(1.0)), 6.0 * K(1.0), 0.74)
        nb = art.text(
            state["num_text"], x0, cy, num_size,
            gradient=num_grad, fill=num_fill, angle=angle, family=fam,
            opacity=num_alpha, anchor="lm", glow=num_glow,
            shadow=((0.0, 4.0 * K(1.0)), 12.0 * K(1.0), 0.35),
        )
        baseline = nb[1] + nb[3]
        sx = x0 + nw + main_gap
        if show_unit:
            art.text(
                "BPM", sx, baseline, unit_size, family=fam, bold=True, fill=text_c,
                opacity=0.95, anchor="ls", shadow=soft_shadow,
            )
            sx += uw + side_gap
        if show_label:
            art.text(
                "实时心率", sx, baseline, label_size, family="ui", bold=False, fill=text_c,
                opacity=0.80, anchor="ls", shadow=soft_shadow,
            )

    elif layout == "solo":
        num_size = K(112.0) * fs * num_scale
        nw, nh = art.measure(state["num_text"], num_size, fam, True)
        max_w = X(360.0) - X(0.0) - 2.0 * K(22.0)  # 设计宽 - 两侧留白
        max_h = (Y(176.0) - Y(0.0)) - 2.0 * K(14.0)
        ratio = min(1.0, max_w / max(1.0, nw), max_h / max(1.0, nh))
        if ratio < 0.999:
            num_size *= ratio
        art.text(
            state["num_text"], X(180.0), Y(88.0), num_size,
            gradient=num_grad, fill=num_fill, angle=angle, family=fam,
            opacity=num_alpha, anchor="mm",
            shadow=((0.0, 5.0 * K(1.0)), 16.0 * K(1.0), 0.38),
        )

    elif layout == "ring":
        cx, cy_ring = X(160.0), Y(160.0)
        radius = K(136.0)
        ring_r = K(148.0)
        ring_w = K(9.5)
        card = art.new_layer()
        art.gradient_ellipse(
            card, (cx - radius, cy_ring - radius, cx + radius, cy_ring + radius),
            _mix(card_c, (255, 255, 255), 0.07), _mix(card_c, (0, 0, 0), 0.10),
            160.0, alpha=min(0.97, card_alpha * 0.94 + 0.06),
        )
        art.ellipse(
            card, (cx - radius, cy_ring - radius, cx + radius, cy_ring + radius),
            outline=_mix(card_c, (255, 255, 255), 0.16), outline_alpha=1.0, width=1.0 * K(1.0),
        )
        art.composite(card)

        pct = 0.0
        if live and state["bpm"]:
            pct = max(0.03, min(1.0, (float(state["bpm"]) - 40.0) / 160.0))
        ring_layer = art.new_layer()
        track_alpha = 0.09 * (0.55 if offline else 1.0)
        art.ellipse(
            ring_layer, (cx - ring_r, cy_ring - ring_r, cx + ring_r, cy_ring + ring_r),
            outline=(255, 255, 255), outline_alpha=track_alpha, width=ring_w,
        )
        if pct > 0.0:
            arc_layer = art.new_layer()
            d_arc = ImageDraw.Draw(arc_layer)
            px_cx, px_cy = cx * art.sx, cy_ring * art.sy
            px_r = ring_r * (art.sx + art.sy) / 2.0
            px_w = max(2, int(round(ring_w * art.s)))
            steps = max(10, int(round(56 * pct)))
            total_span = 360.0 * pct
            prev_pt = None
            for i in range(steps + 1):
                frac = i / float(steps)
                ang = math.radians(-90.0 + total_span * frac)
                pt = (px_cx + px_r * math.cos(ang), px_cy + px_r * math.sin(ang))
                if prev_pt is not None:
                    col = _mix(accent, primary, frac)
                    d_arc.line([prev_pt, pt], fill=_rgba(col, 0.96), width=px_w)
                    rcap = px_w / 2.0
                    d_arc.ellipse((pt[0] - rcap, pt[1] - rcap, pt[0] + rcap, pt[1] + rcap), fill=_rgba(col, 0.96))
                prev_pt = pt
            art.composite(arc_layer)
        art.composite(ring_layer)

        # 内容
        heart_on = show_heart
        if heart_on:
            art.heart(cx, Y(108.0), K(36.0) * beat_scale, hc1, hc2, opacity=h_opacity, glow=heart_glow)
        main_cy = Y(168.0 if heart_on else 162.0)
        num_size = K(84.0) * fs * num_scale
        nw, nh = art.measure(state["num_text"], num_size, fam, True)
        unit_size = K(14.0) * fsl
        label_size = K(9.5) * fsl
        uw, uh = art.measure("BPM", unit_size, fam, True) if show_unit else (0.0, 0.0)
        lw, lh = art.measure("实时心率", label_size, "ui", False) if show_label else (0.0, 0.0)
        side_w = max(uw if show_unit else 0.0, lw if show_label else 0.0)
        side_h = (uh if show_unit else 0.0) + (lh if show_label else 0.0) + (2.0 * K(1.0) if (show_unit and show_label) else 0.0)
        has_side = side_w > 0.0
        gap_main = K(7.0) if has_side else 0.0
        total = nw + gap_main + side_w
        max_total = K(224.0)
        if total > max_total > 0:
            num_size *= max(0.45, (max_total - gap_main - side_w) / max(1e-6, nw))
            nw, nh = art.measure(state["num_text"], num_size, fam, True)
            total = nw + gap_main + side_w
        x0 = cx - total / 2.0
        nb = art.text(
            state["num_text"], x0, main_cy, num_size,
            gradient=num_grad, fill=num_fill, angle=angle, family=fam,
            opacity=num_alpha, anchor="lm", glow=num_glow, shadow=None,
        )
        if has_side:
            sx = x0 + nw + gap_main
            top = main_cy - side_h / 2.0
            if show_unit:
                art.text("BPM", sx, top, unit_size, family=fam, bold=True, fill=text_c, opacity=0.95, anchor="lt")
                top += uh + 2.0 * K(1.0)
            if show_label:
                art.text("实时心率", sx, top, label_size, family="ui", bold=False, fill=text_c, opacity=0.62, anchor="lt")
        draw_meta(cx, Y(224.0), align="m", base=9.4, scale=K(0.96))

    else:  # ecg
        card = art.new_layer()
        a1 = min(0.98, card_alpha * 1.08)
        a2 = max(0.05, card_alpha * 0.82)
        art.gradient_rounded(
            card, (X(6), Y(6), X(354), Y(170)), K(20),
            _mix(card_c, (255, 255, 255), 0.06), _mix(card_c, (0, 0, 0), 0.10),
            160.0, alpha=(a1 + a2) / 2.0,
        )
        art.composite(card)
        border = art.new_layer()
        art.rounded(
            border, (X(6), Y(6), X(354), Y(170)), K(20),
            outline=_mix(card_c, primary, 0.42), outline_alpha=1.0, width=1.15 * K(1.0),
        )
        art.composite(border)

        wave_on = show_wave and not hidden
        if wave_on:
            heart_on = show_heart
            if heart_on:
                art.heart(X(34.0), Y(88.0), K(40.0) * beat_scale, hc1, hc2, opacity=h_opacity, glow=heart_glow)
            num_x = 64.0 if heart_on else 28.0
            num_size = K(60.0) * fs * num_scale
            side_w_est = 0.0
            if show_unit:
                side_w_est = max(side_w_est, art.measure("BPM", K(12.5) * fsl, fam, True)[0])
            if show_label:
                side_w_est = max(side_w_est, art.measure("实时心率", K(8.8) * fsl, "ui", False)[0])
            avail_w = X(222.0) - X(num_x) - (K(5.0) + side_w_est if side_w_est > 0 else 0.0)
            nw_est, _ = art.measure(state["num_text"], num_size, fam, True)
            if nw_est > avail_w > 0:
                num_size *= max(0.45, avail_w / nw_est)
            nb = art.text(
                state["num_text"], X(num_x), Y(99.0), num_size,
                gradient=num_grad, fill=num_fill, angle=angle, family=fam,
                opacity=num_alpha, anchor="ls", glow=num_glow,
            )
            side_x = nb[0] + nb[2] + K(5.0)
            if show_unit:
                art.text("BPM", side_x, Y(74.0), K(12.5) * fsl, family=fam, bold=True, fill=text_c, opacity=0.95, anchor="ls")
            if show_label:
                art.text("实时心率", side_x, Y(91.0), K(8.8) * fsl, family="ui", bold=False, fill=text_c, opacity=0.62, anchor="ls")
            draw_meta(X(num_x), Y(124.0), align="l", base=8.6, scale=K(0.86))
            div = art.new_layer()
            art.line(div, [(X(228.0), Y(24.0)), (X(228.0), Y(152.0))], fill=(255, 255, 255), alpha=0.10, width=1.0 * K(1.0))
            art.composite(div)
            art.wave((X(240.0), Y(27.0), X(335.0), Y(149.0)), snap, live, primary, secondary, ecg=True, dim=offline)
        else:
            heart_on = show_heart
            if heart_on:
                art.heart(X(80.0), Y(64.0), K(44.0) * beat_scale, hc1, hc2, opacity=h_opacity, glow=heart_glow)
            num_x = 118.0 if heart_on else 82.0
            num_size = K(68.0) * fs * num_scale
            side_w_est = 0.0
            if show_unit:
                side_w_est = max(side_w_est, art.measure("BPM", K(15.0) * fsl, fam, True)[0])
            if show_label:
                side_w_est = max(side_w_est, art.measure("实时心率", K(10.0) * fsl, "ui", False)[0])
            avail_w = X(334.0) - X(num_x) - (K(8.0) + side_w_est if side_w_est > 0 else 0.0)
            nw_est, _ = art.measure(state["num_text"], num_size, fam, True)
            if nw_est > avail_w > 0:
                num_size *= max(0.45, avail_w / nw_est)
            nb = art.text(
                state["num_text"], X(num_x), Y(86.0), num_size,
                gradient=num_grad, fill=num_fill, angle=angle, family=fam,
                opacity=num_alpha, anchor="ls", glow=num_glow,
            )
            side_x = nb[0] + nb[2] + K(8.0)
            if show_unit:
                art.text("BPM", side_x, Y(64.0), K(15.0) * fsl, family=fam, bold=True, fill=text_c, opacity=0.95, anchor="ls")
            if show_label:
                art.text("实时心率", side_x, Y(82.0), K(10.0) * fsl, family="ui", bold=False, fill=text_c, opacity=0.62, anchor="ls")
            draw_meta(X(num_x), Y(110.0), align="l", base=10.0, scale=K(1.0))

    # ---------------- 悬停快捷按钮与缩放手柄
    if hover:
        buttons = toolbar_rects(w, h)
        layer = art.new_layer()
        for key, (x1, y1, x2, y2) in buttons:
            active = topmost if key == "topmost" else locked
            fill = _mix((18, 14, 26), accent, 0.34 if active else 0.06)
            edge = _mix((18, 14, 26), accent, 0.82) if active else (70, 66, 84)
            art.rounded(
                layer, (x1, y1, x2, y2), (y2 - y1) / 2.0,
                fill=fill, alpha=1.0, outline=edge, outline_alpha=1.0, width=1.0,
            )
        art.composite(layer)
        for key, (x1, y1, x2, y2) in buttons:
            active = topmost if key == "topmost" else locked
            label = "置顶" if key == "topmost" else "锁定"
            art.text(
                label, (x1 + x2) / 2.0, (y1 + y2) / 2.0, 9.5, family="ui", bold=True,
                fill=(255, 255, 255) if active else (230, 230, 240), opacity=1.0, anchor="mm",
            )
        if not locked:
            for off in (3.0, 7.0, 11.0):
                p1 = (w - 4.5 - off, h - 4.5)
                p2 = (w - 4.5, h - 4.5 - off)
                art.line(art.img, [p1, p2], fill=(10, 9, 16), width=2.0)
            for off in (3.0, 7.0, 11.0):
                p1 = (w - 4.5 - off, h - 4.5)
                p2 = (w - 4.5, h - 4.5 - off)
                art.line(art.img, [p1, p2], fill=_mix(text_c, (255, 255, 255), 0.28), width=1.2)

    return art.finalize()


# =========================================================================== 悬浮窗窗口
class FloatingHeartWindow:
    """桌面透明悬浮窗：拖拽移动、右下角缩放、悬停显示置顶/锁定、右键菜单。"""

    def __init__(self, app: Any):
        self.app = app
        # Windows：优先使用逐像素 Alpha 的分层窗口（真正的半透明与平滑抗锯齿，无黑边）；
        # 仅在系统不支持或提交失败时回退为色键透明。
        self._layered = bool(_WIN32_LAYERED_READY)
        self._layered_failed = False
        self._hwnd: int | None = None
        self._img: Image.Image | None = None
        self.win = tk.Toplevel(app)
        self.win.withdraw()
        self.win.overrideredirect(True)
        bg = "#000000" if self._layered else KEY_COLOR
        self.win.configure(bg=bg)
        if not self._layered:
            try:
                self.win.wm_attributes("-transparentcolor", KEY_COLOR)
            except tk.TclError:
                pass
            try:
                self.win.wm_attributes("-alpha", WINDOW_ALPHA)
            except tk.TclError:
                pass
        self.canvas = tk.Canvas(self.win, bg=bg, highlightthickness=0, bd=0, cursor="arrow")
        self.canvas.pack(fill="both", expand=True)

        self._photo: Any = None
        self._img_item: int | None = None
        self._display: dict[str, Any] = normalize_display(None)
        self._snap: dict[str, Any] = {}
        self._fcfg: dict[str, Any] = copy.deepcopy(FLOATING_DEFAULTS)
        self._visible = False
        self._hover = False
        self._leave_job: str | None = None
        self._menu: tk.Menu | None = None
        self._menu_vars: dict[str, tk.BooleanVar] = {}
        self._drag: dict[str, Any] | None = None
        self._size_logical = (float(FLOATING_DEFAULTS["width"]), float(FLOATING_DEFAULTS["height"]))
        self._geo_px = [0, 0, sc(FLOATING_DEFAULTS["width"]), sc(FLOATING_DEFAULTS["height"])]
        self._last_sig: Any = None
        self._now = time.time()
        self._pop_start = 0.0
        self._last_bpm: int | None = None
        self._last_render = 0.0
        self._closed = False
        # Windows 下用定时轮询读取光标与按键：分层窗口的像素级命中测试会把部分区域
        # 判给桌面或非 Tk 的包装窗口，Tk 的 <Enter>/<Motion>/<Button-1> 不可靠；
        # 其他平台继续使用 Tk 事件绑定。
        self._polling = bool(_WIN32_LAYERED_READY)
        self._poll_job: str | None = None
        self._prev_left = False
        self._prev_right = False
        self._pause_until = 0.0

        self._build_menu()
        if not self._polling:
            for seq, fn in (
                ("<Enter>", self._on_enter),
                ("<Leave>", self._on_leave),
                ("<Motion>", self._on_motion),
                ("<Button-1>", self._on_press),
                ("<B1-Motion>", self._on_drag),
                ("<ButtonRelease-1>", self._on_release),
                ("<Button-3>", self._on_context),
            ):
                self.canvas.bind(seq, fn)

    # ------------------------------------------------------------------ 菜单
    def _build_menu(self) -> None:
        menu = tk.Menu(self.win, tearoff=0)
        for key, label in (("topmost", "窗口置顶"), ("locked", "锁定位置")):
            var = tk.BooleanVar(master=self.win, value=bool(FLOATING_DEFAULTS[key]))
            self._menu_vars[key] = var
            menu.add_checkbutton(
                label=label, variable=var,
                command=lambda k=key: self.app.set_floating_option(k, bool(self._menu_vars[k].get())),
            )
        menu.add_separator()
        menu.add_command(label="恢复默认大小", command=self.app.reset_floating_size)
        menu.add_command(label="隐藏悬浮窗", command=lambda: self.app.set_floating_option("enabled", False))
        menu.configure(postcommand=self._sync_menu)
        self._menu = menu

    def _sync_menu(self) -> None:
        for key, var in self._menu_vars.items():
            var.set(bool(self._fcfg.get(key, FLOATING_DEFAULTS[key])))

    def _on_context(self, event: Any) -> str:
        self._set_hover(True)
        self._sync_menu()
        self._drag = None
        # 菜单弹出期间及关闭后短暂暂停输入轮询：选择菜单项的点击不能误触
        # 置顶 / 锁定按钮或触发拖动、缩放
        self._prev_left = True
        self._prev_right = True
        if self._menu is not None:
            try:
                self._menu.tk_popup(event.x_root, event.y_root)
            finally:
                try:
                    self._menu.grab_release()
                except tk.TclError:
                    pass
        self._pause_until = time.time() + 0.4
        self._prev_left = True
        self._prev_right = True
        return "break"

    # ------------------------------------------------------------------ 位置与显示
    def _screen_logical(self) -> tuple[float, float]:
        try:
            return self.win.winfo_screenwidth() / UI_SCALE, self.win.winfo_screenheight() / UI_SCALE
        except tk.TclError:
            return 1920.0 / UI_SCALE, 1080.0 / UI_SCALE

    def _default_pos(self, w: float, h: float) -> tuple[float, float]:
        sw, sh = self._screen_logical()
        x = max(8.0, sw - w - 28.0)
        y = max(8.0, min(72.0, sh - h - 8.0))
        return x, y

    def _clamp_pos(self, x: float, y: float, w: float, h: float) -> tuple[float, float]:
        # 范围取整个虚拟桌面（所有显示器）：允许多屏拖动与负坐标，允许部分贴边/出屏，
        # 但至少保留 48 逻辑像素在虚拟桌面内，保证鼠标能再次抓到
        vx, vy, vw, vh = virtual_screen_logical(self.win)
        keep = 48.0
        x = max(vx - (w - keep), min(vx + vw - keep, x))
        y = max(vy - (h - keep), min(vy + vh - keep, y))
        return x, y

    def _apply_geometry(self) -> None:
        w, h = self._size_logical
        x, y = self._resolve_pos(w, h)
        pw, ph = max(1, int(round(w * UI_SCALE))), max(1, int(round(h * UI_SCALE)))
        px, py = int(round(x * UI_SCALE)), int(round(y * UI_SCALE))
        self._geo_px = [px, py, pw, ph]
        try:
            self.canvas.configure(width=pw, height=ph)
            self.win.geometry(f"{pw}x{ph}+{px}+{py}")
        except tk.TclError:
            pass

    def _resolve_pos(self, w: float, h: float) -> tuple[float, float]:
        if self._drag and self._drag.get("mode") == "move":
            px, py = self._geo_px[0], self._geo_px[1]
            return px / UI_SCALE, py / UI_SCALE
        fx, fy = self._fcfg.get("x"), self._fcfg.get("y")
        if fx is None or fy is None:
            x, y = self._default_pos(w, h)
        else:
            x, y = float(fx), float(fy)
        return self._clamp_pos(x, y, w, h)

    def apply(self, snap: dict[str, Any], display: dict[str, Any], fcfg: dict[str, Any]) -> None:
        if self._closed:
            return
        self._snap = snap or {}
        self._display = normalize_display(display or {})
        self._fcfg = dict(fcfg)
        self._sync_topmost()
        if not self._visible:
            self._show()
            return
        if self._drag is None:
            new_size = (
                float(max(FLOATING_MIN_W, min(FLOATING_MAX_W, int(self._fcfg.get("width", 360))))),
                float(max(FLOATING_MIN_H, min(FLOATING_MAX_H, int(self._fcfg.get("height", 176))))),
            )
            size_changed = new_size != self._size_logical
            if size_changed:
                self._size_logical = new_size
            geom_changed = size_changed or not self._geo_matches_cfg()
            if geom_changed:
                self._apply_geometry()
                self._last_sig = None
        self._render_if_needed(force=False)

    def _geo_matches_cfg(self) -> bool:
        if self._drag is not None:
            return True
        w, h = self._size_logical
        x, y = self._resolve_pos(w, h)
        pw, ph = max(1, int(round(w * UI_SCALE))), max(1, int(round(h * UI_SCALE)))
        px, py = int(round(x * UI_SCALE)), int(round(y * UI_SCALE))
        return self._geo_px == [px, py, pw, ph]

    def _sync_topmost(self) -> None:
        top = bool(self._fcfg.get("topmost", True))
        try:
            self.win.wm_attributes("-topmost", top)
        except tk.TclError:
            pass
        if self._layered and self._visible:
            # Tk 调整扩展样式后确认 WS_EX_LAYERED 仍保留
            _layered_hwnd(self.win)

    def _show(self) -> None:
        self._visible = True
        self._apply_geometry()
        self._last_sig = None
        if self._layered:
            # 先提交分层画面再显示窗口，避免先闪出一帧空白底色
            self._render(force=True)
        try:
            self.win.deiconify()
            self.win.lift()
        except tk.TclError:
            pass
        self._render(force=True)
        self._start_poll()

    def hide(self) -> None:
        self._cancel_leave()
        self._stop_poll()
        if self._hover:
            self._hover = False
        if self._visible:
            self._visible = False
            try:
                self.win.withdraw()
            except tk.TclError:
                pass

    def destroy(self) -> None:
        if self._closed:
            return
        self._stop_poll()
        self._closed = True
        self._cancel_leave()
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 渲染与动画
    def _state_signature(self) -> Any:
        d = self._display
        snap = self._snap
        hist = snap.get("history") or []
        last = hist[-1] if isinstance(hist, list) and hist else None
        recv = (snap.get("receiver") or {}).get("state")
        return (
            tuple(sorted((k, repr(v)) for k, v in d.items())),
            snap.get("bpm"), bool(snap.get("live")), bool(snap.get("demo")),
            bool(snap.get("stale")), recv, snap.get("statusText"),
            snap.get("historyWindow"), snap.get("staleSeconds"),
            len(hist) if isinstance(hist, list) else 0,
            repr(last),
            self._size_logical[0], self._size_logical[1],
            self._hover, bool(self._fcfg.get("locked")), bool(self._fcfg.get("topmost")),
        )

    def _render_if_needed(self, force: bool = False) -> None:
        sig = self._state_signature()
        if not force and sig == self._last_sig:
            return
        self._render(force=True)

    def _render(self, force: bool = False) -> None:
        if self._closed or not self._visible:
            return
        self._last_sig = self._state_signature()
        self._last_render = time.time()
        w, h = self._size_logical
        pop = 0.0
        animate_on = bool(self._display.get("animate", True))
        if animate_on and self._pop_start > 0.0:
            elapsed = self._now - self._pop_start
            if 0.0 <= elapsed < 0.26:
                pop = 1.0 - elapsed / 0.26
            else:
                self._pop_start = 0.0
        try:
            img = render_floating(
                self._display, self._snap, w, h,
                hover=bool(self._hover and self._drag is None),
                now=self._now, pop=pop,
                locked=bool(self._fcfg.get("locked", False)),
                topmost=bool(self._fcfg.get("topmost", True)),
            )
            self._img = img
            if self._layered and not self._layered_failed:
                hwnd = _layered_hwnd(self.win)
                if hwnd and _layered_blit(hwnd, _hittable(img), self._geo_px[0], self._geo_px[1]):
                    self._hwnd = hwnd
                    self._photo = img
                    return
                # 极端情况（系统不支持分层窗口等）回退到色键透明渲染
                self._layered = False
                self._layered_failed = True
                try:
                    self.win.configure(bg=KEY_COLOR)
                    self.canvas.configure(bg=KEY_COLOR)
                    self.win.wm_attributes("-transparentcolor", KEY_COLOR)
                    self.win.wm_attributes("-alpha", WINDOW_ALPHA)
                except tk.TclError:
                    pass
                self._img_item = None
            photo = ImageTk.PhotoImage(_composite_on_key(img))
            self._photo = photo
            if self._img_item is None:
                self._img_item = self.canvas.create_image(0, 0, anchor="nw", image=photo)
            else:
                self.canvas.itemconfigure(self._img_item, image=photo)
        except Exception:
            # 渲染异常不应影响主程序；保留上一次画面
            pass

    def request_render(self) -> None:
        self._last_sig = None
        self._render_if_needed(force=True)

    def animate(self, now: float) -> None:
        if self._closed or not self._visible:
            return
        self._now = now
        state = _calc_state(self._display, self._snap)
        live = bool(state["live"])
        bpm = state["bpm"] if live else None
        if bpm is not None and bpm != self._last_bpm:
            self._pop_start = now
        self._last_bpm = bpm
        animate_on = bool(self._display.get("animate", True) and live)
        pop_active = self._pop_start > 0.0 and (now - self._pop_start) < 0.30
        if (animate_on or pop_active) and (now - self._last_render) >= 0.04:
            self._last_sig = None
            self._render(force=True)

    # ------------------------------------------------------------------ 悬停与坐标
    def _logical(self, event: Any) -> tuple[float, float]:
        return float(event.x) / UI_SCALE, float(event.y) / UI_SCALE

    def _set_hover(self, value: bool) -> None:
        if self._closed or not self._visible:
            return
        if value:
            self._cancel_leave()
        if bool(value) != self._hover:
            self._hover = bool(value)
            self._last_sig = None
            self._render(force=True)

    def _cancel_leave(self) -> None:
        if self._leave_job is not None:
            try:
                self.win.after_cancel(self._leave_job)
            except tk.TclError:
                pass
            self._leave_job = None

    def _on_enter(self, _e: Any) -> None:
        self._set_hover(True)

    def _on_leave(self, _e: Any) -> None:
        if self._drag is not None:
            return
        self._cancel_leave()
        try:
            self._leave_job = self.win.after(180, self._check_leave)
        except tk.TclError:
            self._leave_job = None

    def _check_leave(self) -> None:
        self._leave_job = None
        if self._closed or not self._visible or self._drag is not None:
            return
        try:
            px, py = self.win.winfo_pointerxy()
            x0, y0 = self.win.winfo_rootx(), self.win.winfo_rooty()
            w, h = self.win.winfo_width(), self.win.winfo_height()
            inside = x0 <= px < x0 + w and y0 <= py < y0 + h
        except tk.TclError:
            inside = False
        if inside:
            # 透明区域会穿透鼠标事件；只要指针还在悬浮窗矩形内就保持悬停工具栏，
            # 便于从画面移动到右上角按钮而不会中途消失
            if self._hover:
                try:
                    self._leave_job = self.win.after(200, self._check_leave)
                except tk.TclError:
                    self._leave_job = None
            return
        if self._hover:
            self._hover = False
            self._last_sig = None
            self._render(force=True)

    # ------------------------------------------------------------------ Windows 输入轮询
    def _start_poll(self) -> None:
        if not self._polling or self._closed:
            return
        self._prev_left = _button_down(_VK_LBUTTON)
        self._prev_right = _button_down(_VK_RBUTTON)
        if self._poll_job is None:
            try:
                self._poll_job = self.win.after(16, self._poll_input)
            except tk.TclError:
                self._poll_job = None

    def _stop_poll(self) -> None:
        self._drag = None
        if self._poll_job is not None:
            try:
                self.win.after_cancel(self._poll_job)
            except tk.TclError:
                pass
            self._poll_job = None

    def _poll_input(self) -> None:
        self._poll_job = None
        if self._closed or not self._visible:
            return
        try:
            if time.time() >= self._pause_until:
                self._poll_once()
        except Exception:  # noqa: BLE001
            pass
        finally:
            if not self._closed and self._visible:
                try:
                    self._poll_job = self.win.after(16, self._poll_input)
                except tk.TclError:
                    self._poll_job = None

    def _poll_once(self) -> None:
        """按光标位置与按键状态驱动悬停、点击、拖动与缩放（不依赖窗口消息命中测试）。"""
        pos = _cursor_px()
        if pos is None:
            return
        px, py = pos
        left = _button_down(_VK_LBUTTON)
        right = _button_down(_VK_RBUTTON)
        left_edge = left and not self._prev_left
        right_edge = right and not self._prev_right
        self._prev_left, self._prev_right = left, right
        gx, gy = self._geo_px[0], self._geo_px[1]
        lx, ly = (px - gx) / UI_SCALE, (py - gy) / UI_SCALE
        w, h = self._size_logical
        inside = 0.0 <= lx <= w and 0.0 <= ly <= h
        if inside and self._drag is None and self._layered and not self._layered_failed:
            # 未置顶时悬浮窗可能被其他窗口盖住：只有光标点最上层确实是悬浮窗才算命中
            hwnd = self._hwnd or _layered_hwnd(self.win)
            if not _window_covers(hwnd, px, py):
                inside = False
        ev = SimpleNamespace(x=px - gx, y=py - gy, x_root=px, y_root=py)
        if self._drag is not None:
            if left:
                self._on_drag(ev)
            else:
                self._on_release(ev)
            return
        if inside:
            if not self._hover:
                self._set_hover(True)
        elif self._hover:
            self._set_hover(False)
        self._update_cursor(lx, ly)
        if not inside:
            return
        if right_edge:
            self._on_context(ev)
            return
        if left_edge:
            self._on_press(ev)

    def _hit_test(self, lx: float, ly: float) -> str | None:
        w, h = self._size_logical
        if lx < 0 or ly < 0 or lx > w or ly > h:
            return None
        if self._hover:
            for key, (x1, y1, x2, y2) in toolbar_rects(w, h):
                if x1 <= lx <= x2 and y1 <= ly <= y2:
                    return key
        if self._hover and not self._fcfg.get("locked", False):
            gx1, gy1, gx2, gy2 = grip_rect(w, h)
            if gx1 <= lx <= gx2 and gy1 <= ly <= gy2:
                return "grip"
        return "body"

    def _update_cursor(self, lx: float, ly: float) -> None:
        hit = self._hit_test(lx, ly)
        if hit in ("topmost", "locked"):
            cur = "hand2"
        elif hit == "grip":
            cur = "size_nw_se"
        elif hit == "body" and not self._fcfg.get("locked", False):
            cur = "fleur"
        else:
            cur = "arrow"
        try:
            if str(self.canvas.cget("cursor")) != cur:
                self.canvas.configure(cursor=cur)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 鼠标交互
    def _on_motion(self, event: Any) -> None:
        if not self._visible or self._drag is not None:
            return
        lx, ly = self._logical(event)
        if not self._hover:
            self._set_hover(True)
        self._update_cursor(lx, ly)

    def _on_press(self, event: Any) -> str:
        if not self._visible:
            return "break"
        self._set_hover(True)
        lx, ly = self._logical(event)
        hit = self._hit_test(lx, ly)
        if hit in ("topmost", "locked"):
            self._drag = None
            target = bool(self._fcfg.get(hit, FLOATING_DEFAULTS[hit]))
            self.app.set_floating_option(hit, not target)
            return "break"
        if self._fcfg.get("locked", False):
            self._drag = None
            return "break"
        w, h = self._size_logical
        if hit == "grip":
            self._drag = {
                "mode": "resize",
                "root": (event.x_root, event.y_root),
                "w0": w, "h0": h, "moved": False,
            }
            try:
                self.canvas.configure(cursor="size_nw_se")
            except tk.TclError:
                pass
            return "break"
        self._drag = {
            "mode": "move",
            "root": (event.x_root, event.y_root),
            "geo": list(self._geo_px),
            "moved": False,
        }
        try:
            self.canvas.configure(cursor="fleur")
        except tk.TclError:
            pass
        return "break"

    def _on_drag(self, event: Any) -> str:
        if not self._visible or self._drag is None:
            return "break"
        drag = self._drag
        dx = float(event.x_root - drag["root"][0])
        dy = float(event.y_root - drag["root"][1])
        if abs(dx) > 0.5 or abs(dy) > 0.5:
            drag["moved"] = True
        if drag["mode"] == "move":
            pw, ph = drag["geo"][2], drag["geo"][3]
            # 以整个虚拟桌面（所有显示器）为范围限制位置，至少保留 48 逻辑像素在桌面内
            lx, ly = self._clamp_pos(
                (drag["geo"][0] + dx) / UI_SCALE, (drag["geo"][1] + dy) / UI_SCALE,
                pw / UI_SCALE, ph / UI_SCALE,
            )
            px, py = int(round(lx * UI_SCALE)), int(round(ly * UI_SCALE))
            self._geo_px = [px, py, pw, ph]
            try:
                self.win.geometry(f"{pw}x{ph}+{px}+{py}")
            except tk.TclError:
                pass
            return "break"
        if drag["mode"] == "resize":
            nw = drag["w0"] + dx / UI_SCALE
            nh = drag["h0"] + dy / UI_SCALE
            nw = max(float(FLOATING_MIN_W), min(float(FLOATING_MAX_W), round(nw)))
            nh = max(float(FLOATING_MIN_H), min(float(FLOATING_MAX_H), round(nh)))
            if (nw, nh) != self._size_logical:
                self._size_logical = (nw, nh)
                pw, ph = int(round(nw * UI_SCALE)), int(round(nh * UI_SCALE))
                px, py = self._geo_px[0], self._geo_px[1]
                self._geo_px = [px, py, pw, ph]
                try:
                    self.canvas.configure(width=pw, height=ph)
                    self.win.geometry(f"{pw}x{ph}+{px}+{py}")
                except tk.TclError:
                    pass
                self._last_sig = None
                self._render(force=True)
        return "break"

    def _on_release(self, event: Any) -> str:
        drag = self._drag
        if drag is None:
            return "break"
        self._drag = None
        if drag["mode"] == "move":
            if drag.get("moved"):
                px, py = self._geo_px[0], self._geo_px[1]
                self.app.save_floating_geometry({
                    "x": int(round(px / UI_SCALE)),
                    "y": int(round(py / UI_SCALE)),
                })
        elif drag["mode"] == "resize":
            w, h = self._size_logical
            self.app.save_floating_geometry({"width": int(round(w)), "height": int(round(h))})
        self._set_hover(True)
        lx, ly = self._logical(event)
        self._update_cursor(lx, ly)
        self._last_sig = None
        self._render(force=True)
        return "break"
