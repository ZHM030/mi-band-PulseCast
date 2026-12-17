"""Windows 高 DPI 适配：在创建 Tk 窗口之前声明进程 DPI 感知并换算 UI 缩放。

Tk 8.6 自身不是 DPI 感知程序。若不声明，Windows 会以 96 DPI 渲染后整窗位图拉伸
（125% 下发糊）；声明系统级 DPI 感知后，Tk 直接按物理像素渲染，再配合
``widgets.UI_SCALE`` 对界面尺寸做等比缩放即可保持清晰与原有视觉比例。
"""

from __future__ import annotations

import sys

_enabled = False


def enable_dpi_awareness() -> bool:
    """声明进程为 System DPI Aware（在创建 tk.Tk 之前调用；可重复调用）。"""
    global _enabled
    if _enabled:
        return True
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        # 优先 shcore（Windows 8.1+）：1 = PROCESS_SYSTEM_DPI_AWARE。
        # 若 exe 清单已声明更高等级（如 PerMonitorV2），此调用会失败，保持现有设置即可。
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:  # noqa: BLE001
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:  # noqa: BLE001
                pass
        _enabled = True
    except Exception:  # noqa: BLE001
        pass
    return _enabled


def system_dpi() -> int:
    """返回系统 DPI（96 为 100% 缩放）；不可用时返回 0。"""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes

        user32 = ctypes.windll.user32
        try:
            dpi = int(user32.GetDpiForSystem())  # Windows 10 1607+
            if 72 <= dpi <= 480:
                return dpi
        except Exception:  # noqa: BLE001
            pass
        try:
            gdi32 = ctypes.windll.gdi32
            hdc = user32.GetDC(0)
            if hdc:
                try:
                    dpi = int(gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSX
                finally:
                    user32.ReleaseDC(0, hdc)
                if 72 <= dpi <= 480:
                    return dpi
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass
    return 0
