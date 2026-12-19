"""桌面控制台的“运动记录”面板与运动分析报告视图。

结构：
- WorkoutPanel：左侧按“游戏 / 运动”分组选择预设，开始后切换为实时计时卡片；
  顶部可切换“历史记录”列表；右侧固定为报告视图（实时预览 / 本次报告 / 历史报告）。
- WorkoutReportView：仿手环 App 的分析报告，含消耗千卡、平均/最高心率、
  心率曲线、五区间分布、有氧/无氧训练效果与运动负荷评级及趋势。
"""

from __future__ import annotations

import math
import time
import tkinter as tk
from datetime import datetime
from typing import Any, Callable

from . import widgets as W
from .widgets import sc, scf
from .widgets import (
    ACCENT_TEXT, AMBER, BADGE_BG, BLUE, CARD, CARD_BORDER, CARD_SUB, CHART_EMPTY, CHART_EMPTY_HINT,
    CHART_LABEL_ALT, CHIP_BG, CHIP_BORDER, CHIP_HOVER, CHIP_HOVER_BORDER, DIM, DIVIDER_SOFT,
    EMPTY_FOOT, EMPTY_ICON_1, EMPTY_ICON_2, ERROR_TEXT, FOOT_TEXT, GREEN, GRID, HISTORY_HOVER,
    HISTORY_HOVER_BORDER, MUTED, ORANGE, RED, TEXT, TEXT_SOFT, TREND_UP, TRACK, ZONE_RANGE,
)
from .workout import (
    WORKOUT_GROUPS,
    WORKOUT_PRESETS,
    bmi_category,
    format_duration,
    format_timer,
    get_preset,
    group_of,
    validate_profile,
    zone_for_bpm,
)


def _fmt_datetime(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return "—"


def _fmt_short_date(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return "—"


# =========================================================================== 预设按钮
class PresetChip(tk.Canvas):
    """运动预设小卡片（2 列网格布局）。"""

    def __init__(
        self,
        master: tk.Misc,
        preset: dict[str, Any],
        command: Callable[[str], None],
        selected: bool = False,
        width: int = 76,
        height: int = 36,
        bg: str | None = None,
    ):
        bg = bg or CARD
        self._bg = bg
        self._preset = preset
        self._command = command
        self._selected = bool(selected)
        self._hover = False
        width, height = sc(width), sc(height)
        self._cw, self._ch = width, height
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.bind("<Button-1>", lambda e: self._command(self._preset["id"]))
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self._draw()

    def _set_hover(self, value: bool) -> None:
        if value != self._hover:
            self._hover = value
            self._draw()

    def set_selected(self, selected: bool) -> None:
        selected = bool(selected)
        if selected != self._selected:
            self._selected = selected
            self._draw()

    def is_selected(self) -> bool:
        return bool(self._selected)

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._cw, self._ch
        accent = self._preset.get("color", RED)
        if self._selected:
            fill, outline, width, fg = W.mix(CARD, accent, 0.16), accent, 1.6, TEXT
        elif self._hover:
            fill, outline, width, fg = CHIP_HOVER, CHIP_HOVER_BORDER, 1.0, TEXT
        else:
            fill, outline, width, fg = CHIP_BG, CHIP_BORDER, 1.0, TEXT_SOFT
        W.round_rect(self, 1, 1, w - 1, h - 1, sc(9), fill=fill, outline=outline, width=width)
        if self._selected:
            self.create_oval(sc(3), h / 2 - sc(8), sc(19), h / 2 + sc(8), fill=W.mix(CARD, accent, 0.32), outline="")
        self.create_oval(sc(8), h / 2 - sc(3), sc(14), h / 2 + sc(3), fill=accent, outline="")
        self.create_text(
            sc(21), h / 2 + 0.5, text=self._preset["label"], anchor="w", fill=fg,
            font=W.ui_font(8, "bold" if self._selected else "normal"),
        )


# =========================================================================== 报告图表
class HeartChart(tk.Canvas):
    """心率曲线：保留均值折线、网格与面积填充。"""

    def __init__(self, master: tk.Misc, height: int = 96, bg: str | None = None):
        bg = bg or CARD_SUB
        super().__init__(master, width=sc(200), height=sc(height), bg=bg, highlightthickness=0, bd=0)
        self._bg = bg
        self._report: dict[str, Any] | None = None
        self._live = False
        self._empty_text = "等待心率数据…"
        self.bind("<Configure>", lambda e: self._draw())

    def set_report(self, report: dict[str, Any] | None, live: bool = False) -> None:
        self._report = report
        self._live = bool(live)
        self._draw()

    def clear(self, text: str = "等待心率数据…") -> None:
        self._report = None
        self._empty_text = text
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 12 or h <= 12:
            return
        report = self._report
        pts: list[tuple[float, int]] = []
        if report:
            for item in report.get("timeline") or []:
                try:
                    pts.append((float(item["t"]), int(item["bpm"])))
                except (KeyError, TypeError, ValueError):
                    continue
        if not pts:
            self.create_text(w / 2, h / 2 - sc(7), text=self._empty_text, fill=CHART_EMPTY, font=W.ui_font(9))
            self.create_text(w / 2, h / 2 + sc(11), text="开始统计后，心率曲线会实时绘制在这里", fill=CHART_EMPTY_HINT, font=W.ui_font(8))
            return
        preset = (report or {}).get("preset") or {}
        line_col = preset.get("color") or RED
        left, right, top, bottom = sc(32), sc(10), sc(9), sc(18)
        plot_w = max(sc(24), w - left - right)
        plot_h = max(sc(20), h - top - bottom)
        bpms = [b for _, b in pts]
        bmin, bmax = min(bpms), max(bpms)
        span = max(bmax - bmin, 24)
        pad = max(6.0, span * 0.16)
        y_lo = max(30, int(math.floor((bmin - pad) / 10.0) * 10))
        y_hi = int(math.ceil((bmax + pad) / 10.0) * 10)
        if y_hi - y_lo < 30:
            y_hi = y_lo + 30
        dur = float((report or {}).get("durationSec") or 0)
        t_max = max(dur, max(t for t, _ in pts), 1.0)

        def map_x(t: float) -> float:
            return left + max(0.0, min(1.0, t / t_max)) * plot_w

        def map_y(b: float) -> float:
            frac = (b - y_lo) / max(1, y_hi - y_lo)
            return top + (1.0 - max(0.0, min(1.0, frac))) * plot_h

        base_y = top + plot_h
        # 横向网格与 Y 轴刻度
        for i in range(4):
            val = y_lo + (y_hi - y_lo) * i / 3.0
            y = map_y(val)
            self.create_line(left, y, w - right, y, fill=GRID, width=1)
            self.create_text(left - sc(6), y, text=str(int(round(val))), anchor="e", fill=CHART_LABEL_ALT, font=W.num_font(7))
        # X 轴时间刻度（起点 / 中点 / 终点）
        for frac in (0.0, 0.5, 1.0):
            label = format_duration(t_max * frac)
            x = left + plot_w * frac
            anchor = "w" if frac == 0.0 else ("e" if frac == 1.0 else "center")
            self.create_text(x, h - sc(7), text=label, anchor=anchor, fill=CHART_LABEL_ALT, font=W.mono_font(7))

        coords: list[float] = []
        for t, bpm in pts:
            coords.extend((map_x(t), map_y(bpm)))
        fill_col = W.mix(self._bg, line_col, 0.15)
        if len(pts) >= 2:
            polygon = [coords[0], base_y] + coords + [coords[-2], base_y]
            self.create_polygon(polygon, fill=fill_col, outline="")
            self.create_line(
                coords, fill=line_col, width=scf(2.2), smooth=True, splinesteps=10,
                capstyle=tk.ROUND, joinstyle=tk.ROUND,
            )
        # 端点高亮
        lx, ly = coords[-2], coords[-1]
        r1, r2 = sc(4), scf(2.2)
        self.create_oval(lx - r1, ly - r1, lx + r1, ly + r1, fill=W.mix(self._bg, line_col, 0.4), outline="")
        self.create_oval(lx - r2, ly - r2, lx + r2, ly + r2, fill=line_col, outline="#FFFFFF")


class ZoneRow(tk.Canvas):
    """单个心率区间行：标签、区间范围、占比、时长与进度条。"""

    def __init__(self, master: tk.Misc, height: int = 28, bg: str | None = None):
        bg = bg or CARD_SUB
        height = sc(height)
        super().__init__(master, width=sc(200), height=height, bg=bg, highlightthickness=0, bd=0)
        self._zone: dict[str, Any] | None = None
        self._h = height
        self.bind("<Configure>", lambda e: self._draw())

    def set_zone(self, zone: dict[str, Any]) -> None:
        self._zone = zone
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = max(self.winfo_width(), 160)
        # 行高随卡片拉伸（pack expand）；未完成布局时退回请求高度，避免文字与进度条错位
        try:
            actual_h = int(self.winfo_height())
        except tk.TclError:
            actual_h = 0
        h = actual_h if actual_h >= self._h else self._h
        z = self._zone
        if not z:
            return
        col = z.get("color", RED)
        pct = int(round(float(z.get("percent", 0))))
        ty = h / 2 - sc(4)
        self.create_text(0, ty, text=z.get("label", ""), anchor="w", fill=col, font=W.ui_font(8, "bold"))
        self.create_text(sc(32), ty + 0.5, text=z.get("range", ""), anchor="w", fill=ZONE_RANGE, font=W.ui_font(7))
        self.create_text(w, ty + 0.5, text=format_duration(z.get("seconds", 0)), anchor="e", fill=MUTED, font=W.mono_font(8))
        self.create_text(w - sc(41), ty, text=f"{pct}%", anchor="e", fill=TEXT, font=W.num_font(9, "bold"))
        bar_y1, bar_y2 = h - sc(8), h - sc(4)
        W.round_rect(self, 0, bar_y1, w, bar_y2, sc(2), fill=CARD_BORDER, outline="")
        fill_w = w * max(0.0, min(100.0, float(z.get("percent", 0)))) / 100.0
        if z.get("seconds", 0) and fill_w < sc(3):
            fill_w = sc(3)
        if fill_w >= sc(2):
            W.round_rect(self, 0, bar_y1, fill_w, bar_y2, sc(2), fill=col, outline="")


class EffectBar(tk.Canvas):
    """训练效果进度条（0–5）。"""

    def __init__(self, master: tk.Misc, height: int = 7, bg: str | None = None):
        bg = bg or CARD_SUB
        super().__init__(master, width=sc(80), height=sc(height), bg=bg, highlightthickness=0, bd=0)
        self._frac = 0.0
        self._color = BLUE
        self.bind("<Configure>", lambda e: self._draw())

    def set(self, frac: float, color: str) -> None:
        self._frac = max(0.0, min(1.0, float(frac)))
        self._color = color
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 2 or h <= 2:
            return
        W.round_rect(self, 0, 1, w, h - 1, (h - 2) / 2, fill=CARD_BORDER, outline="")
        fw = w * self._frac
        if fw >= sc(2):
            W.round_rect(self, 0, 1, max(sc(4), fw), h - 1, (h - 2) / 2, fill=self._color, outline="")


class MetricBox(tk.Frame):
    """报告顶部指标卡。"""

    def __init__(self, master: tk.Misc, title: str, unit: str = ""):
        super().__init__(master, bg=CARD_SUB, highlightbackground=CARD_BORDER, highlightthickness=1)
        tk.Label(self, text=title, font=W.ui_font(8), fg=MUTED, bg=CARD_SUB, anchor="w").pack(fill="x", padx=sc(9), pady=(sc(4), 0))
        row = tk.Frame(self, bg=CARD_SUB)
        row.pack(fill="x", padx=sc(9), pady=(0, 0))
        self.value_lbl = tk.Label(row, text="—", font=W.num_font(16, "bold"), fg=TEXT, bg=CARD_SUB)
        self.value_lbl.pack(side="left")
        self.unit_lbl = tk.Label(row, text=unit, font=W.num_font(8, "bold"), fg=DIM, bg=CARD_SUB)
        self.unit_lbl.pack(side="left", padx=(sc(3), 0), pady=(sc(5), 0))
        self.sub_lbl = tk.Label(self, text=" ", font=W.ui_font(7), fg=DIM, bg=CARD_SUB, anchor="w")
        self.sub_lbl.pack(fill="x", padx=sc(9), pady=(0, sc(2)))

    def set(self, value: str, sub: str = "", color: str | None = None, sub_color: str | None = None, unit: str | None = None) -> None:
        self.value_lbl.configure(text=value, fg=color or TEXT)
        self.sub_lbl.configure(text=sub or " ", fg=sub_color or DIM)
        if unit is not None:
            self.unit_lbl.configure(text=unit)


# =========================================================================== 报告视图
class WorkoutReportView(tk.Frame):
    def __init__(self, master: tk.Misc):
        super().__init__(master, bg=CARD)
        self._report: dict[str, Any] | None = None
        self._badge = ""
        self._live = False
        self._narrow: bool | None = None
        self.scroll = W.ScrollFrame(self, bg=CARD, fill_height=True)
        self.scroll.pack(fill="both", expand=True)
        self.wrap = tk.Frame(self.scroll.inner, bg=CARD)
        self.wrap.pack(fill="both", expand=True, padx=sc(14), pady=(sc(4), sc(4)))
        self._build_empty()
        self._build_content()
        self.show_empty(
            "还没有运动记录",
            "在左侧选择“游戏”或“运动”预设并开始统计，结束后将生成与手环 App 类似的运动分析报告。",
        )

    # ------------------------------------------------------------------ 构建
    def _build_empty(self) -> None:
        self.empty = tk.Frame(self.wrap, bg=CARD)
        icon = tk.Canvas(self.empty, width=sc(78), height=sc(78), bg=CARD, highlightthickness=0, bd=0)
        icon.pack(pady=(sc(14), sc(6)))
        icon.create_oval(sc(5), sc(5), sc(73), sc(73), outline=EMPTY_ICON_1, width=1)
        icon.create_oval(sc(13), sc(13), sc(65), sc(65), outline=EMPTY_ICON_2, width=1)
        pts: list[float] = []
        for i in range(41):
            x = 14 + i * (50 / 40)
            phase = (i / 40.0) * 2.0 % 1.0
            d = (phase - 0.33) / 0.12
            y = 39 - 13 * math.exp(-0.5 * d * d) * (1.0 if 0.25 < phase < 0.45 else 0.25)
            pts.extend((sc(x), sc(y)))
        icon.create_line(pts, fill=RED, width=scf(2.2), smooth=True, capstyle=tk.ROUND)
        self.empty_title = tk.Label(self.empty, text="", font=W.ui_font(12, "bold"), fg=TEXT, bg=CARD)
        self.empty_title.pack()
        self.empty_hint = tk.Label(
            self.empty, text="", font=W.ui_font(8), fg=MUTED, bg=CARD, justify="center", wraplength=sc(330),
        )
        self.empty_hint.pack(pady=(sc(5), 0), padx=sc(10))
        tk.Label(
            self.empty, text="消耗千卡  ·  心率区间  ·  训练效果  ·  负荷趋势",
            font=W.ui_font(8), fg=EMPTY_FOOT, bg=CARD,
        ).pack(pady=(sc(10), sc(14)))

    def _build_content(self) -> None:
        c = tk.Frame(self.wrap, bg=CARD)
        self.content = c

        # 标题行
        head = tk.Frame(c, bg=CARD)
        head.pack(fill="x")
        self.dot = tk.Canvas(head, width=sc(16), height=sc(34), bg=CARD, highlightthickness=0, bd=0)
        self.dot.pack(side="left", padx=(0, sc(6)))
        title_box = tk.Frame(head, bg=CARD)
        title_box.pack(side="left", fill="x", expand=True)
        self.title_lbl = tk.Label(title_box, text="—", font=W.ui_font(11, "bold"), fg=TEXT, bg=CARD, anchor="w")
        self.title_lbl.pack(fill="x")
        self.meta_lbl = tk.Label(title_box, text="—", font=W.ui_font(8), fg=MUTED, bg=CARD, anchor="w")
        self.meta_lbl.pack(fill="x", pady=(sc(1), 0))
        self.badge_lbl = tk.Label(head, text="", font=W.ui_font(8, "bold"), fg=ACCENT_TEXT, bg=BADGE_BG, padx=sc(9), pady=sc(3))
        self.badge_lbl.pack(side="right", pady=(sc(4), 0))

        # 指标卡
        mg = tk.Frame(c, bg=CARD)
        mg.pack(fill="x", pady=(sc(6), 0))
        for i in range(4):
            mg.grid_columnconfigure(i, weight=1, uniform="metric")
        self.m_cal = MetricBox(mg, "消耗热量", "千卡")
        self.m_avg = MetricBox(mg, "平均心率", "BPM")
        self.m_max = MetricBox(mg, "最高心率", "BPM")
        self.m_load = MetricBox(mg, "运动负荷", "")
        for i, box in enumerate((self.m_cal, self.m_avg, self.m_max, self.m_load)):
            box.grid(row=0, column=i, sticky="nsew", padx=(0, sc(6)) if i < 3 else (0, 0))

        # 心率曲线：垂直方向占据报告页的剩余空间，窗口越高曲线区越舒展
        self.chart_card = chart_card = tk.Frame(c, bg=CARD_SUB, highlightbackground=CARD_BORDER, highlightthickness=1)
        chart_card.pack(fill="both", expand=True, pady=(sc(6), 0))
        ch = tk.Frame(chart_card, bg=CARD_SUB)
        ch.pack(fill="x", padx=sc(12), pady=(sc(4), 0))
        tk.Label(ch, text="心率曲线", font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        self.chart_meta_lbl = tk.Label(ch, text="", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB)
        self.chart_meta_lbl.pack(side="right")
        self.chart = HeartChart(chart_card, height=64)
        self.chart.pack(fill="both", expand=True, padx=sc(6), pady=(0, sc(4)))

        # 左右并列：区间分布 / 训练效果与负荷
        self.side = tk.Frame(c, bg=CARD)
        self.side.pack(fill="x", pady=(sc(5), 0))
        self.side.bind("<Configure>", self._on_side_resize)

        # 心率区间卡片
        self.zones_card = tk.Frame(self.side, bg=CARD_SUB, highlightbackground=CARD_BORDER, highlightthickness=1)
        zh = tk.Frame(self.zones_card, bg=CARD_SUB)
        zh.pack(fill="x", padx=sc(12), pady=(sc(4), 0))
        tk.Label(zh, text="心率区间", font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        tk.Label(zh, text="占比 · 时长", font=W.ui_font(7), fg=DIM, bg=CARD_SUB).pack(side="right", pady=(sc(2), 0))
        zbox = tk.Frame(self.zones_card, bg=CARD_SUB)
        # 卡片被同行更高的“训练效果与负荷”撑高时，5 行区间等分剩余高度，
        # 行距随之舒展，不在卡片底部留下空白
        zbox.pack(fill="both", expand=True, padx=sc(12), pady=(sc(1), sc(4)))
        self.zbox = zbox
        self.zone_rows: list[ZoneRow] = []
        for _ in range(5):
            row = ZoneRow(zbox, height=22)
            row.pack(fill="both", expand=True)
            self.zone_rows.append(row)

        # 训练效果与负荷卡片
        self.effects_card = tk.Frame(self.side, bg=CARD_SUB, highlightbackground=CARD_BORDER, highlightthickness=1)
        eh = tk.Frame(self.effects_card, bg=CARD_SUB)
        eh.pack(fill="x", padx=sc(12), pady=(sc(4), 0))
        tk.Label(eh, text="训练效果与负荷", font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD_SUB).pack(side="left")
        eb = tk.Frame(self.effects_card, bg=CARD_SUB)
        eb.pack(fill="x", padx=sc(12), pady=(sc(2), sc(5)))
        self.aer_val, self.aer_lbl, self.aer_bar = self._effect_block(eb, "有氧训练效果")
        self.ana_val, self.ana_lbl, self.ana_bar = self._effect_block(eb, "无氧训练效果", top=4)
        tk.Frame(eb, bg=DIVIDER_SOFT, height=sc(1)).pack(fill="x", pady=(sc(5), sc(3)))
        load_head = tk.Frame(eb, bg=CARD_SUB)
        load_head.pack(fill="x")
        tk.Label(load_head, text="运动负荷", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB).pack(side="left", pady=(sc(2), 0))
        self.load_val_lbl = tk.Label(load_head, text="—", font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD_SUB)
        self.load_val_lbl.pack(side="right")
        self.trend_lbl = tk.Label(eb, text="", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB, anchor="w", justify="left", wraplength=sc(180))
        self.trend_lbl.pack(fill="x", pady=(sc(1), 0))

        self.foot_lbl = tk.Label(
            c, text="", font=W.ui_font(7), fg=FOOT_TEXT, bg=CARD, anchor="w", justify="left", wraplength=sc(430),
        )
        self.foot_lbl.pack(fill="x", pady=(sc(1), 0))

    def _effect_block(self, parent: tk.Misc, title: str, top: int = 0) -> tuple[tk.Label, tk.Label, EffectBar]:
        head = tk.Frame(parent, bg=CARD_SUB)
        head.pack(fill="x", pady=(sc(top), 0))
        tk.Label(head, text=title, font=W.ui_font(8), fg=MUTED, bg=CARD_SUB).pack(side="left", pady=(sc(1), 0))
        right = tk.Frame(head, bg=CARD_SUB)
        right.pack(side="right")
        lbl = tk.Label(right, text="等待数据", font=W.ui_font(8, "bold"), fg=MUTED, bg=CARD_SUB)
        lbl.pack(side="right", padx=(sc(3), 0), pady=(sc(1), 0))
        val = tk.Label(right, text="—", font=W.num_font(13, "bold"), fg=BLUE, bg=CARD_SUB)
        val.pack(side="right")
        bar = EffectBar(parent, height=6)
        bar.pack(fill="x", pady=(sc(2), 0))
        return val, lbl, bar

    def _on_side_resize(self, event: Any) -> None:
        # 左右卡片在窄/宽布局间切换后内容所需高度会变化，布局稳定后重算滚动区域
        self.after_idle(self.scroll.refresh)
        narrow = event.width < 460
        if narrow == self._narrow:
            return
        self._narrow = narrow
        self.zones_card.grid_forget()
        self.effects_card.grid_forget()
        if narrow:
            self.side.grid_columnconfigure(0, weight=1)
            self.side.grid_columnconfigure(1, weight=0, minsize=0)
            self.zones_card.grid(row=0, column=0, sticky="nsew", padx=0)
            self.effects_card.grid(row=1, column=0, sticky="nsew", padx=0, pady=(sc(8), 0))
        else:
            self.side.grid_columnconfigure(0, weight=11, uniform="side")
            self.side.grid_columnconfigure(1, weight=8, uniform="side")
            self.zones_card.grid(row=0, column=0, sticky="nsew", padx=0)
            self.effects_card.grid(row=0, column=1, sticky="nsew", padx=(sc(8), 0))

    # ------------------------------------------------------------------ 对外展示
    def show_empty(self, title: str, hint: str) -> None:
        self._report = None
        self._badge = ""
        try:
            self.content.pack_forget()
        except tk.TclError:
            pass
        self.empty_title.configure(text=title)
        self.empty_hint.configure(text=hint)
        if not self.empty.winfo_ismapped() or not self.empty.winfo_manager():
            self.empty.pack(fill="both", expand=True)
        self.scroll.canvas.yview_moveto(0)
        self.after_idle(self.scroll.refresh)

    def show_report(self, report: dict[str, Any], badge: str = "", live: bool = False) -> None:
        self._report = report
        self._badge = badge
        self._live = live
        try:
            self.empty.pack_forget()
        except tk.TclError:
            pass
        if not self.content.winfo_manager():
            self.content.pack(fill="both", expand=True)
        preset = report.get("preset") or {}
        accent = preset.get("color") or RED
        profile = report.get("profile") or {}
        has_data = bool(report.get("hasData", report.get("avgBpm") is not None))

        # 标题与徽标
        self.dot.delete("all")
        self.dot.create_oval(sc(1), sc(9), sc(15), sc(23), fill=W.mix(CARD, accent, 0.28), outline="")
        self.dot.create_oval(sc(5), sc(13), sc(11), sc(19), fill=accent, outline="")
        self.title_lbl.configure(text=preset.get("label", "运动记录"))
        meta = f"{_fmt_datetime(report.get('startedAt', 0))} · {preset.get('groupLabel', '')} · 时长 {format_duration(report.get('durationSec', 0))}"
        if live:
            meta += " · 统计中"
        self.meta_lbl.configure(text=meta)
        self.badge_lbl.configure(text=badge or "报告")

        # 顶部指标
        avg = report.get("avgBpm")
        mx = report.get("maxBpm")
        load = int(report.get("load") or 0)
        self.m_cal.set(
            str(int(report.get("calories") or 0)) if has_data else "0",
            sub="预估消耗" if has_data else "等待数据",
            color=TEXT if has_data else DIM,
        )
        self.m_avg.set(
            str(avg) if avg is not None else "—",
            sub=f"最低 {report.get('minBpm')} BPM" if report.get("minBpm") is not None else "等待心率",
            color=TEXT if avg is not None else DIM,
        )
        self.m_max.set(
            str(mx) if mx is not None else "—",
            sub="峰值心率" if mx is not None else "等待心率",
            color=TEXT if mx is not None else DIM,
        )
        self.m_load.set(
            str(load) if has_data else "—",
            sub=str(report.get("loadLevel") or "等待数据"),
            color=TEXT if has_data else DIM,
            sub_color=(report.get("loadColor") or MUTED) if has_data else DIM,
            unit="",
        )

        # 心率曲线
        if avg is not None:
            self.chart_meta_lbl.configure(text=f"平均 {avg} · 最高 {mx} BPM")
        else:
            self.chart_meta_lbl.configure(text="等待心率数据")
        self.chart.set_report(report, live=live)

        # 区间分布（从高到低，与手环 App 一致）
        zones = list(report.get("zones") or [])
        if len(zones) == len(self.zone_rows):
            for row, zone in zip(self.zone_rows, reversed(zones)):
                row.set_zone(zone)

        # 训练效果
        def fill_effect(val_lbl: tk.Label, lbl: tk.Label, bar: EffectBar, te: Any, label: str, color: str) -> None:
            if te is None:
                val_lbl.configure(text="—", fg=DIM)
                lbl.configure(text="等待数据", fg=DIM)
                bar.set(0.0, color)
            else:
                val_lbl.configure(text=f"{float(te):.1f}", fg=color)
                lbl.configure(text=label, fg=color)
                bar.set(max(0.0, min(1.0, float(te) / 5.0)), color)

        fill_effect(
            self.aer_val, self.aer_lbl, self.aer_bar,
            report.get("aerobicTe"), str(report.get("aerobicLabel") or ""), report.get("aerobicColor") or BLUE,
        )
        fill_effect(
            self.ana_val, self.ana_lbl, self.ana_bar,
            report.get("anaerobicTe"), str(report.get("anaerobicLabel") or ""), report.get("anaerobicColor") or AMBER,
        )
        lv_color = report.get("loadColor") or TEXT_SOFT
        if has_data:
            self.load_val_lbl.configure(text=f"{load} · {report.get('loadLevel', '')}", fg=lv_color)
        else:
            self.load_val_lbl.configure(text="— · 等待数据", fg=DIM)
        trend = report.get("trend") or {}
        direction = trend.get("direction", "none")
        arrow, tcolor = {
            "up": ("▲", TREND_UP),
            "down": ("▼", BLUE),
            "flat": ("●", MUTED),
            "none": ("○", DIM),
        }.get(direction, ("○", DIM))
        self.trend_lbl.configure(text=f"{arrow} {trend.get('text', '暂无趋势数据')}", fg=tcolor)

        # 说明
        if profile:
            weight = float(profile.get("weightKg") or 65)
            age = int(profile.get("age") or 30)
            height = float(profile.get("heightCm") or 170)
            rest = int(profile.get("restHr") or 60)
            bmi = float(profile.get("bmi") or (weight / ((height / 100.0) ** 2)))
            foot = (
                f"按 {height:g} cm · {weight:g} kg（BMI {bmi:.1f} · {bmi_category(bmi)}）· {age} 岁 · "
                f"静息 {rest} BPM 估算千卡与训练效果（TRIMP），仅供训练参考。"
            )
        else:
            foot = "千卡与训练效果为估算值，仅供训练参考。"
        self.foot_lbl.configure(text=foot)
        self.foot_lbl.configure(wraplength=sc(430))


# =========================================================================== 历史记录条目
class HistoryItem(tk.Canvas):
    def __init__(
        self, master: tk.Misc, record: dict[str, Any], command: Callable[[str], None],
        width: int = 240, height: int = 64, bg: str | None = None, selected: bool = False,
    ):
        bg = bg or CARD
        self._bg = bg
        self._record = record
        self._command = command
        self._selected = bool(selected)
        self._hover = False
        width, height = sc(width), sc(height)
        self._cw, self._ch = width, height
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.bind("<Button-1>", lambda e: self._command(self._record["id"]))
        self.bind("<Enter>", lambda e: self._set_hover(True))
        self.bind("<Leave>", lambda e: self._set_hover(False))
        self._draw()

    def _set_hover(self, value: bool) -> None:
        if value != self._hover:
            self._hover = value
            self._draw()

    def set_selected(self, selected: bool) -> None:
        selected = bool(selected)
        if selected != self._selected:
            self._selected = selected
            self._draw()

    def is_selected(self) -> bool:
        return bool(self._selected)

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._cw, self._ch
        rec = self._record
        preset = rec.get("preset") or {}
        accent = preset.get("color") or RED
        if self._selected:
            fill, outline, width = W.mix(CARD, accent, 0.14), accent, 1.5
        elif self._hover:
            fill, outline, width = HISTORY_HOVER, HISTORY_HOVER_BORDER, 1.0
        else:
            fill, outline, width = CHIP_BG, CHIP_BORDER, 1.0
        W.round_rect(self, 1, 1, w - 1, h - 1, sc(10), fill=fill, outline=outline, width=width)
        # 左侧色条
        W.round_rect(self, sc(7), sc(10), sc(10), h - sc(10), scf(1.5), fill=accent, outline="")
        # 第一行：项目 + 时长
        self.create_text(sc(17), sc(15), text=preset.get("label", "运动记录"), anchor="w", fill=TEXT, font=W.ui_font(9, "bold"))
        self.create_text(w - sc(10), sc(15), text=format_duration(rec.get("durationSec", 0)), anchor="e", fill=TEXT_SOFT, font=W.mono_font(8))
        # 第二行：时间 + 负荷
        self.create_text(sc(17), sc(31), text=_fmt_short_date(rec.get("startedAt", 0)), anchor="w", fill=MUTED, font=W.ui_font(7))
        lv_text = f"负荷 {rec.get('load', 0)} · {rec.get('loadLevel', '')}"
        self.create_text(w - sc(10), sc(31), text=lv_text, anchor="e", fill=rec.get("loadColor") or TEXT_SOFT, font=W.ui_font(7, "bold"))
        # 第三行：心率与热量
        avg = rec.get("avgBpm")
        summary = f"均 {avg if avg is not None else '—'} · 最高 {rec.get('maxBpm', '—')} BPM · {rec.get('calories', 0)} 千卡"
        self.create_text(sc(17), sc(47), text=summary, anchor="w", fill=DIM, font=W.ui_font(7))


# =========================================================================== 个人参数对话框
class ProfileDialog(tk.Toplevel):
    """录入身高、体重、年龄与静息心率，实时预览最大心率与 BMI。"""

    FIELDS = (
        ("height_cm", "身高", "cm"),
        ("weight_kg", "体重", "kg"),
        ("age", "年龄", "岁"),
        ("rest_hr", "静息心率", "BPM"),
    )

    def __init__(self, master: tk.Misc, app: Any, panel: "WorkoutPanel", profile: dict[str, Any]):
        super().__init__(master)
        self.app = app
        self.panel = panel
        self._closed = False
        self._vars: dict[str, tk.StringVar] = {}
        self._entries: dict[str, tk.Entry] = {}
        self.title("个人参数 · 运动记录")
        self.configure(bg=CARD)
        self.resizable(False, False)
        try:
            self.transient(master.winfo_toplevel())
        except tk.TclError:
            pass
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        box = tk.Frame(self, bg=CARD)
        box.pack(fill="both", expand=True, padx=sc(18), pady=sc(14))
        tk.Label(box, text="个人参数", font=W.ui_font(12, "bold"), fg=TEXT, bg=CARD).pack(anchor="w")
        tk.Label(
            box, text="用于估算最大心率、消耗热量与训练效果；保存后后续统计立即生效。",
            font=W.ui_font(8), fg=MUTED, bg=CARD, anchor="w",
        ).pack(anchor="w", pady=(sc(2), sc(10)))

        form = tk.Frame(box, bg=CARD)
        form.pack(fill="x")
        form.grid_columnconfigure(1, weight=1)
        defaults = {
            "height_cm": 170, "weight_kg": 65, "age": 30, "rest_hr": 60,
        }
        for row, (key, label, unit) in enumerate(self.FIELDS):
            value = profile.get(key, defaults[key])
            try:
                num = float(value)
                text = f"{num:g}"
            except (TypeError, ValueError):
                text = str(defaults[key])
            tk.Label(form, text=label, font=W.ui_font(9), fg=TEXT_SOFT, bg=CARD, anchor="w").grid(
                row=row, column=0, sticky="w", pady=sc(5),
            )
            var = tk.StringVar(master=self, value=text)
            entry = tk.Entry(
                form, textvariable=var, width=12, font=W.num_font(10, "bold"), justify="center",
                bg=W.FIELD_BG, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0,
                highlightthickness=1, highlightbackground=W.BORDER_LIGHT, highlightcolor=RED,
            )
            entry.grid(row=row, column=1, sticky="ew", padx=(sc(10), sc(6)), ipady=sc(5))
            tk.Label(form, text=unit, font=W.ui_font(8), fg=DIM, bg=CARD, width=4, anchor="w").grid(
                row=row, column=2, sticky="w",
            )
            var.trace_add("write", lambda *_a: self._update_preview())
            self._vars[key] = var
            self._entries[key] = entry

        self.preview_lbl = tk.Label(box, text="", font=W.ui_font(8, "bold"), fg=BLUE, bg=CARD, anchor="w")
        self.preview_lbl.pack(fill="x", pady=(sc(8), 0))
        self.error_lbl = tk.Label(
            box, text="", font=W.ui_font(8), fg=ERROR_TEXT, bg=CARD, anchor="w", justify="left", wraplength=sc(310),
        )
        self.error_lbl.pack(fill="x", pady=(sc(3), 0))

        btns = tk.Frame(box, bg=CARD)
        btns.pack(fill="x", pady=(sc(10), 0))
        self.btn_save = W.RoundedButton(
            btns, "保存参数", self._save, kind="primary", height=32,
            font=W.ui_font(9, "bold"), padx=16,
        )
        self.btn_save.pack(side="right")
        self.btn_cancel = W.RoundedButton(
            btns, "取消", self._cancel, kind="secondary", height=32,
            font=W.ui_font(9, "bold"), padx=14,
        )
        self.btn_cancel.pack(side="right", padx=(0, sc(8)))

        self._update_preview()
        self.update_idletasks()
        try:
            x = panel.winfo_rootx() + max(0, (panel.winfo_width() - self.winfo_reqwidth()) // 2)
            y = panel.winfo_rooty() + max(0, (panel.winfo_height() - self.winfo_reqheight()) // 3)
            self.geometry(f"+{x}+{y}")
        except tk.TclError:
            pass
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self._entries["height_cm"].focus_set()

    def _raw_values(self) -> dict[str, str]:
        return {key: self._vars[key].get().strip() for key, _label, _unit in self.FIELDS}

    def _update_preview(self) -> None:
        try:
            profile = validate_profile(self._raw_values())
        except ValueError:
            self.preview_lbl.configure(text="请填写有效的身高 / 体重 / 年龄 / 静息心率", fg=DIM)
            return
        height = profile["height_cm"]
        weight = profile["weight_kg"]
        age = profile["age"]
        bmi = round(weight / ((height / 100.0) ** 2), 1)
        hrmax = 220 - age
        self.preview_lbl.configure(
            text=f"最大心率 {hrmax} BPM · BMI {bmi:.1f}（{bmi_category(bmi)}）",
            fg=BLUE,
        )

    def _save(self) -> None:
        raw = self._raw_values()
        for key, label, _unit in self.FIELDS:
            if not raw.get(key):
                self.error_lbl.configure(text=f"请填写{label}")
                self._entries[key].focus_set()
                return
        try:
            profile = validate_profile(raw)
        except ValueError as exc:
            self.error_lbl.configure(text=str(exc))
            return
        try:
            result = self.app.controller.update_workout_profile(profile)
        except ValueError as exc:
            self.error_lbl.configure(text=str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            self.error_lbl.configure(text=f"保存失败：{exc}")
            return
        self.panel._on_profile_saved()
        self._close()

    def _cancel(self) -> None:
        self._close()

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


# =========================================================================== 运动记录主面板
class WorkoutPanel(tk.Frame):
    def __init__(self, master: tk.Misc, app: Any):
        super().__init__(master, bg=CARD)
        self.app = app
        self.manager = app.controller.workout
        self.selected_preset = WORKOUT_PRESETS[0]["id"]
        self.mode = "stats"
        self.current_report: dict[str, Any] | None = None
        self._fresh_report_id: str | None = None
        self._records_by_id: dict[str, dict[str, Any]] = {}
        self._history_items: dict[str, HistoryItem] = {}
        self._selected_history_id: str | None = None
        self._history_sig: tuple[str, ...] | None = None
        self._was_active = False
        self._last_live_draw = 0.0
        self._default_hint = "接入当前心率源，结束后自动生成报告并保存历史"
        self._dbg_last_live: dict[str, Any] | None = None
        self.profile_dialog: ProfileDialog | None = None

        # 顶栏：标题 + 个人参数 + 统计/历史切换
        top = tk.Frame(self, bg=CARD)
        top.pack(fill="x", padx=sc(16), pady=(sc(11), sc(7)))
        tk.Label(top, text="运动记录", font=W.ui_font(13, "bold"), fg=TEXT, bg=CARD).pack(side="left")
        tk.Label(
            top, text="选择预设 → 实时统计 → 生成卡路里、心率区间与训练效果报告",
            font=W.ui_font(8), fg=MUTED, bg=CARD,
        ).pack(side="left", padx=(sc(10), 0), pady=(sc(4), 0))
        self.mode_seg = W.SegmentedControl(
            top, [("stats", "运动统计"), ("history", "历史记录")], "stats",
            command=self._on_mode_change, width=178, height=30, font=W.ui_font(8, "bold"), bg=CARD,
        )
        self.mode_seg.pack(side="right", pady=(0, 0))
        self.btn_profile = W.RoundedButton(
            top, "个人参数", self.open_profile_dialog, kind="secondary", height=30,
            font=W.ui_font(8, "bold"), padx=12, radius=9,
        )
        self.btn_profile.pack(side="right", padx=(0, sc(8)), pady=(0, 0))

        body = tk.Frame(self, bg=CARD)
        body.pack(fill="both", expand=True, padx=sc(16), pady=(0, sc(13)))
        body.grid_columnconfigure(0, minsize=sc(252))
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        self.left_host = tk.Frame(body, bg=CARD, width=sc(252), height=sc(10))
        self.left_host.grid(row=0, column=0, sticky="nsew", padx=(0, sc(12)))
        self.left_host.grid_propagate(False)
        self.left_host.pack_propagate(False)
        self.right_host = tk.Frame(body, bg=CARD)
        self.right_host.grid(row=0, column=1, sticky="nsew")
        self.left_host.grid_rowconfigure(0, weight=1)
        self.left_host.grid_columnconfigure(0, weight=1)

        self._build_setup_view()
        self._build_active_view()
        self._build_history_view()
        self.report_view = WorkoutReportView(self.right_host)
        self.report_view.pack(fill="both", expand=True)

        self.select_preset(self.selected_preset)
        self._update_profile_ui()
        self._refresh_history(force=True)
        self._was_active = self.manager.active
        self._apply_mode_layout()

    # ------------------------------------------------------------------ 左侧：预设选择
    def _build_setup_view(self) -> None:
        self.setup_view = tk.Frame(self.left_host, bg=CARD)
        head = tk.Frame(self.setup_view, bg=CARD)
        head.pack(fill="x", pady=(0, sc(2)))
        tk.Label(head, text="选择运动预设", font=W.ui_font(10, "bold"), fg=TEXT_SOFT, bg=CARD).pack(side="left")
        tk.Label(head, text=f"{len(WORKOUT_PRESETS)} 项", font=W.ui_font(8), fg=DIM, bg=CARD).pack(side="right", pady=(sc(2), 0))

        self.preset_scroll = W.ScrollFrame(self.setup_view, bg=CARD)
        self.preset_scroll.pack(fill="both", expand=True, pady=(sc(4), 0))
        wrap = tk.Frame(self.preset_scroll.inner, bg=CARD)
        wrap.pack(fill="x", padx=(0, sc(2)))
        self.preset_chips: dict[str, PresetChip] = {}
        for group in WORKOUT_GROUPS:
            ghead = tk.Frame(wrap, bg=CARD)
            ghead.pack(fill="x", pady=(sc(6), sc(4)))
            tk.Label(ghead, text="●", font=W.ui_font(8), fg=group["color"], bg=CARD).pack(side="left")
            tk.Label(ghead, text=group["label"], font=W.ui_font(9, "bold"), fg=TEXT_SOFT, bg=CARD).pack(side="left", padx=(sc(3), 0))
            tk.Label(ghead, text=group["hint"], font=W.ui_font(7), fg=DIM, bg=CARD).pack(side="left", padx=(sc(8), 0), pady=(sc(2), 0))
            grid = tk.Frame(wrap, bg=CARD)
            grid.pack(fill="x")
            presets = [p for p in WORKOUT_PRESETS if p["group"] == group["id"]]
            for idx, preset in enumerate(presets):
                chip = PresetChip(
                    grid, preset, self.select_preset, selected=(preset["id"] == self.selected_preset),
                    width=76, height=36, bg=CARD,
                )
                chip.grid(row=idx // 3, column=idx % 3, padx=(0, sc(4)), pady=(0, sc(5)), sticky="w")
                self.preset_chips[preset["id"]] = chip

        foot = tk.Frame(self.setup_view, bg=CARD)
        foot.pack(fill="x", pady=(sc(6), 0))
        self.profile_lbl = tk.Label(foot, text="", font=W.ui_font(7), fg=MUTED, bg=CARD, anchor="w")
        self.profile_lbl.pack(fill="x", pady=(0, sc(6)))
        self.sel_name_lbl = tk.Label(foot, text="", font=W.ui_font(9, "bold"), fg=RED, bg=CARD, anchor="w")
        self.sel_name_lbl.pack(fill="x")
        self.sel_hint_lbl = tk.Label(foot, text="", font=W.ui_font(8), fg=MUTED, bg=CARD, anchor="w")
        self.sel_hint_lbl.pack(fill="x", pady=(0, sc(7)))
        self.btn_start = W.RoundedButton(
            foot, "开始统计", self.start_selected, kind="primary", height=36,
            font=W.ui_font(10, "bold"), padx=16,
        )
        self.btn_start.pack(fill="x")
        self.start_hint = tk.Label(
            foot, text=self._default_hint, font=W.ui_font(7), fg=DIM, bg=CARD,
            anchor="w", justify="left", wraplength=sc(246),
        )
        self.start_hint.pack(fill="x", pady=(sc(6), 0))

    # ------------------------------------------------------------------ 左侧：实时统计
    def _build_active_view(self) -> None:
        self.active_view = tk.Frame(self.left_host, bg=CARD)
        self.active_state_lbl = tk.Label(self.active_view, text="● 正在统计", font=W.ui_font(8, "bold"), fg=GREEN, bg=CARD, anchor="w")
        self.active_state_lbl.pack(fill="x", pady=(0, sc(6)))
        self.active_name_lbl = tk.Label(self.active_view, text="—", font=W.ui_font(15, "bold"), fg=TEXT, bg=CARD, anchor="w")
        self.active_name_lbl.pack(fill="x")
        self.active_meta_lbl = tk.Label(self.active_view, text="", font=W.ui_font(8), fg=MUTED, bg=CARD, anchor="w")
        self.active_meta_lbl.pack(fill="x", pady=(sc(1), 0))

        timer_box = tk.Frame(self.active_view, bg=CARD)
        timer_box.pack(fill="x", pady=(sc(14), 0))
        self.timer_lbl = tk.Label(timer_box, text="00:00:00", font=W.num_font(31, "bold"), fg=TEXT, bg=CARD, anchor="w")
        self.timer_lbl.pack(fill="x")
        tk.Label(timer_box, text="运动时长", font=W.ui_font(8), fg=DIM, bg=CARD, anchor="w").pack(fill="x", pady=(0, 0))

        live_box = tk.Frame(self.active_view, bg=CARD_SUB, highlightbackground=CARD_BORDER, highlightthickness=1)
        live_box.pack(fill="x", pady=(sc(12), 0))
        tk.Label(live_box, text="实时心率", font=W.ui_font(8), fg=MUTED, bg=CARD_SUB, anchor="w").pack(fill="x", padx=sc(12), pady=(sc(7), 0))
        row = tk.Frame(live_box, bg=CARD_SUB)
        row.pack(fill="x", padx=sc(12), pady=(0, sc(1)))
        self.live_bpm_lbl = tk.Label(row, text="--", font=W.num_font(24, "bold"), fg=TEXT, bg=CARD_SUB)
        self.live_bpm_lbl.pack(side="left")
        tk.Label(row, text="BPM", font=W.num_font(9, "bold"), fg=DIM, bg=CARD_SUB).pack(side="left", padx=(sc(4), 0), pady=(sc(8), 0))
        self.live_zone_lbl = tk.Label(live_box, text="等待心率数据…", font=W.ui_font(8, "bold"), fg=AMBER, bg=CARD_SUB, anchor="w")
        self.live_zone_lbl.pack(fill="x", padx=sc(12), pady=(0, sc(8)))

        tk.Label(
            self.active_view,
            text="切换页签或最小化窗口不会中断统计；也可以直接关闭页面服务，记录会继续等待心率数据。",
            font=W.ui_font(7), fg=DIM, bg=CARD, anchor="w", justify="left", wraplength=sc(246),
        ).pack(fill="x", pady=(sc(8), 0))
        self.btn_stop = W.RoundedButton(
            self.active_view, "结束并生成报告", self.stop_active, kind="danger", height=38,
            font=W.ui_font(10, "bold"), padx=16,
        )
        self.btn_stop.pack(side="bottom", fill="x", pady=(sc(10), 0))

    # ------------------------------------------------------------------ 左侧：历史记录
    def _build_history_view(self) -> None:
        self.history_view = tk.Frame(self.left_host, bg=CARD)
        head = tk.Frame(self.history_view, bg=CARD)
        head.pack(fill="x", pady=(0, sc(2)))
        tk.Label(head, text="历史记录", font=W.ui_font(10, "bold"), fg=TEXT_SOFT, bg=CARD).pack(side="left")
        self.hist_count_lbl = tk.Label(head, text="共 0 条", font=W.ui_font(8), fg=DIM, bg=CARD)
        self.hist_count_lbl.pack(side="right", pady=(sc(2), 0))
        self.hist_scroll = W.ScrollFrame(self.history_view, bg=CARD)
        self.hist_scroll.pack(fill="both", expand=True, pady=(sc(5), 0))
        self.hist_inner = tk.Frame(self.hist_scroll.inner, bg=CARD)
        self.hist_inner.pack(fill="x", padx=(0, sc(2)))
        tk.Label(
            self.history_view, text="点击历史记录可在右侧回看完整报告", font=W.ui_font(7), fg=DIM, bg=CARD, anchor="w",
        ).pack(fill="x", pady=(sc(5), 0))

    # ------------------------------------------------------------------ 预设与提示
    def select_preset(self, preset_id: str) -> None:
        preset = get_preset(preset_id)
        if not preset or self.manager.active:
            return
        self.selected_preset = preset_id
        for key, chip in self.preset_chips.items():
            chip.set_selected(key == preset_id)
        group = group_of(preset)
        self.sel_name_lbl.configure(text=preset["label"], fg=preset.get("color") or RED)
        self.sel_hint_lbl.configure(text=f"{group['label']} · {preset['hint']} · MET {preset['met']:g}")
        self._set_hint("", "info")

    def _set_hint(self, text: str, level: str = "info") -> None:
        colors = {"info": MUTED, "ok": GREEN, "warn": AMBER, "error": ERROR_TEXT}
        if not text:
            text, level = self._default_hint, "info"
        self.start_hint.configure(text=text, fg=colors.get(level, MUTED))

    # ------------------------------------------------------------------ 个人参数
    def _profile_text(self) -> str:
        p = self.manager.profile
        h = p.get("height_cm", 170)
        w = p.get("weight_kg", 65)
        age = p.get("age", 30)
        rest = p.get("rest_hr", 60)
        return f"个人参数：{float(h):g} cm · {float(w):g} kg · {int(age)} 岁 · 静息 {int(rest)} BPM"

    def _update_profile_ui(self) -> None:
        try:
            self.profile_lbl.configure(text=self._profile_text())
        except tk.TclError:
            pass

    def open_profile_dialog(self) -> ProfileDialog | None:
        dialog = self.profile_dialog
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.lift()
                    dialog.focus_force()
                    return dialog
            except tk.TclError:
                pass
        try:
            self.profile_dialog = ProfileDialog(self, self.app, self, dict(self.manager.profile))
        except Exception as exc:  # noqa: BLE001
            self._set_hint(f"无法打开个人参数窗口：{exc}", "error")
            self.profile_dialog = None
            return None
        return self.profile_dialog

    def _on_profile_saved(self) -> None:
        self._update_profile_ui()
        self.refresh(force=True)
        self._set_hint(f"已保存{self._profile_text()}", "ok")

    # ------------------------------------------------------------------ 历史列表
    def _refresh_history(self, force: bool = False) -> list[dict[str, Any]]:
        records = self.manager.history()
        sig = tuple(str(r.get("id")) for r in records)
        if not force and sig == self._history_sig:
            return records
        self._history_sig = sig
        self._records_by_id = {str(r.get("id")): r for r in records}
        for child in self.hist_inner.winfo_children():
            child.destroy()
        self._history_items = {}
        self.hist_count_lbl.configure(text=f"共 {len(records)} 条")
        if not records:
            self._selected_history_id = None
            tk.Label(
                self.hist_inner, text="暂无历史记录\n完成一次运动统计后，报告会自动保存在这里。",
                font=W.ui_font(8), fg=DIM, bg=CARD, justify="center", wraplength=sc(220),
            ).pack(pady=(sc(34), 0))
            return records
        if self._selected_history_id not in self._records_by_id:
            self._selected_history_id = str(records[0]["id"])
        for rec in records:
            rid = str(rec["id"])
            item = HistoryItem(
                self.hist_inner, rec, self._select_history,
                width=238, height=64, bg=CARD, selected=(rid == self._selected_history_id),
            )
            item.pack(anchor="w", pady=(0, sc(6)))
            self._history_items[rid] = item
        return records

    def _select_history(self, record_id: str) -> None:
        if self.manager.active:
            return
        rec = self._records_by_id.get(str(record_id))
        if not rec:
            return
        self._selected_history_id = str(record_id)
        for key, item in self._history_items.items():
            item.set_selected(key == self._selected_history_id)
        if self.mode == "history":
            self.report_view.show_report(rec, badge="历史记录", live=False)

    # ------------------------------------------------------------------ 模式与视图
    def on_show(self) -> None:
        self._refresh_history()
        self._update_profile_ui()
        self._was_active = self.manager.active
        self.mode_seg.set_enabled(not self._was_active)
        self._apply_mode_layout()
        self.refresh(force=True)

    def _on_mode_change(self, mode: str) -> None:
        if self.manager.active:
            self.mode_seg.set("stats")
            return
        self.mode = mode
        self._apply_mode_layout()

    def _apply_mode_layout(self) -> None:
        for view in (self.setup_view, self.active_view, self.history_view):
            if view.winfo_manager():
                view.pack_forget()
        active = self.manager.active
        if active:
            self.mode = "stats"
            self.mode_seg.set("stats")
            self.mode_seg.set_enabled(False)
            self.active_view.pack(fill="both", expand=True)
            return
        self.mode_seg.set_enabled(True)
        if self.mode == "history":
            self.history_view.pack(fill="both", expand=True)
            records = self._refresh_history()
            if not records:
                self.report_view.show_empty(
                    "暂无历史记录",
                    "完成一次运动统计后，这里会显示对应的运动分析报告，可随时回看心率曲线与训练效果。",
                )
                return
            if self._selected_history_id not in self._records_by_id:
                self._selected_history_id = str(records[0]["id"])
            for key, item in self._history_items.items():
                item.set_selected(key == self._selected_history_id)
            rec = self._records_by_id.get(self._selected_history_id or "")
            if rec:
                self.report_view.show_report(rec, badge="历史记录", live=False)
            return
        # 统计模式空闲：左侧预设选择，右侧展示本次报告或最近一次记录
        self.setup_view.pack(fill="both", expand=True)
        records = self._refresh_history()
        if self.current_report is None or str(self.current_report.get("id")) not in self._records_by_id:
            self.current_report = records[0] if records else None
        if self.current_report:
            fresh = str(self.current_report.get("id")) == str(self._fresh_report_id)
            self.report_view.show_report(self.current_report, badge="本次报告" if fresh else "最近一次", live=False)
        else:
            self.report_view.show_empty(
                "还没有运动记录",
                "在左侧选择“游戏”或“运动”预设并开始统计，结束后将生成与手环 App 类似的运动分析报告。",
            )

    # ------------------------------------------------------------------ 开始 / 结束
    def start_selected(self) -> None:
        if self.manager.active:
            return
        try:
            self.app.controller.start_workout(self.selected_preset)
        except Exception as exc:  # noqa: BLE001
            self._set_hint(f"无法开始统计：{exc}", "error")
            return
        self._fresh_report_id = None
        self._was_active = True
        self.mode = "stats"
        self._set_hint("", "info")
        self._apply_mode_layout()
        self.refresh(force=True)

    def stop_active(self) -> None:
        if not self.manager.active:
            return
        self.btn_stop.set_enabled(False)
        try:
            report = self.app.controller.stop_workout()
        except Exception as exc:  # noqa: BLE001
            self.btn_stop.set_enabled(True)
            self._set_hint(f"结束统计失败：{exc}", "error")
            return
        self._was_active = False
        self._fresh_report_id = str(report["id"]) if report else None
        self._refresh_history(force=True)
        if report:
            self.current_report = report
            self._set_hint(f"报告已生成并保存：{report['preset']['label']} · {report['calories']} 千卡", "ok")
            self.mode = "stats"
        else:
            reason = self.manager.last_discard_reason or "未采集到有效心率，本次记录未保存"
            self._set_hint(reason, "warn")
        self._apply_mode_layout()

    def refresh(self, force: bool = False) -> None:
        """由主窗口周期调用；实时预览刷新的耗时操作限制在约 0.35s 一次。"""
        mgr = self.manager
        if force:
            self._update_profile_ui()
        active = mgr.active
        now = time.time()
        if active != self._was_active:
            self._was_active = active
            if not active:
                # 统计在界面外被结束（例如外部调用控制器）
                self._refresh_history()
                records = mgr.history()
                latest_id = str(records[0]["id"]) if records else None
                if latest_id and latest_id != str((self.current_report or {}).get("id")):
                    self.current_report = records[0]
                    self._fresh_report_id = latest_id
            self._apply_mode_layout()
        if active and self.mode == "stats":
            live = mgr.live()
            self._dbg_last_live = live
            self._update_active_view(live)
            if force or now - self._last_live_draw >= 0.35:
                self._last_live_draw = now
                report = live.get("report")
                if report:
                    self.report_view.show_report(report, badge="● 实时预览", live=True)

    def _update_active_view(self, live: dict[str, Any]) -> None:
        preset = live.get("preset") or {}
        self.active_name_lbl.configure(text=preset.get("label", "—"))
        self.active_meta_lbl.configure(text=f"{preset.get('groupLabel', '')} · {preset.get('hint', '')}")
        self.timer_lbl.configure(text=format_timer(live.get("elapsed", 0)))
        bpm = live.get("lastBpm")
        if live.get("lastLive") and bpm is not None:
            zone = zone_for_bpm(int(bpm), self.manager.limits["hrmax"])
            color = zone["color"] if zone else GREEN
            self.live_bpm_lbl.configure(text=str(int(bpm)), fg=color)
            self.live_zone_lbl.configure(text=f"{zone['label']}区间 · 正在采集" if zone else "正在采集", fg=color)
            self.active_state_lbl.configure(text="● 正在统计", fg=GREEN)
        else:
            self.live_bpm_lbl.configure(text="--", fg=DIM)
            self.live_zone_lbl.configure(text="等待心率数据…", fg=AMBER)
            self.active_state_lbl.configure(text="● 等待心率", fg=AMBER)
