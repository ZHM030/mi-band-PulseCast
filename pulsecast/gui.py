"""PulseCast 桌面图形控制台（Tkinter）。"""

from __future__ import annotations

import math
import os
import sys
import time
import tkinter as tk
import tkinter.ttk as ttk
import webbrowser
from tkinter import colorchooser
from typing import Any, Callable

from . import workout_ui as workout_ui_mod
from .chart import SMOOTH_STEPS, smooth_steps, split_segments
from .config import normalize_mac
from .controller import PulseController
from .paths import resource_dir
from .themes import FONT_LABELS, LAYOUT_LABELS, LAYOUTS, PRESETS, normalize_display, normalize_hex
from .workout_ui import WorkoutPanel
from . import widgets as W
from .widgets import sc, scf
from .widgets import (
    ACCENT_TEXT, AMBER, AXIS, BADGE_BG, BG, BLUE, BORDER, BORDER_LIGHT, CARD, CARD_BORDER,
    CARD_SUB, CHART_EMPTY_AXIS, CHART_LABEL, DIM, DIVIDER, ERROR_TEXT, FEED_OK, FIELD_BG, FONT_NUM,
    FONT_UI, GREEN, GRID, GRID_SOFT, HEART_GLOW_1, HEART_GLOW_2, HEART_IDLE_1, HEART_IDLE_2,
    HEART_IDLE_3, INPUT_DISABLED_BG, INPUT_ERROR_BORDER, LOG_BG, LOG_INFO, LOG_SELECT, LOG_TIME,
    MUTED, NUM_OFF, NUM_STALE, ORANGE, PANEL, PANEL_2, PRESET_COLORS, RED, SOFT_LABEL, SUCCESS_TEXT,
    SWATCH_OUTLINE, SWATCH_OUTLINE_HOVER, TEXT,
    TEXT_SOFT, TIP_ACCENT, TIP_MUTED, UNIT_OFF, URL_FG, URL_OFF, WARN_TEXT, ZONE_IDLE, ZONE_LIVE,
)

APP_TITLE = "PulseCast 心率工坊 · 直播控制台"


def zone_for(bpm: int | None) -> str:
    if bpm is None:
        return "待机"
    if bpm < 50:
        return "偏低"
    if bpm < 60:
        return "静息"
    if bpm < 100:
        return "日常"
    if bpm < 120:
        return "热身"
    if bpm < 140:
        return "燃脂"
    if bpm < 160:
        return "有氧"
    if bpm < 180:
        return "无氧"
    return "极限"


def _nice_step(raw: float) -> float:
    """把纵轴刻度跨度收敛到 1/2/5/10 × 10^n 的“整齐”步长。"""
    if raw <= 0:
        return 10.0
    mag = 10.0 ** math.floor(math.log10(raw))
    norm = raw / mag
    mult = 1 if norm <= 1.5 else 2 if norm <= 3 else 5 if norm <= 7 else 10
    return mult * mag


# =========================================================================== 实时心率卡片
class HeartCard(tk.Frame):
    def __init__(self, master: tk.Misc, app: "PulseCastApp | None" = None):
        super().__init__(master, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        self.app = app
        head = tk.Frame(self, bg=CARD)
        head.pack(fill="x", padx=sc(18), pady=(sc(14), 0))
        tk.Label(head, text="实时心率", font=W.ui_font(11, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        self.source_lbl = tk.Label(head, text="等待数据", font=W.ui_font(8), fg=MUTED, bg=CARD)
        self.source_lbl.pack(side="right")

        # 桌面悬浮窗开关：是否显示悬浮窗 / 窗口置顶（与悬浮窗悬停快捷按钮、右键菜单双向同步）
        ctrl = tk.Frame(head, bg=CARD)
        ctrl.pack(side="right", padx=(sc(4), sc(10)))
        for title, attr, cmd in (
            ("悬浮窗", "sw_float", self._on_float_toggle),
            ("置顶", "sw_topmost", self._on_topmost_toggle),
        ):
            tk.Label(ctrl, text=title, font=W.ui_font(8), fg=MUTED, bg=CARD).pack(side="left")
            sw = W.ToggleSwitch(ctrl, value=(attr == "sw_topmost"), command=cmd, bg=CARD)
            sw.pack(side="left", padx=(sc(4), sc(8)))
            setattr(self, attr, sw)

        self.canvas = tk.Canvas(self, bg=CARD, height=sc(204), highlightthickness=0, bd=0)
        self.canvas.pack(fill="x", padx=sc(6), pady=(sc(2), 0))
        self.canvas.bind("<Configure>", lambda e: self.redraw())

        stats = tk.Frame(self, bg=CARD)
        stats.pack(fill="x", padx=sc(18), pady=(sc(2), sc(14)))
        self.stat_vars: dict[str, tk.StringVar] = {}
        for i, (key, label) in enumerate((("max", "本次最高"), ("min", "本次最低"), ("avg", "本次平均"))):
            stats.grid_columnconfigure(i, weight=1, uniform="stat")
            cell = tk.Frame(stats, bg=CARD)
            cell.grid(row=0, column=i, sticky="w")
            tk.Label(cell, text=label, font=W.ui_font(8), fg=MUTED, bg=CARD).pack(anchor="w")
            row = tk.Frame(cell, bg=CARD)
            row.pack(anchor="w", pady=(sc(1), 0))
            var = tk.StringVar(value="—")
            tk.Label(row, textvariable=var, font=W.num_font(17, "bold"), fg=TEXT, bg=CARD).pack(side="left")
            tk.Label(row, text="BPM", font=W.num_font(8, "bold"), fg=DIM, bg=CARD).pack(side="left", padx=(sc(4), 0), pady=(sc(5), 0))
            self.stat_vars[key] = var

        self._snap: dict[str, Any] | None = None
        self._phase = 0.0
        self._last_bpm: int | None = None
        # 实时心率折线图数据：(服务端时间戳, bpm)，来自 AppState 快照
        self._history: list[tuple[float, int]] = []
        self._clock_offset = 0.0
        self._window = 60.0

    def _on_float_toggle(self, value: bool) -> None:
        if self.app is not None:
            self.app.set_floating_option("enabled", bool(value))

    def _on_topmost_toggle(self, value: bool) -> None:
        if self.app is not None:
            self.app.set_floating_option("topmost", bool(value))

    def sync_floating(self, fcfg: dict[str, Any]) -> None:
        """同步悬浮窗开关状态到实时心率卡片（不触发回调）。"""
        enabled = bool(fcfg.get("enabled", False))
        topmost = bool(fcfg.get("topmost", True))
        if self.sw_float.get() != enabled:
            self.sw_float.set(enabled)
        if self.sw_topmost.get() != topmost:
            self.sw_topmost.set(topmost)

    def _source_info(self, snap: dict[str, Any]) -> tuple[str, str]:
        recv = snap.get("receiver", {})
        state = recv.get("state", "stopped")
        if snap.get("live"):
            return ("模拟数据" if snap.get("demo") else "蓝牙广播", AMBER if snap.get("demo") else GREEN)
        if state == "stopped":
            return ("已停止", DIM)
        if state == "error":
            return ("接收异常", RED)
        if state == "stale":
            return ("信号中断", AMBER)
        if state == "scanning":
            return ("扫描中", BLUE)
        return ("等待数据", MUTED)

    def update_state(self, snap: dict[str, Any]) -> None:
        prev = self._snap
        self._snap = snap
        self._ingest_history(snap)
        text, color = self._source_info(snap)
        self.source_lbl.configure(text="● " + text, fg=color)
        stats = snap.get("stats", {})
        for key in ("max", "min", "avg"):
            val = stats.get(key) if stats.get("count") else None
            if key == "avg" and val is not None:
                self.stat_vars[key].set(f"{float(val):.0f}")
            else:
                self.stat_vars[key].set("—" if val is None else str(val))
        self.redraw()

    def _ingest_history(self, snap: dict[str, Any]) -> None:
        """读取快照中的时间基准、窗口与心率采样；异常条目直接忽略。"""
        srv = snap.get("serverTime")
        if isinstance(srv, (int, float)) and srv > 0:
            self._clock_offset = float(srv) - time.time()
        win = snap.get("historyWindow")
        if isinstance(win, (int, float)) and win > 0:
            self._window = float(win)
        raw = snap.get("history")
        pts: list[tuple[float, int]] = []
        if isinstance(raw, list):
            for item in raw:
                if not isinstance(item, (list, tuple)) or len(item) < 2:
                    continue
                try:
                    ts, val = float(item[0]), int(round(float(item[1])))
                except (TypeError, ValueError):
                    continue
                if ts > 0 and 20 <= val <= 260:
                    pts.append((ts, val))
        pts.sort(key=lambda p: p[0])
        self._history = pts

    def _chart_points(self, now: float) -> tuple[list[tuple[float, int]], float]:
        """返回展示窗口内的采样点与服务端“当前时间”。"""
        t_now = now + self._clock_offset
        t0 = t_now - self._window
        pts = [(ts, val) for ts, val in self._history if t0 <= ts <= t_now + 0.05]
        return pts, t_now

    def _empty_chart_text(self, snap: dict[str, Any]) -> str:
        recv = (snap.get("receiver") or {}).get("state", "stopped")
        if snap.get("live"):
            return "正在采集心率数据…"
        if recv == "stopped":
            return "接收已停止 · 等待心率数据"
        if recv == "error":
            return "心率接收异常 · 等待恢复"
        if recv == "scanning":
            return "正在搜索手环 · 等待心率数据"
        if recv == "stale" or snap.get("stale"):
            return "信号中断 · 等待心率恢复"
        return "等待心率数据…"

    def animate(self, now: float) -> None:
        snap = self._snap or {}
        bpm = snap.get("bpm") if snap.get("live") else None
        if bpm:
            period = 60.0 / max(40.0, float(bpm))
            self._phase = (now % period) / period
        self.redraw()

    def redraw(self) -> None:
        c = self.canvas
        c.delete("all")
        w = max(sc(340), c.winfo_width() if c.winfo_width() > 10 else sc(368))
        h = sc(204)
        snap = self._snap or {}
        live = bool(snap.get("live"))
        demo = bool(snap.get("demo"))
        bpm = snap.get("bpm")
        recv_state = (snap.get("receiver") or {}).get("state", "stopped")

        # 顶部柔和主题光晕（用多个半透明感的同心圆模拟）
        for r, color in ((sc(150), HEART_GLOW_1), (sc(104), HEART_GLOW_2)):
            c.create_oval(sc(20) - r, sc(62) - r, sc(20) + r, sc(62) + r, fill=color, outline="")

        # 心形：分层绘制模拟辉光与跳动缩放
        ph = self._phase if live else 0.28
        if live and ph < 0.36:
            e = math.sin(math.pi * ph / 0.36) ** 1.4
        else:
            e = 0.0
        scale = 1.0 + 0.14 * e
        hx, hy = sc(46), sc(64)
        if live:
            # 心跳扩散环
            rr = sc(25) + sc(26) * ph
            ring_col = W.mix(CARD, RED, max(0.0, (1.0 - ph)) * 0.38)
            c.create_oval(hx - rr, hy - rr, hx + rr, hy + rr, outline=ring_col, width=scf(1.4))
            c.create_text(hx, hy - sc(2), text="♥", font=("Segoe UI Symbol", int(48 * scale) + 7, "bold"), fill=W.mix(CARD, RED, 0.18))
            c.create_text(hx, hy - sc(2), text="♥", font=("Segoe UI Symbol", int(44 * scale) + 2, "bold"), fill=W.mix(CARD, RED, 0.45))
            c.create_text(hx, hy - sc(2), text="♥", font=("Segoe UI Symbol", int(41 * scale), "bold"), fill=RED)
            c.create_text(hx + sc(1), hy - sc(2), text="♥", font=("Segoe UI Symbol", int(41 * scale) - 1, "bold"), fill=W.lighten(RED, 0.28))
        else:
            heart_col = RED if demo else HEART_IDLE_1
            c.create_text(hx, hy - sc(2), text="♥", font=("Segoe UI Symbol", 40, "bold"), fill=heart_col if live else HEART_IDLE_2)
            if demo:
                c.create_text(hx, hy - sc(2), text="♥", font=("Segoe UI Symbol", 39, "bold"), fill=HEART_IDLE_3)

        # 大号心率数字
        has_value = bpm is not None
        num_text = str(bpm) if has_value else "--"
        num_color = TEXT if live else (NUM_STALE if has_value and recv_state == "stale" else NUM_OFF)
        num_id = c.create_text(sc(84), sc(63), text=num_text, anchor="w", font=W.num_font(70, "bold"), fill=num_color)
        bbox = c.bbox(num_id) or (sc(84), sc(20), sc(190), sc(108))

        # 单位与区间
        ux = bbox[2] + sc(10)
        unit_color = TEXT if live else UNIT_OFF
        c.create_text(ux, sc(46), text="BPM", anchor="w", font=W.num_font(17, "bold"), fill=unit_color)
        if live and bpm is not None:
            z_txt, z_col = zone_for(bpm), ZONE_LIVE
        elif demo and has_value:
            z_txt, z_col = "演示", AMBER
        elif recv_state == "stale":
            z_txt, z_col = "信号中断", AMBER
        elif recv_state == "scanning":
            z_txt, z_col = "等待广播", BLUE
        elif recv_state == "error":
            z_txt, z_col = "蓝牙异常", RED
        else:
            z_txt, z_col = "待机", ZONE_IDLE
        c.create_text(ux + sc(1), sc(72), text=z_txt, anchor="w", font=W.ui_font(9, "bold"), fill=z_col)

        # 底部实时心率折线图（横轴时间、纵轴 bpm）
        self._draw_chart(c, w, h, snap, live)

    # ------------------------------------------------------------------ 心率折线图
    def _draw_chart(self, c: tk.Canvas, w: int, h: int, snap: dict[str, Any], live: bool) -> None:
        pts, t_now = self._chart_points(time.time())
        plot_l, plot_r = sc(30.0), w - sc(12.0)
        plot_t, plot_b = sc(126.0), h - sc(18.0)
        plot_w, plot_h = plot_r - plot_l, plot_b - plot_t
        if plot_w < sc(40) or plot_h < sc(20):
            return
        grid_col = CARD_BORDER
        axis_col = AXIS
        label_col = CHART_LABEL

        # 空态 / 异常态：骨架网格 + 状态说明
        if not pts:
            c.create_line(plot_l, plot_t, plot_l, plot_b, plot_r, plot_b, fill=axis_col, width=1)
            for i in (1, 2):
                gy = plot_t + plot_h * i / 3
                c.create_line(plot_l, gy, plot_r, gy, fill=grid_col, width=1)
            c.create_text(
                (plot_l + plot_r) / 2, (plot_t + plot_b) / 2,
                text=self._empty_chart_text(snap), font=W.ui_font(8), fill=CHART_EMPTY_AXIS,
            )
            return

        # 纵轴范围：贴合当前窗口数据并取整刻度
        vals = [v for _, v in pts]
        vmin, vmax = min(vals), max(vals)
        vpad = max(4.0, (vmax - vmin) * 0.16)
        lo = max(20.0, vmin - vpad)
        hi = min(260.0, vmax + vpad)
        if hi - lo < 12:
            mid = (hi + lo) / 2
            lo, hi = max(20.0, mid - 6), min(260.0, mid + 6)
        intervals = 2 if plot_h < sc(86) else 3
        step = max(5.0, _nice_step((hi - lo) / intervals))
        lo = math.floor(lo / step) * step
        hi = max(lo + step, math.ceil(hi / step) * step)
        guard = 0
        while (hi - lo) / step > intervals + 1 and guard < 6:
            step = max(step + 5, _nice_step(step * 1.8))
            lo = math.floor(lo / step) * step
            hi = max(lo + step, math.ceil(hi / step) * step)
            guard += 1

        t0 = t_now - self._window

        def x_of(ts: float) -> float:
            return plot_l + max(0.0, min(1.0, (ts - t0) / self._window)) * plot_w

        def y_of(val: float) -> float:
            return plot_b - max(0.0, min(1.0, (val - lo) / (hi - lo))) * plot_h

        # 横向网格与纵轴刻度（bpm）
        tv, last_label_y = lo, 9999.0
        while tv <= hi + 1e-6:
            ty = y_of(tv)
            c.create_line(plot_l, ty, plot_r, ty, fill=grid_col, width=1)
            if last_label_y - ty >= sc(13):
                c.create_text(plot_l - sc(5), ty, text=str(int(round(tv))), anchor="e", font=W.num_font(7), fill=label_col)
                last_label_y = ty
            tv += step

        # 纵向时间网格与横轴时间标签（按整 15 秒对齐）
        step_t = 10.0 if self._window <= 40 else 15.0
        tt = math.ceil(t0 / step_t) * step_t
        last_label_x = -9999.0
        while tt <= t_now + 1e-6:
            tx = plot_l + (tt - t0) / self._window * plot_w
            c.create_line(tx, plot_t, tx, plot_b, fill=GRID_SOFT, width=1)
            if plot_l + sc(24) < tx < plot_r - sc(24) and tx - last_label_x >= sc(48):
                c.create_text(
                    tx, plot_b + sc(4), text=time.strftime("%H:%M:%S", time.localtime(tt)),
                    anchor="n", font=W.num_font(7), fill=label_col,
                )
                last_label_x = tx
            tt += step_t

        # 坐标轴
        c.create_line(plot_l, plot_t, plot_l, plot_b, fill=axis_col, width=1)
        c.create_line(plot_l, plot_b, plot_r, plot_b, fill=axis_col, width=1)

        # 按时间分段：仅在信号中段形成明显缺口时断开；常规采样周期内始终连成折线
        segments = split_segments(pts, stale_seconds=snap.get("staleSeconds"))
        # 实时状态下把首/尾读数水平保持到画布两侧：手环上报稀疏（未开运动模式约
        # 20 秒一包）时，曲线不会随时间回缩而在左右两端露出空白块
        if live and segments:
            head_seg = segments[0]
            if head_seg[0][0] > t0 + 0.05:
                head_seg.insert(0, (t0, head_seg[0][1]))
            tail_seg = segments[-1]
            if tail_seg[-1][0] < t_now - 0.05:
                tail_seg.append((t_now, tail_seg[-1][1]))

        area_col = W.mix(CARD, RED, 0.10) if live else W.mix(CARD, RED, 0.06)
        for seg in segments:
            if len(seg) < 2:
                continue
            pixel_pts = [(x_of(ts), y_of(val)) for ts, val in seg]
            steps = smooth_steps(pixel_pts, SMOOTH_STEPS)
            if not steps:
                continue
            path = [steps[0][0]]
            for sub in steps:
                path.extend(sub[1:])
            coords: list[float] = [path[0][0], plot_b]
            for px, py in path:
                coords.extend((px, py))
            coords.extend((path[-1][0], plot_b))
            c.create_polygon(coords, fill=area_col, outline="")
            # 逐段平滑曲线：经过每个原始采样点，按横向位置做主色 → 亮橙渐变
            for sub in steps:
                mid_x = (sub[0][0] + sub[-1][0]) / 2.0
                frac = max(0.0, min(1.0, (mid_x - plot_l) / plot_w))
                col = W.mix(RED, ORANGE, frac)
                if not live:
                    col = W.mix(CARD, col, 0.52)
                flat: list[float] = []
                for px, py in sub:
                    flat.extend((px, py))
                c.create_line(flat, fill=col, width=scf(2.0), capstyle=tk.ROUND, joinstyle=tk.ROUND)

        # 采样点轻量标记：每个真实采样在折线上以同色系小圆点呈现，点密集时自动缩小
        n_pts = len(pts)
        if n_pts >= 2:
            gap_px = max(1.0, (x_of(pts[-1][0]) - x_of(pts[0][0])) / (n_pts - 1))
        else:
            gap_px = scf(28.0)
        dot_r = max(scf(0.95), min(scf(2.0), max(scf(0.9), gap_px * 0.24)))
        for ts, val in pts:
            dx, dy = x_of(ts), y_of(val)
            frac = max(0.0, min(1.0, (dx - plot_l) / plot_w))
            dcol = W.mix(RED, ORANGE, frac)
            if not live:
                dcol = W.mix(CARD, dcol, 0.58)
            c.create_oval(dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r, fill=dcol, outline="")

        # 最新采样点：在最后一个采样位置做轻微强调（不附加文字标签）
        last_ts, last_val = pts[-1]
        lx, ly = x_of(last_ts), y_of(last_val)
        if live:
            r1, r2 = sc(5), sc(3)
            c.create_oval(lx - r1, ly - r1, lx + r1, ly + r1, outline=W.mix(CARD, ORANGE, 0.42), width=1)
            c.create_oval(lx - r2, ly - r2, lx + r2, ly + r2, fill=ORANGE, outline="#FFD2A6")
        else:
            r3 = scf(3.5)
            c.create_oval(lx - r3, ly - r3, lx + r3, ly + r3, fill=CARD, outline=AMBER, width=scf(1.6))


# =========================================================================== 状态与广播卡片
class StatusCard(tk.Frame):
    def __init__(self, master: tk.Misc, app: "PulseCastApp"):
        super().__init__(master, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        self.app = app
        wrap = tk.Frame(self, bg=CARD)
        wrap.pack(fill="both", expand=True, padx=sc(18), pady=(sc(14), sc(13)))

        head = tk.Frame(wrap, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="连接与广播", font=W.ui_font(11, "bold"), fg=TEXT, bg=CARD).pack(side="left")

        self.conn_lbl = tk.Label(wrap, text="● 等待启动", font=W.ui_font(10, "bold"), fg=DIM, bg=CARD, anchor="w")
        self.conn_lbl.pack(fill="x", pady=(sc(11), sc(1)))
        self.msg_lbl = tk.Label(wrap, text="点击右上角“启动服务”开始接收心率并广播页面", font=W.ui_font(8), fg=MUTED, bg=CARD, anchor="w", justify="left", wraplength=sc(330))
        self.msg_lbl.pack(fill="x", pady=(0, sc(8)))

        info = tk.Frame(wrap, bg=CARD)
        info.pack(fill="x")
        info.grid_columnconfigure(1, weight=1)
        self._info_labels: dict[str, tk.Label] = {}
        for row, (key, title) in enumerate((("device", "目标设备"), ("source", "数据来源"), ("updated", "最后更新"))):
            tk.Label(info, text=title, font=W.ui_font(8), fg=DIM, bg=CARD, anchor="nw", width=8).grid(row=row, column=0, sticky="nw", pady=(sc(2), sc(3)))
            val = tk.Label(info, text="—", font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD, anchor="nw", justify="left", wraplength=sc(246))
            val.grid(row=row, column=1, sticky="nw", pady=(sc(2), sc(3)))
            self._info_labels[key] = val

        tk.Frame(wrap, bg=BORDER, height=sc(1)).pack(fill="x", pady=(sc(9), sc(9)))

        tk.Label(wrap, text="直播叠加地址 · OBS 浏览器源", font=W.ui_font(8), fg=DIM, bg=CARD, anchor="w").pack(fill="x")
        url_row = tk.Frame(wrap, bg=CARD)
        url_row.pack(fill="x", pady=(sc(3), sc(5)))
        self.url_lbl = tk.Label(url_row, text="http://127.0.0.1:3030/", font=W.mono_font(9, "bold"), fg=URL_FG, bg=CARD, cursor="hand2", anchor="w")
        self.url_lbl.pack(side="left")
        self.url_lbl.bind("<Button-1>", lambda e: app.open_page())
        self.btn_copy = W.RoundedButton(url_row, "复制", self._copy_url, kind="soft", height=26, font=W.ui_font(8, "bold"), padx=10, radius=8)
        self.btn_copy.pack(side="right")

        btns = tk.Frame(wrap, bg=CARD)
        btns.pack(fill="x", pady=(0, sc(8)))
        self.btn_open = W.RoundedButton(btns, "打开显示页", lambda: app.open_page(), kind="secondary", height=30, font=W.ui_font(8, "bold"), padx=12, radius=9)
        self.btn_open.pack(side="left")
        self.btn_editor = W.RoundedButton(btns, "页面编辑器", lambda: app.open_editor(), kind="secondary", height=30, font=W.ui_font(8, "bold"), padx=12, radius=9)
        self.btn_editor.pack(side="left", padx=(sc(7), 0))

        self.feed_caption = tk.Label(wrap, text="HRCounter 兼容源（替代 TXT.TO.HRCounter）", font=W.ui_font(8), fg=DIM, bg=CARD, anchor="w")
        self.feed_caption.pack(fill="x")
        self.feed_lbl = tk.Label(wrap, text="http://localhost:2548/ · 未启动", font=W.mono_font(8), fg=SOFT_LABEL, bg=CARD, anchor="w", justify="left", wraplength=sc(330))
        self.feed_lbl.pack(fill="x", pady=(sc(2), 0))

        # 左下角提示：开启手环运动模式可提升准确性与上报频率
        tip_box = tk.Frame(wrap, bg=CARD)
        tip_box.pack(fill="x", side="bottom", pady=(sc(6), 0))
        tk.Label(
            tip_box,
            text="提示：请开启手环运动模式，以增加数据准确性并降低心率上报延迟时间。",
            font=W.ui_font(8, "bold"), fg=TIP_ACCENT, bg=CARD, anchor="w", justify="left", wraplength=sc(330),
        ).pack(fill="x")
        tk.Label(
            tip_box,
            text="页面默认透明背景并自动适配画幅，可直接作为 OBS 浏览器源叠加；更多样式请在“页面编辑器”中调整。",
            font=W.ui_font(8), fg=TIP_MUTED, bg=CARD, anchor="w", justify="left", wraplength=sc(330),
        ).pack(fill="x", pady=(sc(3), 0))

    def _copy_url(self) -> None:
        self.app.copy_text(self._url, self.btn_copy)

    def update_state(self, snap: dict[str, Any], cfg: dict[str, Any]) -> None:
        recv = snap.get("receiver", {})
        state = recv.get("state", "stopped")
        live = bool(snap.get("live"))

        if live:
            if snap.get("demo"):
                conn, conn_col = "演示模式 · 正在输出模拟心率", AMBER
            else:
                conn, conn_col = "已连接 · 正在接收心率广播", GREEN
        elif state == "stopped":
            conn, conn_col = "已停止 · 等待启动", DIM
        elif state == "scanning":
            conn, conn_col = "扫描中 · 寻找小米手环广播", BLUE
        elif state == "stale":
            conn, conn_col = "信号中断 · 等待下一次广播", AMBER
        elif state == "error":
            conn, conn_col = "蓝牙接收异常", RED
        elif state == "receiving":
            conn, conn_col = "正在接收", GREEN
        else:
            conn, conn_col = "等待数据", MUTED
        self.conn_lbl.configure(text="● " + conn, fg=conn_col)
        self.msg_lbl.configure(text=recv.get("message") or "—")

        if snap.get("deviceName"):
            dev = f"{snap.get('deviceName')} · {snap.get('deviceAddress') or '—'}"
        else:
            mac = cfg["receiver"].get("mac") or ""
            dev = "自动识别 · 等待首个有效手环" if not mac else f"指定 MAC · {mac}"
        self._info_labels["device"].configure(text=dev)

        if live:
            src = "演示数据（模拟）" if snap.get("demo") else "小米手环 BLE 心率广播"
        elif state == "scanning":
            src = "尚未收到心率广播"
        else:
            src = "—"
        self._info_labels["source"].configure(text=src)

        age = snap.get("age")
        if snap.get("bpm") is None:
            upd = "尚未收到数据"
        elif live:
            upd = f"{age:.1f} 秒前 · {snap.get('bpm')} BPM"
        else:
            upd = f"{age:.1f} 秒前（已超时）" if age is not None else "—"
        self._info_labels["updated"].configure(text=upd)

        server = snap.get("server", {})
        self._url = server.get("url", "http://127.0.0.1:3030/")
        self.url_lbl.configure(text=self._url, fg=URL_FG if server.get("httpRunning") else URL_OFF)
        self.btn_open.set_enabled(bool(server.get("httpRunning")))
        self.btn_editor.set_enabled(bool(server.get("httpRunning")))

        feed_port = server.get("feedPort", cfg["server"]["feed_port"])
        feed_url = f"http://localhost:{feed_port}/"
        if server.get("feedRunning"):
            self.feed_lbl.configure(text=f"{feed_url} · 运行中（返回 JSON）", fg=FEED_OK)
        elif not server.get("feedEnabled", True):
            self.feed_lbl.configure(text="已在接收设置中关闭", fg=DIM)
        elif server.get("feedError"):
            self.feed_lbl.configure(text=f"{feed_url} · {server.get('feedError')}", fg=AMBER)
        else:
            self.feed_lbl.configure(text=f"{feed_url} · 未启动", fg=SOFT_LABEL)


# =========================================================================== 接收设置面板
class ReceiverPanel(tk.Frame):
    def __init__(self, master: tk.Misc, app: "PulseCastApp"):
        super().__init__(master, bg=CARD)
        self.app = app
        self._mac_var = tk.StringVar(master=self, value="")
        self.port_var = tk.StringVar(master=self, value="3030")
        self.feed_port_var = tk.StringVar(master=self, value="2548")
        self._stale_value = 15
        self._dev_sig: Any = None
        self._last_running: bool | None = None
        self._last_state: str | None = None
        self._manual_cache = ""

        self.scroll = W.ScrollFrame(self, bg=CARD)
        self.scroll.pack(fill="both", expand=True)
        body = self.scroll.inner

        content = tk.Frame(body, bg=CARD)
        content.pack(fill="x", padx=sc(20), pady=(sc(15), sc(18)))

        title_row = tk.Frame(content, bg=CARD)
        title_row.pack(fill="x")
        tk.Label(title_row, text="接收设置", font=W.ui_font(13, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        tk.Label(title_row, text="配置目标手环、信号判定与网络广播端口", font=W.ui_font(8), fg=MUTED, bg=CARD).pack(side="left", padx=(sc(10), 0), pady=(sc(4), 0))

        # ---------------------------------------------------------- 目标设备
        dev_box, dev = self._section(content, "目标设备", "仅接收匹配的手环广播")
        mode_row = tk.Frame(dev, bg=CARD_SUB)
        mode_row.pack(fill="x")
        m_txt = tk.Frame(mode_row, bg=CARD_SUB)
        m_txt.pack(side="left", fill="x", expand=True)
        tk.Label(m_txt, text="指定 MAC 地址", font=W.ui_font(10, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(anchor="w")
        self.mode_desc = tk.Label(m_txt, text="关闭时自动识别：旧款读厂商广播，新款连接标准心率服务", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB, anchor="w")
        self.mode_desc.pack(anchor="w", pady=(sc(1), 0))
        self.sw_manual = W.ToggleSwitch(mode_row, value=False, command=self._on_manual_toggle, bg=CARD_SUB)
        self.sw_manual.pack(side="right", padx=(sc(12), sc(2)))

        mac_row = tk.Frame(dev, bg=CARD_SUB)
        mac_row.pack(fill="x", pady=(sc(9), 0))
        tk.Label(mac_row, text="手环 MAC", font=W.ui_font(9), fg=MUTED, bg=CARD_SUB, width=8, anchor="w").pack(side="left")
        self.mac_entry = tk.Entry(
            mac_row, textvariable=self._mac_var, width=18, font=W.mono_font(11, "bold"),
            bg=FIELD_BG, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
            highlightthickness=1, highlightbackground=BORDER_LIGHT, highlightcolor=RED,
            disabledbackground=INPUT_DISABLED_BG, disabledforeground=DIM, justify="center",
        )
        self.mac_entry.pack(side="left", ipady=sc(5), padx=(0, sc(8)))
        self.mac_placeholder = tk.Label(self.mac_entry, text="自动识别（无需填写）", font=W.ui_font(9), fg=DIM, bg=INPUT_DISABLED_BG)
        self.mac_hint = tk.Label(dev, text="", font=W.ui_font(8), fg=DIM, bg=CARD_SUB, anchor="w")
        self.mac_hint.pack(fill="x", padx=(sc(62), 0), pady=(sc(3), 0))

        list_head = tk.Frame(dev, bg=CARD_SUB)
        list_head.pack(fill="x", pady=(sc(11), 0))
        tk.Label(list_head, text="附近设备", font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        self.dev_count = tk.Label(list_head, text="扫描中…", font=W.ui_font(8), fg=BLUE, bg=CARD_SUB)
        self.dev_count.pack(side="right")

        tree_wrap = tk.Frame(dev, bg=CARD_SUB)
        tree_wrap.pack(fill="x", pady=(sc(5), 0))
        self.tree = ttk.Treeview(
            tree_wrap, columns=("name", "addr", "rssi", "tag"), show="headings",
            height=3, style="Pulse.Treeview", selectmode="browse",
        )
        for col, text, width, anchor, stretch in (
            ("name", "设备名称", 150, "w", True),
            ("addr", "MAC 地址", 134, "w", False),
            ("rssi", "信号", 56, "center", False),
            ("tag", "类型", 78, "center", False),
        ):
            self.tree.heading(col, text=text, anchor=anchor)
            self.tree.column(col, width=sc(width), minwidth=sc(40), anchor=anchor, stretch=stretch)
        self.tree.tag_configure("placeholder", foreground=DIM)
        self.tree.pack(fill="x")
        self.tree.bind("<Double-1>", lambda e: self._use_selected())
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        dev_btns = tk.Frame(dev, bg=CARD_SUB)
        dev_btns.pack(fill="x", pady=(sc(8), 0))
        self.btn_use = W.RoundedButton(dev_btns, "使用选中设备", self._use_selected, kind="soft", height=30, font=W.ui_font(8, "bold"), padx=12, radius=9)
        self.btn_use.pack(side="left")
        self.btn_clear_dev = W.RoundedButton(dev_btns, "清空列表", self._clear_devices, kind="ghost", height=30, font=W.ui_font(8, "bold"), padx=10, radius=9)
        self.btn_clear_dev.pack(side="left", padx=(sc(6), 0))
        tk.Label(dev_btns, text="双击设备可快速填入 MAC", font=W.ui_font(8), fg=DIM, bg=CARD_SUB).pack(side="right")

        # ---------------------------------------------------------- 高级选项
        adv_box, adv = self._section(content, "接收选项", "演示模式便于预览页面与调试 OBS")
        demo_row = tk.Frame(adv, bg=CARD_SUB)
        demo_row.pack(fill="x")
        d_txt = tk.Frame(demo_row, bg=CARD_SUB)
        d_txt.pack(side="left", fill="x", expand=True)
        tk.Label(d_txt, text="演示模式", font=W.ui_font(10, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(anchor="w")
        tk.Label(d_txt, text="生成平滑的模拟心率，不读取真实蓝牙广播", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB, anchor="w").pack(anchor="w", pady=(sc(1), 0))
        self.sw_demo = W.ToggleSwitch(demo_row, value=False, bg=CARD_SUB, on_color=AMBER)
        self.sw_demo.pack(side="right", padx=(sc(12), sc(2)))

        stale_row = tk.Frame(adv, bg=CARD_SUB)
        stale_row.pack(fill="x", pady=(sc(12), 0))
        s_head = tk.Frame(stale_row, bg=CARD_SUB)
        s_head.pack(fill="x")
        tk.Label(s_head, text="信号超时判定", font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        self._stale_value = 30
        self.stale_val_lbl = tk.Label(s_head, text="30 秒", font=W.num_font(11, "bold"), fg=ACCENT_TEXT, bg=CARD_SUB)
        self.stale_val_lbl.pack(side="right")
        self.slider_stale = W.RoundSlider(stale_row, value=30, from_=5, to=60, command=self._on_stale_slide, width=260, height=26, bg=CARD_SUB)
        self.slider_stale.pack(fill="x", pady=(sc(2), 0))
        tk.Label(stale_row, text="超过该时间未收到新的心率数据，界面与页面将标记为“信号中断”。", font=W.ui_font(8), fg=DIM, bg=CARD_SUB, anchor="w").pack(fill="x")

        # ---------------------------------------------------------- 网络广播
        net_box, net = self._section(content, "网络广播", "仅监听本机 127.0.0.1")
        port_row = tk.Frame(net, bg=CARD_SUB)
        port_row.pack(fill="x")
        tk.Label(port_row, text="页面端口", font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        self.port_entry = self._port_entry(port_row, self.port_var)
        self.port_entry.pack(side="left", padx=(sc(8), sc(16)))
        tk.Label(port_row, text="OBS 地址：http://127.0.0.1:端口/", font=W.ui_font(8), fg=DIM, bg=CARD_SUB).pack(side="left")

        feed_row = tk.Frame(net, bg=CARD_SUB)
        feed_row.pack(fill="x", pady=(sc(9), 0))
        tk.Label(feed_row, text="HRCounter 兼容源", font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        self.sw_feed = W.ToggleSwitch(feed_row, value=True, command=self._on_feed_toggle, bg=CARD_SUB)
        self.sw_feed.pack(side="left", padx=(sc(10), sc(14)))
        tk.Label(feed_row, text="端口", font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        self.feed_entry = self._port_entry(feed_row, self.feed_port_var)
        self.feed_entry.pack(side="left", padx=(sc(8), sc(12)))
        tk.Label(feed_row, text="返回 JSON：{ \"bpm\": 心率 }", font=W.ui_font(8), fg=DIM, bg=CARD_SUB).pack(side="left")

        # ---------------------------------------------------------- 保存（固定底栏，不随内容滚动）
        action_wrap = tk.Frame(self, bg=CARD)
        action_wrap.pack(side="bottom", fill="x")
        tk.Frame(action_wrap, bg=DIVIDER, height=sc(1)).pack(fill="x")
        action = tk.Frame(action_wrap, bg=CARD)
        action.pack(fill="x", padx=sc(16), pady=(sc(11), sc(12)))
        self.btn_save = W.RoundedButton(action, "保存并应用", self.apply, kind="primary", height=36, font=W.ui_font(10, "bold"), padx=20)
        self.btn_save.pack(side="left")
        self.hint_lbl = tk.Label(action, text="修改后请点击保存并应用", font=W.ui_font(8), fg=MUTED, bg=CARD, anchor="w")
        self.hint_lbl.pack(side="left", padx=(sc(12), 0))

        self.load_config(self.app.controller.config())

    # ------------------------------------------------------------------ 构建辅助
    def _section(self, parent: tk.Misc, title: str, hint: str = "") -> tuple[tk.Frame, tk.Frame]:
        box = tk.Frame(parent, bg=CARD_SUB, highlightbackground=CARD_BORDER, highlightthickness=1)
        box.pack(fill="x", pady=(sc(12), 0))
        head = tk.Frame(box, bg=CARD_SUB)
        head.pack(fill="x", padx=sc(13), pady=(sc(10), 0))
        tk.Label(head, text=title, font=W.ui_font(10, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        if hint:
            tk.Label(head, text=hint, font=W.ui_font(8), fg=DIM, bg=CARD_SUB).pack(side="right")
        body = tk.Frame(box, bg=CARD_SUB)
        body.pack(fill="x", padx=sc(13), pady=(sc(8), sc(12)))
        return box, body

    def _port_entry(self, parent: tk.Misc, var: tk.StringVar) -> tk.Entry:
        e = tk.Entry(
            parent, textvariable=var, width=6, font=W.mono_font(10, "bold"), justify="center",
            bg=FIELD_BG, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
            highlightthickness=1, highlightbackground=BORDER_LIGHT, highlightcolor=RED,
        )
        return e

    # ------------------------------------------------------------------ 配置载入与交互
    def load_config(self, cfg: dict[str, Any]) -> None:
        r = cfg["receiver"]
        s = cfg["server"]
        mac = r.get("mac") or ""
        self.sw_manual.set(bool(mac))
        self._mac_var.set(mac)
        self._manual_cache = mac
        self.sw_demo.set(bool(r.get("demo_mode")))
        self._stale_value = int(r.get("stale_seconds", 30))
        self.slider_stale.set(self._stale_value)
        self.stale_val_lbl.configure(text=f"{self._stale_value} 秒")
        self.port_var.set(str(s.get("port", 3030)))
        self.feed_port_var.set(str(s.get("feed_port", 2548)))
        self.sw_feed.set(bool(s.get("feed_enabled", True)))
        self._sync_mac_mode(initial=True)
        self._sync_feed_entry()
        self._set_hint("", "")

    def _set_hint(self, text: str, level: str = "info") -> None:
        colors = {"info": MUTED, "ok": GREEN, "warn": AMBER, "error": ERROR_TEXT}
        self.hint_lbl.configure(text=text, fg=colors.get(level, MUTED))

    def _sync_mac_mode(self, initial: bool = False) -> None:
        manual = self.sw_manual.get()
        if manual:
            self.mac_entry.configure(state="normal", bg=FIELD_BG, fg=TEXT)
            self.mac_placeholder.place_forget()
            self.mode_desc.configure(text="仅接收该 MAC 的心率数据；可从下方附近设备中选择")
            if not initial and not self._mac_var.get().strip() and self._manual_cache:
                self._mac_var.set(self._manual_cache)
            self.mac_hint.configure(text="格式 AA:BB:CC:DD:EE:FF，可从下方附近设备中点选", fg=DIM)
        else:
            if not initial:
                text = self._mac_var.get().strip()
                if text:
                    self._manual_cache = text
            self._mac_var.set("")
            self.mac_entry.configure(state="disabled", bg=INPUT_DISABLED_BG, fg=DIM)
            self.mac_placeholder.place(x=sc(10), rely=0.5, anchor="w")
            self.mode_desc.configure(text="关闭时自动识别：旧款读厂商广播，新款连接标准心率服务")
            self.mac_hint.configure(text="", fg=DIM)

    def _on_manual_toggle(self, value: bool) -> None:
        self._sync_mac_mode()

    def _on_stale_slide(self, value: int) -> None:
        self._stale_value = int(value)
        self.stale_val_lbl.configure(text=f"{self._stale_value} 秒")

    def _on_feed_toggle(self, value: bool) -> None:
        self._sync_feed_entry()

    def _sync_feed_entry(self) -> None:
        enabled = self.sw_feed.get()
        self.feed_entry.configure(state="normal" if enabled else "disabled", bg=FIELD_BG if enabled else INPUT_DISABLED_BG, fg=TEXT if enabled else DIM)

    def _on_tree_select(self, _e: Any = None) -> None:
        sel = self.tree.selection()
        if sel and sel[0] != "__empty__":
            # 单击选中后允许通过“使用选中设备”按钮填入
            pass

    def _use_selected(self) -> None:
        sel = self.tree.selection()
        if not sel or sel[0] in ("", "__empty__"):
            self._set_hint("请先在列表中单击选中一个设备（或双击设备行）", "warn")
            return
        values = self.tree.item(sel[0], "values")
        if len(values) < 2:
            return
        addr = str(values[1]).strip().upper()
        if not normalize_mac(addr):
            self._set_hint("所选设备没有可用的 MAC 地址", "warn")
            return
        self._mac_var.set(addr)
        self._manual_cache = addr
        self.sw_manual.set(True)
        self._sync_mac_mode()
        self._set_hint(f"已填入 {addr}，点击“保存并应用”后生效", "warn")

    def _clear_devices(self) -> None:
        self.app.controller.state.clear_devices()
        self._dev_sig = None
        self.app.refresh_now()

    def update_devices(self, devices: list[dict[str, Any]], running: bool, recv_state: str) -> None:
        sig = (running, recv_state, tuple((d["address"], d["name"], d["rssi"], d["xiaomi"], d["hr"]) for d in devices))
        if sig == self._dev_sig:
            return
        self._dev_sig = sig
        selected_addr = ""
        sel = self.tree.selection()
        if sel and sel[0] != "__empty__":
            vals = self.tree.item(sel[0], "values")
            if len(vals) >= 2:
                selected_addr = str(vals[1])
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        if not devices:
            if not running:
                msg = "服务未启动，启动后将自动扫描附近的小米手环"
                self.dev_count.configure(text="未扫描", fg=DIM)
            elif recv_state == "error":
                msg = "蓝牙不可用，请检查系统蓝牙后重新启动服务"
                self.dev_count.configure(text="扫描异常", fg=RED)
            else:
                msg = "正在扫描附近的小米手环…（请确保已开启心率广播）"
                self.dev_count.configure(text="扫描中…", fg=BLUE)
            self.tree.insert("", "end", iid="__empty__", values=(msg, "—", "—", "—"), tags=("placeholder",))
            return
        hr_count = sum(1 for d in devices if d.get("hr"))
        self.dev_count.configure(text=f"发现 {len(devices)} 台 · 心率广播 {hr_count} 台", fg=GREEN if hr_count else BLUE)
        reselect = None
        for idx, d in enumerate(devices):
            iid = f"dev_{idx}"
            rssi = "—" if d.get("rssi") is None else f"{d['rssi']} dBm"
            tag = "心率广播" if d.get("hr") else ("小米手环" if d.get("xiaomi") else "心率设备")
            self.tree.insert("", "end", iid=iid, values=(W.truncate(d["name"], 20), d["address"], rssi, tag))
            if d["address"] == selected_addr:
                reselect = iid
        if reselect:
            self.tree.selection_set(reselect)

    def apply(self) -> None:
        manual = self.sw_manual.get()
        mac_text = self._mac_var.get().strip()
        if manual:
            if not mac_text:
                self._set_hint("请输入手环 MAC 地址，或关闭“指定 MAC 地址”使用自动识别", "error")
                self.mac_entry.focus_set()
                return
            mac = normalize_mac(mac_text)
            if mac is None:
                self._set_hint("MAC 地址格式不正确，应为 AA:BB:CC:DD:EE:FF", "error")
                self.mac_entry.focus_set()
                return
        else:
            mac = ""
        try:
            port = int(self.port_var.get().strip())
        except ValueError:
            self._set_hint("页面端口必须是 1024–65535 之间的整数", "error")
            self.port_entry.focus_set()
            return
        try:
            feed_port = int(self.feed_port_var.get().strip())
        except ValueError:
            self._set_hint("兼容源端口必须是 1024–65535 之间的整数", "error")
            self.feed_entry.focus_set()
            return
        receiver_raw = {"mac": mac, "demo_mode": self.sw_demo.get(), "stale_seconds": self.slider_stale.get()}
        server_raw = {"port": port, "feed_enabled": self.sw_feed.get(), "feed_port": feed_port}
        running_before = self.app.controller.running
        try:
            self.app.controller.apply_settings(receiver_raw, server_raw)
        except ValueError as exc:
            self._set_hint(str(exc), "error")
            self.app.controller.state.log("warn", f"接收设置未应用：{exc}")
            return
        cfg = self.app.controller.config()
        self.load_config(cfg)
        if running_before:
            self._set_hint("已保存并应用 ✓", "ok")
        else:
            self._set_hint("已保存（服务未启动，启动后生效）", "info")
        self.app.refresh_now()


# =========================================================================== 颜色小色块
class ColorSwatch(tk.Canvas):
    def __init__(self, master: tk.Misc, color: str, command: Callable[[], None], bg: str | None = None, width: int = 30, height: int = 26):
        bg = bg or CARD_SUB
        width, height = sc(width), sc(height)
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._command = command
        self._cw, self._ch = width, height
        self._color = normalize_hex(color, "#FFFFFF")
        self._hover = False
        self.bind("<Button-1>", lambda e: self._command())
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self._draw()

    def _set_hover(self, v: bool) -> None:
        self._hover = v
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        outline = SWATCH_OUTLINE_HOVER if self._hover else SWATCH_OUTLINE
        W.round_rect(self, 1, 1, self._cw - 1, self._ch - 1, sc(8), fill=self._color, outline=outline, width=1.2)
        # 底部轻微高光，让浅色/深色都更有质感
        W.round_rect(self, sc(5), sc(4), self._cw - sc(5), sc(9), sc(3), fill=W.lighten(self._color, 0.22), outline="")

    def set_color(self, color: str) -> None:
        self._color = normalize_hex(color, self._color)
        self._draw()


# =========================================================================== 显示设置面板
class DisplayPanel(tk.Frame):
    COLOR_ROWS = (
        ("primary", "主色"),
        ("secondary", "辅色"),
        ("accent", "强调色"),
        ("textColor", "文字颜色"),
        ("cardColor", "卡片底色"),
    )

    def __init__(self, master: tk.Misc, app: "PulseCastApp"):
        super().__init__(master, bg=CARD)
        self.app = app
        self._syncing = False
        self.display: dict[str, Any] = normalize_display(None)
        self.preset_cards: dict[str, W.PresetCard] = {}
        self.layout_tiles: dict[str, W.ChoiceTile] = {}
        self.color_vars: dict[str, tk.StringVar] = {}
        self.swatches: dict[str, ColorSwatch] = {}
        self.hex_entries: dict[str, tk.Entry] = {}
        self.color_row_widgets: dict[str, tk.Frame] = {}
        self.sliders: dict[str, W.RoundSlider] = {}
        self.slider_value_labels: dict[str, tk.Label] = {}
        self.slider_fmts: dict[str, Callable[[int], str]] = {}
        self.toggles: dict[str, W.ToggleSwitch] = {}
        self.bg_rows: dict[str, tk.Frame] = {}

        self.scroll = W.ScrollFrame(self, bg=CARD)
        self.scroll.pack(fill="both", expand=True)
        body = self.scroll.inner

        wrap = tk.Frame(body, bg=CARD)
        wrap.pack(fill="x", padx=sc(18), pady=(sc(14), sc(16)))

        head = tk.Frame(wrap, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="显示设置", font=W.ui_font(13, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        tk.Label(head, text="自定义配色、版式、字号与背景，改动实时保存并同步到直播页面", font=W.ui_font(8), fg=MUTED, bg=CARD).pack(side="left", padx=(sc(10), 0), pady=(sc(4), 0))
        tk.Label(head, text="● 自动保存", font=W.ui_font(8, "bold"), fg=GREEN, bg=CARD).pack(side="right", pady=(sc(4), 0))

        cols = tk.Frame(wrap, bg=CARD)
        cols.pack(fill="x", pady=(sc(12), 0))
        cols.grid_columnconfigure(0, weight=1, uniform="dcol")
        cols.grid_columnconfigure(1, weight=1, uniform="dcol")
        left = tk.Frame(cols, bg=CARD)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, sc(7)))
        right = tk.Frame(cols, bg=CARD)
        right.grid(row=0, column=1, sticky="nsew", padx=(sc(7), 0))

        # ---------------- 左列：主题预设 / 自定义配色 / 渐变与强调
        _, presets_body = self._subcard(left, "主题预设", "8 套多色调配色")
        grid = tk.Frame(presets_body, bg=CARD_SUB)
        grid.pack(fill="x")
        for idx, pid in enumerate(PRESETS.keys()):
            colors = PRESET_COLORS.get(pid) or (PRESETS[pid]["primary"], PRESETS[pid]["secondary"], PRESETS[pid]["accent"])
            card = W.PresetCard(
                grid, pid, PRESETS[pid]["label"], colors,
                command=lambda p=pid: self.app.apply_preset(p),
                width=64, height=60, bg=CARD_SUB,
            )
            card.grid(row=idx // 4, column=idx % 4, padx=(0, sc(5)), pady=(0, sc(5)), sticky="w")
            self.preset_cards[pid] = card

        _, colors_body = self._subcard(left, "自定义配色", "点色块或输入色值")
        for key, label in self.COLOR_ROWS:
            self._build_color_row(colors_body, key, label)

        _, grad_body = self._subcard(left, "渐变与强调", "强调色影响心形 / 光晕 / 光环")
        grad_toggle_row = tk.Frame(grad_body, bg=CARD_SUB)
        grad_toggle_row.pack(fill="x")
        g_txt = tk.Frame(grad_toggle_row, bg=CARD_SUB)
        g_txt.pack(side="left", fill="x", expand=True)
        tk.Label(g_txt, text="渐变数字", font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(anchor="w")
        tk.Label(g_txt, text="心率数字由主色平滑过渡到辅色", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB).pack(anchor="w", pady=(sc(1), 0))
        self.toggles["gradient"] = W.ToggleSwitch(grad_toggle_row, value=True, command=lambda v: self._on_toggle("gradient", v), bg=CARD_SUB)
        self.toggles["gradient"].pack(side="right", padx=(sc(12), sc(2)))
        self._build_slider(grad_body, "gradientAngle", "渐变角度", 0, 180, lambda v: f"{v}°")

        # ---------------- 右列：展示版式 / 字体与字号 / 背景与光效
        _, layout_body = self._subcard(right, "展示版式", "6 种直播叠加样式")
        lg = tk.Frame(layout_body, bg=CARD_SUB)
        lg.pack(fill="x")
        layout_meta = (
            ("glass", "玻璃卡片", "磨砂质感"),
            ("overlay", "纯净叠加", "无底板"),
            ("minimal", "极简数字", "数字+单位"),
            ("solo", "纯数字", "只剩数字"),
            ("ring", "能量光环", "环形进度"),
            ("ecg", "心电监护", "心率曲线"),
        )
        for idx, (lid, title, sub) in enumerate(layout_meta):
            tile = W.ChoiceTile(lg, title, sub, lid, command=self._on_layout_click, width=92, height=54, bg=CARD_SUB)
            tile.grid(row=idx // 3, column=idx % 3, padx=(0, sc(5)), pady=(0, sc(5)), sticky="w")
            self.layout_tiles[lid] = tile

        _, typo_body = self._subcard(right, "字体与字号", "适配不同画幅与叠加尺寸")
        self._build_slider(typo_body, "fontScale", "字号缩放", 70, 150, lambda v: f"{v}%")
        tk.Label(typo_body, text="数字字体", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB, anchor="w").pack(fill="x", pady=(sc(8), sc(4)))
        self.font_seg = W.SegmentedControl(
            typo_body,
            [("modern", "现代无衬线"), ("serif", "优雅衬线"), ("mono", "等宽数字"), ("rounded", "圆润亲和")],
            "modern", command=self._on_font_change, height=34, bg=CARD_SUB, width=270, font=W.ui_font(8, "bold"),
        )
        self.font_seg.pack(fill="x")
        tk.Label(typo_body, text="心形、实时心率曲线、标签等元素可在下方“显示元素”中开关；尺寸会自动适配当前画幅。", font=W.ui_font(8), fg=DIM, bg=CARD_SUB, anchor="w", justify="left", wraplength=sc(278)).pack(fill="x", pady=(sc(8), 0))

        _, bg_body = self._subcard(right, "背景与光效", "OBS 叠加建议透明背景")
        self.bg_seg = W.SegmentedControl(
            bg_body,
            [("transparent", "透明"), ("solid", "纯色"), ("gradient", "渐变")],
            "transparent", command=self._on_bgmode_change, height=34, bg=CARD_SUB, width=270, font=W.ui_font(9, "bold"),
        )
        self.bg_seg.pack(fill="x")
        self.bg_area = tk.Frame(bg_body, bg=CARD_SUB)
        self.bg_area.pack(fill="x", pady=(sc(7), 0))
        self.bg_hint = tk.Label(self.bg_area, text="透明背景不会遮挡直播画面，推荐用于 OBS 浏览器源叠加。", font=W.ui_font(8), fg=DIM, bg=CARD_SUB, anchor="w", justify="left", wraplength=sc(278))
        for key, label in (("backgroundColor", "背景纯色"), ("bgGradientA", "渐变起点"), ("bgGradientB", "渐变终点")):
            self.bg_rows[key] = self._build_color_row(self.bg_area, key, label)
        self._build_slider(bg_body, "backgroundOpacity", "背景不透明度", 0, 100, lambda v: f"{v}%")
        self._build_slider(bg_body, "cardOpacity", "卡片不透明度", 0, 100, lambda v: f"{v}%")
        self._build_slider(bg_body, "glow", "光效强度", 0, 100, lambda v: f"{v}%")
        border_row = tk.Frame(bg_body, bg=CARD_SUB)
        border_row.pack(fill="x", pady=(sc(6), 0))
        b_txt = tk.Frame(border_row, bg=CARD_SUB)
        b_txt.pack(side="left", fill="x", expand=True)
        tk.Label(b_txt, text="渐变描边光效", font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(anchor="w")
        tk.Label(b_txt, text="为玻璃卡片边缘添加主题色高光", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB).pack(anchor="w", pady=(sc(1), 0))
        self.toggles["borderGlow"] = W.ToggleSwitch(border_row, value=True, command=lambda v: self._on_toggle("borderGlow", v), bg=CARD_SUB)
        self.toggles["borderGlow"].pack(side="right", padx=(sc(12), sc(2)))

        # ---------------- 左列追加：显示元素
        _, elem_body = self._subcard(left, "显示元素", "按需增减叠加内容")
        eg = tk.Frame(elem_body, bg=CARD_SUB)
        eg.pack(fill="x")
        eg.grid_columnconfigure(0, weight=1, uniform="ecol")
        eg.grid_columnconfigure(1, weight=1, uniform="ecol")
        elements = (
            ("showData", "实时心率数据"),
            ("showHeart", "心形图标"),
            ("showWave", "实时心率曲线"),
            ("showUnit", "BPM 单位"),
            ("showLabel", "心率标签"),
            ("showStatus", "同步状态"),
            ("showZone", "心率区间"),
            ("animate", "心跳动效"),
        )
        for idx, (key, label) in enumerate(elements):
            cell = tk.Frame(eg, bg=CARD_SUB)
            cell.grid(row=idx // 2, column=idx % 2, sticky="ew", padx=(0, sc(8)), pady=sc(4))
            tk.Label(cell, text=label, font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD_SUB, anchor="w").pack(side="left")
            sw = W.ToggleSwitch(cell, value=True, command=lambda v, k=key: self._on_toggle(k, v), bg=CARD_SUB)
            sw.pack(side="right")
            self.toggles[key] = sw

        # ---------------- 底部操作行
        foot = tk.Frame(wrap, bg=CARD)
        foot.pack(fill="x", pady=(sc(14), 0))
        W.RoundedButton(foot, "打开页面编辑器", self.app.open_editor, kind="primary", height=34, font=W.ui_font(9, "bold"), padx=16).pack(side="left")
        W.RoundedButton(foot, "恢复默认样式", self.app.reset_display, kind="secondary", height=34, font=W.ui_font(9, "bold"), padx=16).pack(side="left", padx=(sc(8), 0))
        tk.Label(foot, text="更改自动写入 pulsecast_config.json", font=W.ui_font(8), fg=DIM, bg=CARD).pack(side="right", pady=(sc(6), 0))

        self.load_display(self.display)

    # ------------------------------------------------------------------ 构建辅助
    def _subcard(self, parent: tk.Misc, title: str, hint: str = "") -> tuple[tk.Frame, tk.Frame]:
        box = tk.Frame(parent, bg=CARD_SUB, highlightbackground=CARD_BORDER, highlightthickness=1)
        box.pack(fill="x", pady=(0, sc(11)))
        head = tk.Frame(box, bg=CARD_SUB)
        head.pack(fill="x", padx=sc(12), pady=(sc(9), 0))
        tk.Label(head, text=title, font=W.ui_font(10, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        if hint:
            tk.Label(head, text=hint, font=W.ui_font(8), fg=DIM, bg=CARD_SUB).pack(side="right")
        body = tk.Frame(box, bg=CARD_SUB)
        body.pack(fill="x", padx=sc(12), pady=(sc(8), sc(11)))
        return box, body

    def _build_color_row(self, parent: tk.Misc, key: str, label: str) -> tk.Frame:
        row = tk.Frame(parent, bg=CARD_SUB)
        self.color_row_widgets[key] = row
        tk.Label(row, text=label, font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD_SUB, anchor="w").pack(side="left")
        var = tk.StringVar(master=self, value="#FFFFFF")
        self.color_vars[key] = var
        entry = tk.Entry(
            row, textvariable=var, width=8, font=W.mono_font(9, "bold"), justify="center",
            bg=FIELD_BG, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
            highlightthickness=1, highlightbackground=BORDER_LIGHT, highlightcolor=RED,
        )
        entry.pack(side="right", ipady=sc(4))
        self.hex_entries[key] = entry
        swatch = ColorSwatch(row, "#FFFFFF", lambda k=key: self._choose_color(k), bg=CARD_SUB)
        swatch.pack(side="right", padx=(0, sc(6)))
        self.swatches[key] = swatch
        entry.bind("<Return>", lambda e, k=key: self._commit_hex(k))
        entry.bind("<FocusOut>", lambda e, k=key: self._commit_hex(k))
        entry.bind("<KeyRelease>", lambda e, k=key: self._on_hex_key(k))
        row.pack(fill="x", pady=sc(2))
        return row

    def _build_slider(self, parent: tk.Misc, key: str, label: str, from_: int, to: int, fmt: Callable[[int], str]) -> None:
        box = tk.Frame(parent, bg=CARD_SUB)
        box.pack(fill="x", pady=(sc(7), 0))
        head = tk.Frame(box, bg=CARD_SUB)
        head.pack(fill="x")
        tk.Label(head, text=label, font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        val_lbl = tk.Label(head, text=fmt(from_), font=W.num_font(10, "bold"), fg=ACCENT_TEXT, bg=CARD_SUB)
        val_lbl.pack(side="right")
        self.slider_value_labels[key] = val_lbl
        self.slider_fmts[key] = fmt
        slider = W.RoundSlider(
            box, value=from_, from_=from_, to=to, width=260, height=26, bg=CARD_SUB,
            command=lambda v, k=key: self._on_slider(k, v),
        )
        slider.pack(fill="x", pady=(sc(1), 0))
        self.sliders[key] = slider

    # ------------------------------------------------------------------ 颜色与配置交互
    def _detect_preset(self) -> str:
        d = self.display
        for pid, p in PRESETS.items():
            if all(d.get(k) == p[k] for k in ("primary", "secondary", "accent", "textColor", "cardColor", "backgroundColor", "bgGradientA", "bgGradientB")):
                if bool(d.get("gradient")) == bool(p["gradient"]):
                    return pid
        return "custom"

    def _select_preset_card(self, pid: str) -> None:
        for key, card in self.preset_cards.items():
            card.set_selected(key == pid)

    def _choose_color(self, key: str) -> None:
        if self._syncing:
            return
        title = dict(self.COLOR_ROWS).get(key, key)
        extra = {"backgroundColor": "背景纯色", "bgGradientA": "背景渐变起点", "bgGradientB": "背景渐变终点"}
        title = extra.get(key, title)
        _rgb, hex_color = colorchooser.askcolor(color=self.display.get(key, "#FFFFFF"), parent=self.winfo_toplevel(), title=f"选择{title}")
        if hex_color:
            hex_color = normalize_hex(hex_color, self.display[key])
            self._apply_color(key, hex_color)

    def _on_hex_key(self, key: str) -> None:
        if self._syncing:
            return
        raw = self.color_vars[key].get().strip()
        if len(raw) in (6, 7) and normalize_hex(raw, None):
            hexv = normalize_hex(raw, None)
            if hexv and hexv != self.display.get(key):
                self._apply_color(key, hexv, keep_hex_text=True)
                self._mark_entry(key, True)

    def _commit_hex(self, key: str) -> None:
        if self._syncing:
            return
        raw = self.color_vars[key].get().strip()
        hexv = normalize_hex(raw, None)
        if hexv:
            if hexv != self.display.get(key):
                self._apply_color(key, hexv)
            self.color_vars[key].set(hexv)
            self._mark_entry(key, True)
        else:
            self.color_vars[key].set(self.display[key])
            self.swatches[key].set_color(self.display[key])
            self._mark_entry(key, True)

    def _mark_entry(self, key: str, ok: bool) -> None:
        try:
            self.hex_entries[key].configure(highlightbackground=BORDER_LIGHT if ok else INPUT_ERROR_BORDER)
        except tk.TclError:
            pass

    def _apply_color(self, key: str, hexv: str, keep_hex_text: bool = False) -> None:
        self.display[key] = hexv
        self.swatches[key].set_color(hexv)
        if not keep_hex_text:
            self.color_vars[key].set(hexv)
        pid = self._detect_preset()
        self.display["preset"] = pid
        self._select_preset_card(pid)
        self.app.queue_display_change({key: hexv, "preset": pid}, delay=120)

    def _on_slider(self, key: str, value: int) -> None:
        if self._syncing:
            return
        self.display[key] = int(value)
        self.slider_value_labels[key].configure(text=self.slider_fmts[key](int(value)))
        self.app.queue_display_change({key: int(value)}, delay=90)

    def _on_toggle(self, key: str, value: bool) -> None:
        if self._syncing:
            return
        self.display[key] = bool(value)
        if key == "gradient":
            self._sync_gradient_controls()
        self.app.queue_display_change({key: bool(value)}, delay=60)

    def _on_layout_click(self, layout_id: str) -> None:
        if self._syncing:
            return
        self.display["layout"] = layout_id
        for key, tile in self.layout_tiles.items():
            tile.set_selected(key == layout_id)
        self.app.queue_display_change({"layout": layout_id}, delay=80)

    def _on_font_change(self, font_id: str) -> None:
        if self._syncing:
            return
        self.display["fontFamily"] = font_id
        self.app.queue_display_change({"fontFamily": font_id}, delay=80)

    def _on_bgmode_change(self, mode: str) -> None:
        if self._syncing:
            return
        self.display["backgroundMode"] = mode
        self._sync_bg_controls()
        self.app.queue_display_change({"backgroundMode": mode}, delay=80)

    # ------------------------------------------------------------------ 联动显示状态
    def _sync_gradient_controls(self) -> None:
        enabled = bool(self.display.get("gradient"))
        self.sliders["gradientAngle"].set_enabled(enabled)
        self.slider_value_labels["gradientAngle"].configure(fg=ACCENT_TEXT if enabled else DIM)

    def _sync_bg_controls(self) -> None:
        mode = self.display.get("backgroundMode", "transparent")
        for key in ("backgroundColor", "bgGradientA", "bgGradientB"):
            row = self.bg_rows[key]
            show = (key == "backgroundColor" and mode == "solid") or (key in ("bgGradientA", "bgGradientB") and mode == "gradient")
            if show:
                row.pack(fill="x", pady=sc(2))
            else:
                row.pack_forget()
        if mode == "transparent":
            self.bg_hint.configure(text="透明背景不会遮挡直播画面，推荐用于 OBS 浏览器源叠加。")
            self.bg_hint.pack(fill="x", pady=(sc(2), 0))
        else:
            self.bg_hint.pack_forget()
        bg_enabled = mode != "transparent"
        self.sliders["backgroundOpacity"].set_enabled(bg_enabled)
        self.slider_value_labels["backgroundOpacity"].configure(fg=ACCENT_TEXT if bg_enabled else DIM)

    def load_display(self, display: dict[str, Any]) -> None:
        d = normalize_display(display)
        self._syncing = True
        try:
            self.display = d
            focus = self.focus_get()
            for key, var in self.color_vars.items():
                entry = self.hex_entries.get(key)
                if focus is not entry:
                    var.set(d[key])
                    if entry is not None:
                        entry.configure(highlightbackground=BORDER_LIGHT)
                self.swatches[key].set_color(d[key])
            self._select_preset_card(d.get("preset", "custom"))
            for key, tile in self.layout_tiles.items():
                tile.set_selected(key == d.get("layout"))
            for key, slider in self.sliders.items():
                slider.set(int(d[key]))
                self.slider_value_labels[key].configure(text=self.slider_fmts[key](int(d[key])))
            for key, sw in self.toggles.items():
                sw.set(bool(d.get(key)))
            self.font_seg.set(d.get("fontFamily", "modern"))
            self.bg_seg.set(d.get("backgroundMode", "transparent"))
            self._sync_gradient_controls()
            self._sync_bg_controls()
        finally:
            self._syncing = False


# =========================================================================== 日志面板
class LogPanel(tk.Frame):
    def __init__(self, master: tk.Misc, app: "PulseCastApp"):
        super().__init__(master, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        self.app = app
        self.LEVEL_COLORS = {
            "time": LOG_TIME,
            "info": LOG_INFO,
            "success": SUCCESS_TEXT,
            "warn": WARN_TEXT,
            "error": ERROR_TEXT,
        }
        head = tk.Frame(self, bg=CARD)
        head.pack(fill="x", padx=sc(14), pady=(sc(9), sc(4)))
        tk.Label(head, text="运行日志", font=W.ui_font(10, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        self.count_lbl = tk.Label(head, text="实时记录接收、广播与设置变化", font=W.ui_font(8), fg=DIM, bg=CARD)
        self.count_lbl.pack(side="left", padx=(sc(10), 0), pady=(sc(2), 0))
        self.btn_copy = W.RoundedButton(head, "复制日志", self._copy, kind="ghost", height=26, font=W.ui_font(8, "bold"), padx=9, radius=8)
        self.btn_copy.pack(side="right")
        self.btn_clear = W.RoundedButton(head, "清空显示", self.app.clear_log_display, kind="ghost", height=26, font=W.ui_font(8, "bold"), padx=9, radius=8)
        self.btn_clear.pack(side="right", padx=(0, sc(4)))
        self.btn_live_log = W.RoundedButton(
            head, "实时心率日志：关", self._toggle_live_log, kind="soft", height=26,
            font=W.ui_font(8, "bold"), padx=9, radius=8,
        )
        self.btn_live_log.pack(side="right", padx=(0, sc(4)))

        body = tk.Frame(self, bg=CARD)
        body.pack(fill="both", expand=True, padx=sc(8), pady=(0, sc(8)))
        self.text = tk.Text(
            body, height=6, bg=LOG_BG, fg=TEXT_SOFT, font=W.mono_font(9), relief="flat", bd=0,
            wrap="word", padx=sc(10), pady=sc(6), insertbackground=TEXT, selectbackground=LOG_SELECT,
            highlightthickness=0, spacing1=1, spacing3=1,
        )
        self.vsb = ttk.Scrollbar(body, orient="vertical", command=self.text.yview, style="Pulse.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=self.vsb.set, state="disabled")
        self.text.pack(side="left", fill="both", expand=True)
        self.vsb.pack(side="right", fill="y", padx=(sc(4), 0))
        for tag, color in self.LEVEL_COLORS.items():
            self.text.tag_configure(tag, foreground=color)

    def append(self, entries: list[dict[str, Any]]) -> None:
        if not entries:
            return
        self.text.configure(state="normal")
        for item in entries:
            level = item.get("level", "info")
            if level not in ("info", "success", "warn", "error"):
                level = "info"
            self.text.insert("end", f"{item.get('time', '')}  ", "time")
            self.text.insert("end", str(item.get("message", "")) + "\n", level)
        # 仅保留最近 500 行，避免长时间运行占用内存
        try:
            lines = int(self.text.index("end-1c").split(".")[0])
            if lines > 500:
                self.text.delete("1.0", f"{lines - 500}.0")
        except (ValueError, tk.TclError):
            pass
        self.text.see("end")
        self.text.configure(state="disabled")

    def clear(self) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def get_text(self) -> str:
        return self.text.get("1.0", "end-1c")

    def set_live_log(self, enabled: bool) -> None:
        self.btn_live_log.set_text("实时心率日志：开" if enabled else "实时心率日志：关", "secondary" if enabled else "soft")

    def _toggle_live_log(self) -> None:
        self.app.toggle_live_hr_log()

    def _copy(self) -> None:
        content = self.get_text()
        if not content.strip():
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(content)
        except tk.TclError:
            pass
        self.btn_copy.set_text("已复制")
        self.after(1300, lambda: self.btn_copy.set_text("复制日志"))


# =========================================================================== 系统主题检测与主题模式
THEME_CYCLE = ("dark", "light", "system")
THEME_LABELS = {"dark": "深色", "light": "亮色", "system": "跟随系统"}


def _system_prefers_light() -> bool:
    """检测操作系统是否处于亮色模式（Windows 读取应用主题；其他系统默认深色）。"""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return bool(int(value))
        except Exception:  # noqa: BLE001 - 读取注册表失败时回退深色
            return False
    return False


# =========================================================================== 支持作者弹窗
SUPPORT_QR_PATH = str(resource_dir() / "pulsecast" / "assets" / "wechat_pay.png")
SUPPORT_TITLE = "支持作者"
SUPPORT_BODY = "这个软件完全免费，如果它帮助到了你，欢迎使用微信扫码支持作者，金额随意。"
SUPPORT_CAPTION = "微信收款码-打开微信「扫一扫」"


class SupportDialog(tk.Toplevel):
    """展示微信收款码的“支持作者”弹窗。"""

    def __init__(self, master: tk.Misc, app: "PulseCastApp"):
        super().__init__(master)
        self.app = app
        self._closed = False
        self._qr_image: Any = None
        self.title("支持作者 · PulseCast")
        self.configure(bg=CARD)
        self.resizable(False, False)
        try:
            self.transient(master.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())

        box = tk.Frame(self, bg=CARD)
        box.pack(fill="both", expand=True, padx=sc(22), pady=sc(18))

        self.title_lbl = tk.Label(box, text=SUPPORT_TITLE, font=W.ui_font(14, "bold"), fg=TEXT, bg=CARD)
        self.title_lbl.pack(anchor="center")
        self.body_lbl = tk.Label(
            box, text=SUPPORT_BODY, font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD,
            justify="center", wraplength=sc(330),
        )
        self.body_lbl.pack(anchor="center", pady=(sc(7), sc(12)))

        self.qr_card = tk.Frame(box, bg="#FFFFFF", highlightbackground=CARD_BORDER, highlightthickness=1)
        self.qr_card.pack(anchor="center")
        qr_inner = tk.Frame(self.qr_card, bg="#FFFFFF")
        qr_inner.pack(padx=sc(8), pady=sc(8))
        try:
            self._qr_image = tk.PhotoImage(file=SUPPORT_QR_PATH)
            self.qr_label = tk.Label(qr_inner, image=self._qr_image, bg="#FFFFFF", bd=0)
        except tk.TclError:
            self._qr_image = None
            self.qr_label = tk.Label(
                qr_inner, text="收款码图片缺失", font=W.ui_font(9), fg=MUTED, bg="#FFFFFF",
                width=28, height=10,
            )
        self.qr_label.pack()

        self.caption_lbl = tk.Label(
            box, text=SUPPORT_CAPTION, font=W.ui_font(8, "bold"), fg=MUTED, bg=CARD,
        )
        self.caption_lbl.pack(anchor="center", pady=(sc(8), 0))

        btns = tk.Frame(box, bg=CARD)
        btns.pack(fill="x", pady=(sc(12), 0))
        self.btn_close = W.RoundedButton(
            btns, "关闭", self._close, kind="secondary", height=32,
            font=W.ui_font(9, "bold"), padx=22,
        )
        self.btn_close.pack(side="right")

        self.update_idletasks()
        try:
            width, height = self.winfo_reqwidth(), self.winfo_reqheight()
            x = app.winfo_rootx() + max(0, (app.winfo_width() - width) // 2)
            y = app.winfo_rooty() + max(0, (app.winfo_height() - height) // 2 - 10)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.btn_close.focus_set()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.grab_release()
        except tk.TclError:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass


# =========================================================================== 主窗口
class PulseCastApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.controller = PulseController()
        self._closing = False
        self._pending_display: dict[str, Any] = {}
        self._display_timer: str | None = None
        self._display_lock_until = 0.0
        self._last_log_id = 0
        self._tick_n = 0
        self._tick_id: str | None = None
        self._autostart_id: str | None = None
        self._tab = ""
        self._icon_ref = None
        self._header: tk.Frame | None = None
        self._body: tk.Frame | None = None
        self._theme_mode = "dark"
        self._theme_effective = "dark"
        self._last_theme_check = 0.0
        self.support_dialog: SupportDialog | None = None
        self.floating_window: Any | None = None
        self._floating_failed = False

        # 高 DPI：显式设置 Tk 字体缩放，使点数字体与像素布局按同一倍率放大
        try:
            self.tk.call("tk", "scaling", (96.0 / 72.0) * W.UI_SCALE)
        except tk.TclError:
            pass

        # 先按配置应用深色/亮色/跟随系统主题，再构建界面
        mode = (self.controller.config().get("appearance") or {}).get("theme", "dark")
        self._apply_palette_mode(mode)

        self.title(APP_TITLE)
        self.configure(bg=BG)
        self._center_window(1280, 920)
        self._apply_min_size()
        W.setup_styles(self)
        self._set_icon()

        self._build_header()
        self._build_body()
        self.show_tab("receiver")
        self._sync_run_buttons(self.controller.snapshot())
        self._sync_live_button(self.controller.config())
        self._sync_theme_button()
        self._sync_live_log_button()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind_all("<MouseWheel>", self._on_mousewheel)
        self._autostart_id = self.after(250, self._auto_start)
        self._tick_id = self.after(33, self._tick)

    # ------------------------------------------------------------------ 主题
    def _resolve_theme(self, mode: str) -> str:
        if mode == "light":
            return "light"
        if mode == "system":
            return "light" if _system_prefers_light() else "dark"
        return "dark"

    def _apply_palette_mode(self, mode: str) -> None:
        mode = mode if mode in THEME_CYCLE else "dark"
        effective = self._resolve_theme(mode)
        self._theme_mode = mode
        self._theme_effective = effective
        W.set_palette(effective)
        W.sync_module(sys.modules[__name__])
        W.sync_module(workout_ui_mod)

    def _sync_theme_button(self) -> None:
        btn = getattr(self, "btn_theme", None)
        if btn is not None:
            btn.set_text(f"主题：{THEME_LABELS.get(self._theme_mode, '深色')}", "secondary")

    def cycle_theme(self) -> None:
        if self._closing:
            return
        idx = THEME_CYCLE.index(self._theme_mode) if self._theme_mode in THEME_CYCLE else 0
        self.set_theme(THEME_CYCLE[(idx + 1) % len(THEME_CYCLE)])

    def set_theme(self, mode: str, log: bool = True) -> None:
        """切换界面主题：dark / light / system；持久化并立即重建界面。"""
        if self._closing:
            return
        mode = mode if mode in THEME_CYCLE else "dark"
        prev_effective = self._theme_effective
        if log or mode != self._theme_mode:
            try:
                self.controller.update_appearance(mode)
            except Exception as exc:  # noqa: BLE001
                self.controller.state.log("error", f"保存界面主题失败：{exc}")
        self._apply_palette_mode(mode)
        self._last_theme_check = time.time()
        if self._theme_effective != prev_effective:
            self._rebuild_ui()
        else:
            self._sync_theme_button()
            if log:
                self.refresh_now()

    def open_support_dialog(self) -> SupportDialog | None:
        """打开“支持作者”弹窗；已打开时复用并置前。"""
        if self._closing:
            return None
        dialog = self.support_dialog
        if dialog is not None and not dialog._closed:
            try:
                if dialog.winfo_exists():
                    dialog.deiconify()
                    dialog.lift()
                    dialog.focus_set()
                    return dialog
            except tk.TclError:
                pass
        dialog = SupportDialog(self, self)
        self.support_dialog = dialog
        return dialog

    def _maybe_follow_system_theme(self, now: float) -> None:
        if self._theme_mode != "system" or self._closing:
            return
        if now - self._last_theme_check < 1.5:
            return
        self._last_theme_check = now
        effective = "light" if _system_prefers_light() else "dark"
        if effective != self._theme_effective:
            self._apply_palette_mode("system")
            self._rebuild_ui()

    def _rebuild_ui(self) -> None:
        """主题变化后按当前调色板重建界面，保留页签、服务与日志内容。"""
        tab = self._tab or "receiver"
        self._cancel_pending_display()
        for attr in ("_header", "_body"):
            widget = getattr(self, attr, None)
            if widget is not None:
                try:
                    widget.destroy()
                except tk.TclError:
                    pass
            setattr(self, attr, None)
        self.configure(bg=BG)
        W.setup_styles(self)
        self._set_icon()
        self._build_header()
        self._build_body()
        self._tab = ""
        self.show_tab(tab)
        snap = self.controller.snapshot()
        cfg = self.controller.config()
        self._sync_run_buttons(snap)
        self._sync_live_button(cfg)
        self._sync_theme_button()
        self._sync_live_log_button()
        logs = self.controller.state.get_logs()
        if logs:
            self.log_panel.append(logs[-300:])
            self._last_log_id = max(self._last_log_id, int(logs[-1]["id"]))
        self._refresh_ui(time.time())

    # ------------------------------------------------------------------ 初始化辅助
    def _center_window(self, width: int, height: int) -> None:
        try:
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            width = min(sc(width), max(sc(1240), sw - sc(40)))
            height = min(sc(height), max(sc(780), sh - sc(80)))
            width = min(width, sw)
            height = min(height, sh)
            x = max(0, (sw - width) // 2)
            y = max(0, (sh - height) // 2 - sc(20))
            self.geometry(f"{width}x{height}+{x}+{y}")
        except tk.TclError:
            self.geometry(f"{sc(width)}x{sc(height)}")

    def _apply_min_size(self) -> None:
        """最小窗口尺寸按缩放折算，并避免在小屏幕上超出可用高度。"""
        try:
            sw = self.winfo_screenwidth()
            sh = self.winfo_screenheight()
            logical_w = max(960, int(sw / W.UI_SCALE))
            logical_h = max(640, int(sh / W.UI_SCALE) - 90)
            self.minsize(sc(min(1240, logical_w)), sc(min(860, logical_h)))
        except tk.TclError:
            self.minsize(sc(1240), sc(860))

    def _set_icon(self) -> None:
        try:
            icon = W.make_logo_image(64)
            if icon is not None:
                self._icon_ref = icon
                self.iconphoto(True, icon)
        except Exception:
            pass

    # ------------------------------------------------------------------ 顶栏
    def _build_header(self) -> None:
        header = tk.Frame(self, bg=BG)
        self._header = header
        header.pack(fill="x", padx=sc(24), pady=(sc(18), sc(12)))
        header.grid_columnconfigure(1, weight=1)

        brand = tk.Frame(header, bg=BG)
        brand.grid(row=0, column=0, sticky="w")
        logo = W.make_logo_image(sc(46))
        if logo is not None:
            self._logo_ref = logo
            tk.Label(brand, image=logo, bg=BG).pack(side="left", padx=(0, sc(12)))
        title_box = tk.Frame(brand, bg=BG)
        title_box.pack(side="left")
        tr = tk.Frame(title_box, bg=BG)
        tr.pack(anchor="w")
        tk.Label(tr, text="PulseCast", font=(FONT_NUM, 22, "bold"), fg=TEXT, bg=BG).pack(side="left")
        tk.Label(tr, text="心率工坊", font=W.ui_font(9, "bold"), fg=ACCENT_TEXT, bg=BADGE_BG, padx=sc(8), pady=sc(2)).pack(side="left", padx=(sc(9), 0), pady=(sc(5), 0))
        tk.Label(title_box, text="小米手环心率 · 直播叠加控制台", font=W.ui_font(8), fg=MUTED, bg=BG).pack(anchor="w", pady=(sc(2), 0))

        pills = tk.Frame(header, bg=BG)
        pills.grid(row=0, column=1, sticky="w", padx=(sc(20), 0))
        self.pill_rx = W.StatusPill(pills, "接收：未启动", DIM, bg=BG)
        self.pill_rx.pack(side="left", padx=(0, sc(8)))
        self.pill_http = W.StatusPill(pills, "广播：未启动", DIM, bg=BG)
        self.pill_http.pack(side="left")

        btns = tk.Frame(header, bg=BG)
        btns.grid(row=0, column=2, sticky="e")
        self._live_btn_hidden: bool | None = None
        self.btn_support = W.RoundedButton(btns, "支持作者", self.open_support_dialog, kind="secondary", height=36, font=W.ui_font(9, "bold"), padx=10)
        self.btn_support.pack(side="left", padx=(0, sc(6)))
        self.btn_theme = W.RoundedButton(btns, f"主题：{THEME_LABELS.get(self._theme_mode, '深色')}", self.cycle_theme, kind="secondary", height=36, font=W.ui_font(9, "bold"), padx=10)
        self.btn_theme.pack(side="left", padx=(0, sc(6)))
        self.btn_live = W.RoundedButton(btns, "隐藏实时心率", self.toggle_live_data, kind="secondary", height=36, font=W.ui_font(9, "bold"), padx=10)
        self.btn_live.pack(side="left", padx=(0, sc(6)))
        self.btn_page = W.RoundedButton(btns, "打开显示页", self.open_page, kind="secondary", height=36, font=W.ui_font(9, "bold"), padx=10)
        self.btn_page.pack(side="left")
        self.btn_editor = W.RoundedButton(btns, "页面编辑器", self.open_editor, kind="secondary", height=36, font=W.ui_font(9, "bold"), padx=10)
        self.btn_editor.pack(side="left", padx=(sc(6), 0))
        self.btn_run = W.RoundedButton(btns, "启动服务", self.toggle_run, kind="success", height=36, font=W.ui_font(9, "bold"), padx=14)
        self.btn_run.pack(side="left", padx=(sc(6), 0))

    # ------------------------------------------------------------------ 主体
    def _build_body(self) -> None:
        body = tk.Frame(self, bg=BG)
        self._body = body
        body.pack(fill="both", expand=True, padx=sc(24), pady=(0, sc(18)))
        body.grid_columnconfigure(0, minsize=sc(382))
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        left = tk.Frame(body, bg=BG, width=sc(382))
        left.grid(row=0, column=0, sticky="nsew", padx=(0, sc(18)))
        left.grid_propagate(False)
        self.left_col = left
        self.heart_card = HeartCard(left, self)
        self.heart_card.pack(fill="x")
        self.status_card = StatusCard(left, self)
        self.status_card.pack(fill="both", expand=True, pady=(sc(14), 0))

        right = tk.Frame(body, bg=BG)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        self.right_col = right

        tabbar = tk.Frame(right, bg=BG)
        tabbar.grid(row=0, column=0, sticky="ew", pady=(0, sc(10)))
        self.tab_buttons: dict[str, W.TabButton] = {}
        for key, label, width in (("receiver", "接收设置", 116), ("display", "显示设置", 116), ("workout", "运动记录", 116)):
            btn = W.TabButton(tabbar, label, lambda k=key: self.show_tab(k), width=width, height=36, bg=BG)
            btn.pack(side="left", padx=(0, sc(6)))
            self.tab_buttons[key] = btn
        tk.Label(tabbar, text="显示设置自动保存 · 运动记录自动生成报告 · 接收设置需保存", font=W.ui_font(8), fg=DIM, bg=BG).pack(side="right", pady=(sc(9), 0))

        self.tab_host = tk.Frame(right, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        self.tab_host.grid(row=1, column=0, sticky="nsew")
        self.receiver_panel = ReceiverPanel(self.tab_host, self)
        self.display_panel = DisplayPanel(self.tab_host, self)
        self.workout_panel = WorkoutPanel(self.tab_host, self)
        self.log_panel = LogPanel(right, self)
        self.log_panel.grid(row=2, column=0, sticky="ew", pady=(sc(12), 0))

    def show_tab(self, name: str) -> None:
        if self._tab == name:
            return
        self._tab = name
        for key, btn in self.tab_buttons.items():
            btn.set_selected(key == name)
        for panel in (self.receiver_panel, self.display_panel, self.workout_panel):
            panel.pack_forget()
        if name == "display":
            self.display_panel.pack(fill="both", expand=True)
        elif name == "workout":
            self.workout_panel.pack(fill="both", expand=True)
            self.workout_panel.on_show()
        else:
            self.receiver_panel.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ 生命周期
    def _auto_start(self) -> None:
        if self._closing:
            return
        try:
            self.controller.start()
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"启动服务时发生异常：{exc}")
        self._sync_run_buttons(self.controller.snapshot())
        self.refresh_now()

    def toggle_run(self) -> None:
        if self._closing:
            return
        self.btn_run.set_enabled(False)
        try:
            if self.controller.running:
                self.controller.stop()
            else:
                self.controller.start()
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"切换服务状态失败：{exc}")
        finally:
            self.btn_run.set_enabled(True)
        self._sync_run_buttons(self.controller.snapshot())
        self.refresh_now()

    def on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        for attr in ("_display_timer", "_tick_id", "_autostart_id"):
            timer = getattr(self, attr, None)
            if timer is not None:
                try:
                    self.after_cancel(timer)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        try:
            if self.floating_window is not None:
                self.floating_window.destroy()
        except Exception:
            pass
        try:
            # 正在进行的运动记录在关闭时自动结束并保存，避免丢失本次数据
            if self.controller.workout.active:
                self.controller.stop_workout()
        except Exception:
            pass
        try:
            self.controller.shutdown()
        except Exception:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ 打开页面 / 复制
    def open_page(self) -> None:
        snap = self.controller.snapshot()
        srv = snap["server"]
        if not srv.get("httpRunning"):
            self.controller.state.log("warn", "页面服务尚未启动，无法打开显示页")
            self.refresh_now()
            return
        webbrowser.open(srv["url"])

    def open_editor(self) -> None:
        snap = self.controller.snapshot()
        srv = snap["server"]
        if not srv.get("httpRunning"):
            self.controller.state.log("warn", "页面服务尚未启动，无法打开编辑器")
            self.refresh_now()
            return
        webbrowser.open(srv.get("editorUrl") or (srv["url"] + "editor"))

    def copy_text(self, text: str, button: W.RoundedButton | None = None) -> None:
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
        except tk.TclError:
            return
        if button is not None:
            button.set_text("已复制")
            self.after(1300, lambda: button.set_text("复制"))

    def clear_log_display(self) -> None:
        logs = self.controller.state.get_logs()
        if logs:
            self._last_log_id = max(self._last_log_id, logs[-1]["id"])
        self.log_panel.clear()

    # ------------------------------------------------------------------ 显示配置变更
    def _cancel_pending_display(self) -> None:
        if self._display_timer is not None:
            try:
                self.after_cancel(self._display_timer)
            except tk.TclError:
                pass
            self._display_timer = None
        self._pending_display.clear()

    def queue_display_change(self, partial: dict[str, Any], delay: int = 120) -> None:
        self._pending_display.update(partial)
        self._display_lock_until = time.time() + 30.0
        if self._display_timer is not None:
            try:
                self.after_cancel(self._display_timer)
            except tk.TclError:
                pass
        self._display_timer = self.after(delay, self._flush_display_change)

    def _flush_display_change(self) -> None:
        self._display_timer = None
        pending = self._pending_display
        self._pending_display = {}
        if not pending or self._closing:
            return
        try:
            result = self.controller.update_display(pending)
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"保存显示设置失败：{exc}")
            self._display_lock_until = 0.0
            return
        self._display_lock_until = time.time() + 0.25
        self.display_panel.load_display(result)
        self.refresh_now()

    def apply_preset(self, preset_id: str) -> None:
        self._cancel_pending_display()
        try:
            result = self.controller.apply_preset(preset_id)
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"应用主题预设失败：{exc}")
            return
        self._display_lock_until = time.time() + 0.25
        self.display_panel.load_display(result)
        label = PRESETS.get(preset_id, {}).get("label", preset_id)
        self.controller.state.log("info", f"已应用主题预设：{label}，显示配置已保存")
        self.refresh_now()

    def reset_display(self) -> None:
        self._cancel_pending_display()
        try:
            result = self.controller.reset_display()
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"恢复默认样式失败：{exc}")
            return
        self._display_lock_until = time.time() + 0.25
        self.display_panel.load_display(result)
        self.controller.state.log("info", "显示样式已恢复为默认配置")
        self.refresh_now()

    # ------------------------------------------------------------------ 周期刷新
    def _tick(self) -> None:
        if self._closing:
            return
        now = time.time()
        self._maybe_follow_system_theme(now)
        if self._closing:
            return
        if self._tick_n % 3 == 0:
            self._refresh_ui(now)
        self.heart_card.animate(now)
        if self.floating_window is not None:
            self.floating_window.animate(now)
        self._tick_n += 1
        self._tick_id = self.after(33, self._tick)

    def refresh_now(self) -> None:
        if not self._closing:
            self._refresh_ui(time.time())

    # ------------------------------------------------------------------ 桌面悬浮窗
    def set_floating_option(self, key: str, value: bool, log: bool = True) -> None:
        """切换悬浮窗显示 / 置顶 / 锁定并持久化（实时心率卡片、悬停按钮与右键菜单共用）。"""
        if self._closing:
            return
        if key == "enabled":
            self._floating_failed = False
        try:
            saved = self.controller.update_floating({key: bool(value)})
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"保存悬浮窗设置失败：{exc}")
            self.refresh_now()
            return
        if log:
            message = ""
            if key == "enabled":
                if saved.get("enabled"):
                    message = "桌面悬浮窗已显示：拖动可移动、右下角可缩放，鼠标悬停可置顶或锁定"
                else:
                    message = "桌面悬浮窗已隐藏"
            elif key == "topmost":
                message = "桌面悬浮窗已置顶" if saved.get("topmost") else "桌面悬浮窗已取消置顶"
            elif key == "locked":
                message = "桌面悬浮窗位置已锁定（禁止拖动与缩放）" if saved.get("locked") else "桌面悬浮窗位置已解锁"
            if message:
                self.controller.state.log("info", message)
        self.heart_card.sync_floating(saved)
        self.refresh_now()

    def save_floating_geometry(self, partial: dict[str, Any]) -> None:
        """保存悬浮窗拖拽后的位置或缩放后的尺寸（不写日志，避免拖动时刷屏）。"""
        if self._closing:
            return
        try:
            saved = self.controller.update_floating(partial)
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"保存悬浮窗位置/大小失败：{exc}")
            return
        self.heart_card.sync_floating(saved)
        self.refresh_now()

    def reset_floating_size(self) -> None:
        """悬浮窗恢复默认大小 360×176，并在必要时把它拉回屏幕可见范围。"""
        if self._closing:
            return
        w0, h0 = 360, 176
        cfg = self.controller.config().get("floating") or {}
        partial: dict[str, Any] = {"width": w0, "height": h0}
        if cfg.get("x") is not None and cfg.get("y") is not None:
            try:
                from .floating import virtual_screen_logical
                vx, vy, vw, vh = virtual_screen_logical(self)
                partial["x"] = int(max(vx, min(vx + vw - w0, float(cfg["x"]))))
                partial["y"] = int(max(vy, min(vy + vh - h0, float(cfg["y"]))))
            except (TypeError, ValueError, tk.TclError):
                pass
        try:
            saved = self.controller.update_floating(partial)
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"恢复悬浮窗默认大小失败：{exc}")
            return
        self.controller.state.log("info", "桌面悬浮窗已恢复默认大小（360×176）")
        self.heart_card.sync_floating(saved)
        self.refresh_now()

    def _sync_floating(self, snap: dict[str, Any], cfg: dict[str, Any]) -> None:
        fcfg = cfg.get("floating") or {}
        self.heart_card.sync_floating(fcfg)
        if fcfg.get("enabled"):
            if self.floating_window is None:
                if self._floating_failed:
                    return
                try:
                    from .floating import FloatingHeartWindow
                    self.floating_window = FloatingHeartWindow(self)
                except Exception as exc:  # noqa: BLE001
                    self._floating_failed = True
                    self.controller.state.log("error", f"创建桌面悬浮窗失败：{exc}")
                    return
            display = snap.get("display") or cfg.get("display") or {}
            self.floating_window.apply(snap, display, fcfg)
        elif self.floating_window is not None:
            self.floating_window.hide()

    def _sync_run_buttons(self, snap: dict[str, Any]) -> None:
        running = bool(snap.get("running"))
        if running:
            self.btn_run.set_text("停止服务", "danger")
        else:
            self.btn_run.set_text("启动服务", "success")
        http_up = bool((snap.get("server") or {}).get("httpRunning"))
        self.btn_page.set_enabled(http_up)
        self.btn_editor.set_enabled(http_up)

    def _sync_live_button(self, cfg: dict[str, Any]) -> None:
        hidden = not bool((cfg.get("display") or {}).get("showData", True))
        if hidden == self._live_btn_hidden:
            return
        self._live_btn_hidden = hidden
        if hidden:
            self.btn_live.set_text("显示实时心率", "secondary")
        else:
            self.btn_live.set_text("隐藏实时心率", "secondary")

    def toggle_live_data(self) -> None:
        """切换直播页面是否展示实时心率数据（接收、广播与日志不受影响）。"""
        if self._closing:
            return
        self._cancel_pending_display()
        current = bool((self.controller.config().get("display") or {}).get("showData", True))
        target = not current
        try:
            result = self.controller.update_display({"showData": target})
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"切换实时心率展示失败：{exc}")
            self.refresh_now()
            return
        self._display_lock_until = time.time() + 0.25
        self.display_panel.load_display(result)
        if target:
            self.controller.state.log("success", "显示页已恢复展示实时心率数据")
        else:
            self.controller.state.log("info", "显示页已隐藏实时心率数据（接收与日志继续运行）")
        self._sync_live_button(self.controller.config())
        self.refresh_now()

    def _sync_live_log_button(self) -> None:
        panel = getattr(self, "log_panel", None)
        if panel is not None:
            panel.set_live_log(bool(getattr(self.controller.state, "log_live_hr", False)))

    def toggle_live_hr_log(self) -> None:
        """切换运行日志是否逐条记录实时心率数据（不影响关键事件日志）。"""
        if self._closing:
            return
        target = not bool(self.controller.state.log_live_hr)
        try:
            enabled = self.controller.set_live_hr_log(target)
        except Exception as exc:  # noqa: BLE001
            self.controller.state.log("error", f"切换实时心率日志失败：{exc}")
            enabled = bool(self.controller.state.log_live_hr)
        self._sync_live_log_button()
        self.refresh_now()
        if enabled:
            self.log_panel.set_live_log(True)

    def _refresh_pills(self, snap: dict[str, Any]) -> None:
        state = (snap.get("receiver") or {}).get("state", "stopped")
        if snap.get("live"):
            if snap.get("demo"):
                self.pill_rx.set("接收：演示模式", AMBER)
            else:
                self.pill_rx.set("接收：已连接", GREEN)
        elif state == "scanning":
            self.pill_rx.set("接收：扫描中", BLUE)
        elif state == "stale":
            self.pill_rx.set("接收：信号中断", AMBER)
        elif state == "error":
            self.pill_rx.set("接收：蓝牙异常", RED)
        elif state == "stopped":
            self.pill_rx.set("接收：已停止", DIM)
        else:
            self.pill_rx.set("接收：等待数据", MUTED)

        srv = snap.get("server") or {}
        if srv.get("httpRunning"):
            self.pill_http.set(f"广播：端口 {srv.get('httpPort', 3030)} 运行中", GREEN)
        elif srv.get("httpError"):
            self.pill_http.set("广播：端口不可用", RED)
        else:
            self.pill_http.set("广播：未启动", DIM)

    def _refresh_ui(self, now: float) -> None:
        snap = self.controller.snapshot()
        cfg = self.controller.config()
        self._last_snap = snap
        self._sync_live_button(cfg)
        self._sync_live_log_button()
        self._sync_theme_button()

        self.heart_card.update_state(snap)
        self._sync_floating(snap, cfg)
        self.status_card.update_state(snap, cfg)
        self._refresh_pills(snap)
        self._sync_run_buttons(snap)
        self.receiver_panel.update_devices(
            snap.get("devices") or [], bool(snap.get("running")), (snap.get("receiver") or {}).get("state", "stopped")
        )

        # 从页面编辑器同步显示配置到控制台
        server_display = snap.get("display") or {}
        if (
            self._display_timer is None
            and not self._pending_display
            and now >= self._display_lock_until
            and server_display != self.display_panel.display
        ):
            self.display_panel.load_display(server_display)

        # 追加新日志
        logs = self.controller.state.get_new_logs(self._last_log_id)
        if logs:
            self._last_log_id = logs[-1]["id"]
            self.log_panel.append(logs)

        # 运动记录页签：实时统计与历史视图刷新
        if self._tab == "workout":
            self.workout_panel.refresh()

    # ------------------------------------------------------------------ 滚轮路由
    def _on_mousewheel(self, event: Any) -> str | None:
        widget = event.widget
        if isinstance(widget, (tk.Text, ttk.Treeview)):
            return None
        try:
            delta = int(event.delta)
        except (TypeError, ValueError):
            return None
        steps = -1 if delta > 0 else 1
        w = widget
        while w is not None:
            if isinstance(w, W.ScrollFrame):
                w.scroll(steps * 3)
                return "break"
            w = getattr(w, "master", None)
        return None


def main() -> None:
    app = PulseCastApp()
    app.mainloop()


if __name__ == "__main__":
    main()
