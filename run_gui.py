"""PulseCast 心率工坊启动入口：双击或运行 `python run_gui.py`。"""

from __future__ import annotations

import sys
import traceback


def _show_fatal(message: str) -> None:
    """图形环境启动失败时，尽量用弹窗和 stderr 同时提示。"""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror("PulseCast 启动失败", message)
        root.destroy()
    except Exception:
        pass
    try:
        if sys.stderr is not None:
            sys.stderr.write(message + "\n")
    except Exception:
        pass


def main() -> int:
    # 必须在创建任何 Tk 窗口之前声明 DPI 感知，否则 125% 等缩放下整窗会被位图放大发糊
    try:
        from pulsecast.dpi import enable_dpi_awareness

        enable_dpi_awareness()
    except Exception:  # noqa: BLE001
        pass
    try:
        from pulsecast.gui import main as gui_main
    except Exception as exc:  # noqa: BLE001
        _show_fatal(
            "无法加载图形界面组件：\n"
            f"{exc}\n\n"
            "请确认使用带有 tkinter 的 Python 3.11 运行，并已双击执行“自动安装依赖（运行一次即可）.bat”。"
        )
        return 1
    try:
        gui_main()
        return 0
    except Exception:  # noqa: BLE001
        _show_fatal("PulseCast 运行时发生错误：\n\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
