"""桌面图形控制台自动化冒烟测试：真实 Tk 事件循环下的状态同步与控件联动。

运行方式（需要可用的桌面会话，Python 3.11）：
    python -m unittest tests.test_gui -v
"""

from __future__ import annotations

import json
import os
import re
import socket
import tempfile
import time
import sys
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from pulsecast import gui as gui_mod
from pulsecast import widgets as widgets_mod
from pulsecast.config import ConfigManager
from pulsecast.controller import PulseController
from pulsecast.themes import DISPLAY_DEFAULTS, PRESETS

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def pump(app: tk.Tk, seconds: float) -> None:
    end = time.time() + seconds
    while time.time() < end:
        try:
            app.update()
        except tk.TclError:
            break
        time.sleep(0.02)


class GuiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self.tmp.name) / "pulsecast_config.json"
        self.http_port = free_port()
        self.feed_port = free_port()
        self.cfg_path.write_text(json.dumps({
            "receiver": {"mac": "", "demo_mode": True, "stale_seconds": 5},
            "server": {"host": "127.0.0.1", "port": self.http_port, "feed_enabled": True, "feed_port": self.feed_port},
        }), encoding="utf-8")
        self.ctrl = PulseController(base_dir=ROOT, config_path=self.cfg_path)
        self.patcher = mock.patch.object(gui_mod, "PulseController", return_value=self.ctrl)
        self.patcher.start()
        self.app = gui_mod.PulseCastApp()
        # 等待自动启动 + 首条演示数据
        deadline = time.time() + 8.0
        while time.time() < deadline:
            pump(self.app, 0.1)
            if self.ctrl.snapshot()["live"]:
                break
        pump(self.app, 0.2)
        self.assertTrue(self.ctrl.snapshot()["live"], "演示数据未在预期时间内到达")

    def tearDown(self) -> None:
        try:
            self.app.on_close()
        except Exception:
            pass
        try:
            self.patcher.stop()
        finally:
            try:
                self.ctrl.shutdown()
            except Exception:
                pass
            self.tmp.cleanup()

    def test_auto_start_and_status_cards(self) -> None:
        snap = self.ctrl.snapshot()
        self.assertTrue(snap["running"])
        self.assertTrue(snap["server"]["httpRunning"])
        self.assertTrue(snap["server"]["feedRunning"])
        self.assertEqual(self.app._last_snap["bpm"], snap["bpm"])
        # 顶栏按钮运行中应为“停止服务”
        run_btn = self.app.btn_run
        self.assertTrue(run_btn.is_enabled())
        # 日志面板已写入启动与接收日志
        logs = self.ctrl.state.get_logs()
        self.assertTrue(any("PulseCast 已启动" in item["message"] for item in logs))
        self.assertTrue(any("收到首个心率" in item["message"] for item in logs))
        # 接收面板显示当前端口
        self.assertEqual(self.app.receiver_panel.port_var.get(), str(self.http_port))

    def test_heart_card_live_chart(self) -> None:
        card = self.app.heart_card
        # 演示模式每秒推送一次，等待累积多个采样点
        pump(self.app, 2.4)
        snap = self.ctrl.snapshot()
        hist_vals = [item[1] for item in snap["history"]]
        self.assertGreaterEqual(len(hist_vals), 2)
        pts, _t_now = card._chart_points(time.time())
        self.assertGreaterEqual(len(pts), 2)
        self.assertTrue(all(v in hist_vals for _, v in pts))
        # 图中只保留时间/心率刻度，不再绘制“xx BPM”数值胶囊
        texts = [
            card.canvas.itemcget(i, "text")
            for i in card.canvas.find_all()
            if card.canvas.type(i) == "text"
        ]
        self.assertFalse(any(re.match(r"^\d+ BPM$", t) for t in texts), texts)
        self.assertTrue(any(re.match(r"^\d{2}:\d{2}:\d{2}$", t) for t in texts), texts)
        # 每个采样点都以小圆点呈现在折线上
        dots = []
        for i in card.canvas.find_all():
            if card.canvas.type(i) != "oval":
                continue
            x0, y0, x1, y1 = card.canvas.coords(i)
            if x1 - x0 <= widgets_mod.scf(6.5) and y0 >= widgets_mod.sc(118):
                dots.append(i)
        self.assertGreaterEqual(len(dots), len(pts), "采样点未在折线上以小圆点呈现")
        # 采样点已通过平滑曲线连成折线（每个子段包含多个插值坐标）
        curve_lines = [
            card.canvas.coords(i)
            for i in card.canvas.find_all()
            if card.canvas.type(i) == "line" and len(card.canvas.coords(i)) >= 18
        ]
        self.assertTrue(curve_lines, "实时曲线缺少平滑连接线段")

        # 停止服务后清空采样，折线图回到空态提示
        self.app.toggle_run()
        pump(self.app, 0.6)
        pts, _t_now = card._chart_points(time.time())
        self.assertEqual(pts, [])
        self.assertEqual(card._empty_chart_text(self.ctrl.snapshot()), "接收已停止 · 等待心率数据")
        texts = [
            card.canvas.itemcget(i, "text")
            for i in card.canvas.find_all()
            if card.canvas.type(i) == "text"
        ]
        self.assertIn("接收已停止 · 等待心率数据", texts)

        # 信号中断（异常态）：保留曲线与最新数值，同时标注状态
        now = time.time()
        card.update_state({
            "bpm": 94, "live": False, "stale": True, "demo": False,
            "receiver": {"state": "stale", "message": "信号中断"},
            "serverTime": now, "historyWindow": 60,
            "history": [[now - 20, 88], [now - 10, 91], [now - 1, 94]],
            "stats": {"count": 3, "max": 94, "min": 88, "avg": 91.0},
        })
        texts = [
            card.canvas.itemcget(i, "text")
            for i in card.canvas.find_all()
            if card.canvas.type(i) == "text"
        ]
        self.assertIn("信号中断", texts)
        self.assertFalse(any(re.match(r"^\d+ BPM$", t) for t in texts), texts)
        self.assertEqual(card._empty_chart_text(card._snap), "信号中断 · 等待心率恢复")
        # 稀疏采样（约 10 秒一包）同样应连成平滑折线，而不是只剩孤立点
        stale_lines = [
            card.canvas.coords(i)
            for i in card.canvas.find_all()
            if card.canvas.type(i) == "line" and len(card.canvas.coords(i)) >= 18
        ]
        self.assertTrue(stale_lines, "稀疏采样未连接成平滑折线")

    def test_heart_chart_connects_gap_within_stale_timeout(self) -> None:
        card = self.app.heart_card
        self.app.toggle_run()  # 停止演示数据，改用手工构造的快照
        pump(self.app, 0.6)
        now = time.time()

        def curve_lines() -> list:
            return [
                card.canvas.coords(i)
                for i in card.canvas.find_all()
                if card.canvas.type(i) == "line" and len(card.canvas.coords(i)) >= 18
            ]

        # 4 个采样点中间有 25 秒空洞：超时时间 60 秒内应连成 3 段平滑子曲线（不断开）
        base = {
            "bpm": 92, "live": True, "stale": False, "demo": False,
            "receiver": {"state": "receiving", "message": "已接收心率"},
            "serverTime": now, "historyWindow": 60, "staleSeconds": 60,
            "history": [[now - 50, 80], [now - 49, 82], [now - 24, 90], [now - 23, 92]],
            "stats": {"count": 4, "max": 92, "min": 80, "avg": 86.0},
        }
        # 4 个原始采样 + 左右两端各 1 段水平保持 = 5 段平滑子曲线（不断开）
        card.update_state(base)
        self.assertEqual(len(curve_lines()), 5, "超时时间内的稀疏采样应连续连接")
        # 超时时间缩短为 15 秒：同一空洞超过超时时间，视为信号中断；
        # 两段各 2 个原始采样，前后各带 1 段水平保持，共 4 段子曲线
        card.update_state(dict(base, staleSeconds=15))
        self.assertEqual(len(curve_lines()), 4, "超过超时时间的空洞应断开")

    def test_heart_chart_holds_edges_for_sparse_samples(self) -> None:
        card = self.app.heart_card
        self.app.toggle_run()  # 停止演示数据，使用 20 秒一包的稀疏快照
        pump(self.app, 0.6)
        now = time.time()

        def curve_x_range() -> tuple[float, float]:
            xs: list[float] = []
            for i in card.canvas.find_all():
                if card.canvas.type(i) != "line":
                    continue
                coords = card.canvas.coords(i)
                if len(coords) >= 18:
                    xs.extend(coords[0::2])
            return min(xs), max(xs)

        base = {
            "bpm": 68, "live": True, "stale": False, "demo": False,
            "receiver": {"state": "receiving", "message": "已接收心率"},
            "serverTime": now, "historyWindow": 60, "staleSeconds": 30,
            "history": [[now - 53, 76], [now - 33, 70], [now - 13, 68]],
            "stats": {"count": 3, "max": 76, "min": 68, "avg": 71.3},
        }
        cw = card.canvas.winfo_width()
        w = max(widgets_mod.sc(340), cw if cw > 10 else widgets_mod.sc(368))
        plot_l, plot_r = widgets_mod.sc(30.0), w - widgets_mod.sc(12.0)

        # 实时：首尾读数水平保持到画布两侧，稀疏上报时曲线仍铺满整个窗口
        card.update_state(base)
        xmin, xmax = curve_x_range()
        self.assertAlmostEqual(xmin, plot_l, delta=1.5)
        self.assertAlmostEqual(xmax, plot_r, delta=1.5)

        # 超时中断（非实时）：不再向两侧保持，曲线止于最后采样点
        stale = dict(base, live=False, stale=True, receiver={"state": "stale", "message": "信号中断"})
        card.update_state(stale)
        _xmin, xmax2 = curve_x_range()
        self.assertLess(xmax2, plot_r - widgets_mod.sc(20))

    def test_display_sync_gui_and_external(self) -> None:
        panel = self.app.display_panel
        self.assertEqual(panel.display, self.ctrl.config()["display"])
        self.assertTrue(panel.preset_cards["crimson"].is_selected())
        self.assertEqual(
            set(panel.layout_tiles.keys()),
            {"glass", "overlay", "minimal", "solo", "ring", "ecg"},
        )

        # 1) GUI 点击预设 -> 后端落盘 + 选中态刷新（此前 bug：面板被空快照重置回默认）
        self.app.apply_preset("aurora")
        pump(self.app, 0.5)
        self.assertEqual(self.ctrl.config()["display"]["preset"], "aurora")
        self.assertEqual(ConfigManager(self.cfg_path).get_display()["preset"], "aurora")
        self.assertEqual(panel.display["preset"], "aurora")
        self.assertTrue(panel.preset_cards["aurora"].is_selected())
        self.assertFalse(panel.preset_cards["crimson"].is_selected())

        # 2) 页面编辑器侧（外部）修改 -> 桌面 GUI 自动同步
        self.ctrl.update_display({"layout": "ring", "fontScale": 120})
        pump(self.app, 0.6)
        self.assertEqual(panel.display["layout"], "ring")
        self.assertEqual(panel.display["fontScale"], 120)
        self.assertTrue(panel.layout_tiles["ring"].is_selected())
        self.assertFalse(panel.layout_tiles["glass"].is_selected())
        self.assertEqual(panel.sliders["fontScale"].get(), 120)

        # 3) 面板控件回调 -> 防抖保存并反映到后端
        panel._on_toggle("showWave", False)
        panel._on_layout_click("ecg")
        panel._on_slider("glow", 80)
        pump(self.app, 0.5)
        saved = self.ctrl.config()["display"]
        self.assertFalse(saved["showWave"])
        self.assertEqual(saved["layout"], "ecg")
        self.assertEqual(saved["glow"], 80)
        self.assertFalse(panel.toggles["showWave"].get())
        self.assertTrue(panel.layout_tiles["ecg"].is_selected())

        # 3b) 新增“纯数字”版式：点击落盘并刷新选中态
        panel._on_layout_click("solo")
        pump(self.app, 0.5)
        self.assertEqual(self.ctrl.config()["display"]["layout"], "solo")
        self.assertTrue(panel.layout_tiles["solo"].is_selected())
        self.assertFalse(panel.layout_tiles["ecg"].is_selected())

        # 4) 自定义颜色 -> 预设标记为 custom，外部改色 -> 卡片取消选中
        panel._apply_color("primary", "#12AB34")
        pump(self.app, 0.5)
        self.assertEqual(self.ctrl.config()["display"]["primary"], "#12AB34")
        self.assertEqual(self.ctrl.config()["display"]["preset"], "custom")
        self.assertFalse(any(card.is_selected() for card in panel.preset_cards.values()))

        # 5) 把颜色改回 aurora 配色 -> 自动识别回预设
        panel._apply_color("primary", PRESETS["aurora"]["primary"])
        pump(self.app, 0.5)
        self.assertEqual(self.ctrl.config()["display"]["preset"], "aurora")
        self.assertTrue(panel.preset_cards["aurora"].is_selected())

        # 6) 恢复默认
        self.app.reset_display()
        pump(self.app, 0.4)
        self.assertEqual(self.ctrl.config()["display"], DISPLAY_DEFAULTS)
        self.assertEqual(panel.display, DISPLAY_DEFAULTS)
        self.assertTrue(panel.preset_cards["crimson"].is_selected())

    def test_live_data_toggle_button_and_stale_range(self) -> None:
        app = self.app
        panel = app.display_panel
        # 接收设置：超时滑块上限为 60 秒
        self.assertEqual(app.receiver_panel.slider_stale._to, 60)
        self.assertEqual(app.receiver_panel._stale_value, 5)  # 测试配置显式设为 5

        # 顶栏按钮：切换直播页是否展示实时心率数据，并同步到显示设置与日志
        self.assertTrue(self.ctrl.config()["display"]["showData"])
        self.assertEqual(app.btn_live._text, "隐藏实时心率")
        app.toggle_live_data()
        pump(app, 0.25)
        self.assertFalse(self.ctrl.config()["display"]["showData"])
        self.assertFalse(panel.display["showData"])
        self.assertFalse(panel.toggles["showData"].get())
        self.assertEqual(app.btn_live._text, "显示实时心率")
        msgs = [item["message"] for item in self.ctrl.state.get_logs()]
        self.assertTrue(any("已隐藏实时心率数据" in m for m in msgs), msgs)

        app.toggle_live_data()
        pump(app, 0.25)
        self.assertTrue(self.ctrl.config()["display"]["showData"])
        self.assertTrue(panel.display["showData"])
        self.assertTrue(panel.toggles["showData"].get())
        self.assertEqual(app.btn_live._text, "隐藏实时心率")
        msgs = [item["message"] for item in self.ctrl.state.get_logs()]
        self.assertTrue(any("已恢复展示实时心率数据" in m for m in msgs), msgs)

    def test_receiver_panel_validation_and_apply(self) -> None:
        panel = self.app.receiver_panel
        # 非法端口被拦截，不修改配置
        panel.port_var.set("80")
        panel.apply()
        pump(self.app, 0.2)
        self.assertIn("页面端口", panel.hint_lbl.cget("text"))
        self.assertEqual(self.ctrl.config()["server"]["port"], self.http_port)

        # 端口冲突被拦截
        panel.port_var.set(str(self.http_port))
        panel.feed_port_var.set(str(self.http_port))
        panel.apply()
        pump(self.app, 0.2)
        self.assertIn("兼容源端口不能与页面端口相同", panel.hint_lbl.cget("text"))

        # 指定 MAC + 关闭演示模式 + 新端口：保存并重启服务
        new_port = free_port()
        new_feed = free_port()
        panel.port_var.set(str(new_port))
        panel.feed_port_var.set(str(new_feed))
        panel.sw_manual.set(True)
        panel._sync_mac_mode()
        panel._mac_var.set("aa-bb-cc-dd-ee-ff")
        panel.sw_demo.set(False)
        panel.apply()
        pump(self.app, 0.6)
        self.assertIn("已保存并应用", panel.hint_lbl.cget("text"))
        cfg = ConfigManager(self.cfg_path).get()
        self.assertEqual(cfg["server"]["port"], new_port)
        self.assertEqual(cfg["server"]["feed_port"], new_feed)
        self.assertEqual(cfg["receiver"]["mac"], "AA:BB:CC:DD:EE:FF")
        self.assertFalse(cfg["receiver"]["demo_mode"])
        snap = self.ctrl.snapshot()
        self.assertEqual(snap["server"]["httpPort"], new_port)
        self.assertTrue(snap["server"]["httpRunning"])
        self.assertTrue(snap["server"]["feedRunning"])

        # 停止服务后按钮状态与端口释放
        self.app.toggle_run()
        pump(self.app, 0.4)
        self.assertFalse(self.ctrl.running)
        self.assertFalse(self.ctrl.snapshot()["server"]["httpRunning"])
        self.assertFalse(self.app.btn_page.is_enabled())

    def test_workout_panel_stats_report_and_history(self) -> None:
        app = self.app
        app.show_tab("workout")
        pump(app, 0.35)
        panel = app.workout_panel
        self.assertEqual(app._tab, "workout")
        self.assertTrue(panel.setup_view.winfo_ismapped())
        self.assertTrue(panel.preset_chips["fps"].is_selected())

        # 预设按“游戏 / 运动”分组且可切换选中
        all_labels = [chip._preset["label"] for chip in panel.preset_chips.values()]
        self.assertIn("节奏光剑", all_labels)
        self.assertIn("划船机", all_labels)
        panel.select_preset("beat_saber")
        pump(app, 0.15)
        self.assertTrue(panel.preset_chips["beat_saber"].is_selected())
        self.assertFalse(panel.preset_chips["fps"].is_selected())
        self.assertEqual(panel.sel_name_lbl.cget("text"), "节奏光剑")

        # 开始统计：切换到实时卡片与实时报告预览
        panel.start_selected()
        pump(app, 1.6)
        self.assertTrue(self.ctrl.workout.active)
        self.assertTrue(panel.active_view.winfo_ismapped())
        self.assertFalse(panel.setup_view.winfo_ismapped())
        live = self.ctrl.workout.live()
        self.assertGreater(live.get("liveSec", 0), 0.5)
        self.assertEqual(panel.active_name_lbl.cget("text"), "节奏光剑")
        timer_text = panel.timer_lbl.cget("text")
        self.assertRegex(timer_text, r"^\d{2}:\d{2}:\d{2}$")
        self.assertEqual(panel.report_view.title_lbl.cget("text"), "节奏光剑")
        self.assertIn("实时预览", panel.report_view.badge_lbl.cget("text"))
        self.assertIn("结束统计后生成负荷趋势", panel.report_view.trend_lbl.cget("text"))
        self.assertNotEqual(panel.live_bpm_lbl.cget("text"), "--")
        # 统计中不允许切到历史记录
        panel._on_mode_change("history")
        self.assertEqual(panel.mode, "stats")

        # 结束：保存历史并显示本次报告
        panel.stop_active()
        pump(app, 0.35)
        self.assertFalse(self.ctrl.workout.active)
        self.assertTrue(panel.setup_view.winfo_ismapped())
        history = self.ctrl.workout.history()
        self.assertEqual(len(history), 1)
        rec = history[0]
        rv = panel.report_view
        self.assertEqual(rv.badge_lbl.cget("text"), "本次报告")
        self.assertEqual(rv.m_avg.value_lbl.cget("text"), str(rec["avgBpm"]))
        self.assertEqual(rv.m_cal.value_lbl.cget("text"), str(rec["calories"]))
        self.assertEqual([row._zone["label"] for row in rv.zone_rows], ["极限", "无氧", "有氧", "燃脂", "热身"])
        self.assertIsNotNone(rv.chart._report)
        self.assertIsNotNone(rec["trend"]["text"])
        self.assertIn("报告已生成", panel.start_hint.cget("text"))
        self.assertTrue((self.cfg_path.parent / "workout_history.json").exists())

        # 历史记录模式：列表与选中回看
        panel._on_mode_change("history")
        pump(app, 0.3)
        self.assertTrue(panel.history_view.winfo_ismapped())
        self.assertEqual(len(panel._history_items), 1)
        self.assertEqual(panel.hist_count_lbl.cget("text"), "共 1 条")
        item = list(panel._history_items.values())[0]
        self.assertTrue(item.is_selected())
        self.assertEqual(rv.badge_lbl.cget("text"), "历史记录")
        self.assertEqual(rv.title_lbl.cget("text"), "节奏光剑")
        panel._on_mode_change("stats")
        pump(app, 0.3)
        self.assertTrue(panel.setup_view.winfo_ismapped())

        # 无心率数据时结束：不新增历史并给出提示
        app.toggle_run()  # 停止服务，演示数据源随之中断
        pump(app, 0.4)
        panel.start_selected()
        pump(app, 0.15)
        self.assertTrue(self.ctrl.workout.active)
        panel.stop_active()
        pump(app, 0.3)
        self.assertFalse(self.ctrl.workout.active)
        self.assertEqual(len(self.ctrl.workout.history()), 1)
        self.assertIn("未采集到有效心率", panel.start_hint.cget("text"))

    def test_workout_report_fills_vertical_space(self) -> None:
        app = self.app
        app.geometry("1280x900+0+0")
        pump(app, 0.4)
        app.show_tab("workout")
        pump(app, 0.3)
        panel = app.workout_panel
        panel.start_selected()
        pump(app, 1.2)
        panel.stop_active()
        pump(app, 0.7)
        rv = panel.report_view
        self.assertTrue(rv.content.winfo_ismapped())
        # 宽布局下报告内容撑满视口：底部说明贴近底边，不再留下大块空白
        self.assertAlmostEqual(rv.content.winfo_height(), rv.wrap.winfo_height(), delta=2)
        self.assertGreaterEqual(rv.content.winfo_height(), rv.scroll.canvas.winfo_height() - widgets_mod.sc(20))
        foot_bottom = rv.foot_lbl.winfo_y() + rv.foot_lbl.winfo_height()
        self.assertGreaterEqual(foot_bottom, rv.content.winfo_height() - widgets_mod.sc(10))
        # 多出的纵向空间交给心率曲线区：卡片与画布都明显高于原始最小高度
        self.assertGreater(rv.chart_card.winfo_height(), rv.chart_card.winfo_reqheight() + widgets_mod.sc(20))
        self.assertGreater(rv.chart.winfo_height(), widgets_mod.sc(70))
        # 心率区间卡片：5 行随卡片等高撑满，不再在底部留空白（行高均匀、末行贴住内容区底部）
        rows = rv.zone_rows
        self.assertAlmostEqual(
            rows[-1].winfo_y() + rows[-1].winfo_height(), rv.zbox.winfo_height(), delta=1,
            msg="心率区间最后一行应撑到卡片底部",
        )
        self.assertGreater(rows[0].winfo_height(), widgets_mod.sc(22) + 1, "宽布局下区间行应随卡片拉高")
        heights = [row.winfo_height() for row in rows]
        self.assertLessEqual(max(heights) - min(heights), 1, "5 行区间行高应基本一致")

        # 窗口变窄后左右卡片纵向堆叠、内容超过视口：恢复最小曲线高度并可滚动到底
        app.geometry("1240x860+0+0")
        pump(app, 0.7)
        self.assertTrue(rv._narrow)
        self.assertTrue(rv.scroll.vsb.winfo_ismapped())
        self.assertGreater(rv.scroll.inner.winfo_height(), rv.scroll.canvas.winfo_height())
        self.assertLessEqual(rv.chart.winfo_height(), widgets_mod.sc(64) + 2)
        # 堆叠布局下区间卡片按内容自然高度显示，行高回到最小行高
        self.assertLessEqual(rv.zone_rows[0].winfo_height(), widgets_mod.sc(22) + 1)
        self.assertAlmostEqual(
            rv.zone_rows[-1].winfo_y() + rv.zone_rows[-1].winfo_height(), rv.zbox.winfo_height(), delta=1,
        )
        rv.scroll.canvas.yview_moveto(1.0)
        pump(app, 0.2)
        self.assertGreater(rv.scroll.canvas.yview()[0], 0.0)

    def test_desktop_floating_window_sync_drag_resize_lock(self) -> None:
        from pulsecast.floating import KEY_COLOR, toolbar_rects
        app = self.app
        app.show_tab("receiver")
        pump(app, 0.3)
        hc = app.heart_card
        self.assertFalse(hc.sw_float.get())
        self.assertTrue(hc.sw_topmost.get())
        self.assertIsNone(app.floating_window)
        scale = widgets_mod.UI_SCALE

        # 1) 实时心率栏开关打开桌面悬浮窗
        hc.sw_float._toggle()
        pump(app, 0.8)
        self.assertTrue(self.ctrl.config()["floating"]["enabled"])
        fw = app.floating_window
        self.assertIsNotNone(fw)
        win = fw.win
        self.assertTrue(win.winfo_ismapped())
        self.assertTrue(win.overrideredirect())
        self.assertTrue(bool(win.wm_attributes("-topmost")))
        if sys.platform == "win32":
            from PIL import Image as _PILImage
            self.assertTrue(fw._layered, "Windows 下应使用逐像素 Alpha 分层窗口")
            try:
                transparent_key = str(win.wm_attributes("-transparentcolor")).lower()
            except tk.TclError:
                transparent_key = ""
            self.assertNotEqual(transparent_key, KEY_COLOR.lower(), "分层模式下不应再设置色键透明")
            import ctypes
            hwnd = ctypes.windll.user32.GetAncestor(win.winfo_id(), 2)
            ex = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
            self.assertTrue(ex & 0x00080000, "顶层窗口应具备 WS_EX_LAYERED")
            self.assertIsInstance(fw._photo, _PILImage.Image)
            self.assertEqual(fw._photo.mode, "RGBA")
        self.assertEqual(win.winfo_width(), int(round(360 * scale)))
        self.assertEqual(win.winfo_height(), int(round(176 * scale)))
        self.assertIsNotNone(fw._photo)
        self.assertEqual(fw._display["layout"], self.ctrl.config()["display"]["layout"])

        # 2) 样式同步：显示设置 / 页面编辑器改动后悬浮窗读取同一显示配置
        self.ctrl.update_display({"layout": "solo", "primary": "#22D3EE", "preset": "custom"})
        pump(app, 0.5)
        self.assertEqual(fw._display["layout"], "solo")
        self.assertEqual(fw._display["primary"], "#22D3EE")

        # 3) 悬停显示快捷按钮：模拟真实光标与按键，经输入轮询驱动（不直接调用事件处理函数）
        from pulsecast import floating as floating_mod

        in_state: dict[str, Any] = {"pos": (0, 0), "left": False, "right": False}

        def fake_cursor() -> tuple[int, int]:
            return in_state["pos"]

        def fake_down(vk: int) -> bool:
            if vk == floating_mod._VK_LBUTTON:
                return bool(in_state["left"])
            if vk == floating_mod._VK_RBUTTON:
                return bool(in_state["right"])
            return False

        for patcher in (
            mock.patch.object(floating_mod, "_cursor_px", side_effect=fake_cursor),
            mock.patch.object(floating_mod, "_button_down", side_effect=fake_down),
            mock.patch.object(floating_mod, "_window_covers", side_effect=lambda _h, _x, _y: not in_state.get("covered")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        def point_at(lx: float, ly: float) -> None:
            # 光标坐标 = 悬浮窗当前物理位置 + 逻辑坐标 * 缩放
            gx, gy = fw._geo_px[0], fw._geo_px[1]
            in_state["pos"] = (int(round(gx + lx * scale)), int(round(gy + ly * scale)))

        def click_current() -> None:
            point_at(*current)
            pump(app, 0.18)
            in_state["left"] = True
            pump(app, 0.16)
            in_state["left"] = False
            pump(app, 0.4)

        def drag_by(dx: int, dy: int) -> None:
            in_state["left"] = True
            pump(app, 0.16)
            px, py = in_state["pos"]
            in_state["pos"] = (int(px) + dx, int(py) + dy)
            pump(app, 0.22)
            in_state["left"] = False
            pump(app, 0.4)

        rects = dict(toolbar_rects(*fw._size_logical))
        tx1, ty1, tx2, ty2 = rects["topmost"]
        topmost_pt = ((tx1 + tx2) / 2, (ty1 + ty2) / 2)
        current = (180.0, 100.0)
        point_at(*current)
        pump(app, 0.25)
        self.assertTrue(fw._hover)
        # 被其他窗口遮挡（例如取消置顶后被主窗口盖住）时不响应悬停与点击
        in_state["covered"] = True
        point_at(*topmost_pt)
        pump(app, 0.2)
        self.assertFalse(fw._hover)
        top_before = self.ctrl.config()["floating"]["topmost"]
        click_current()
        self.assertEqual(self.ctrl.config()["floating"]["topmost"], top_before)
        in_state["covered"] = False
        point_at(*topmost_pt)
        pump(app, 0.25)
        self.assertTrue(fw._hover)
        # 光标从画面中部移向右上角按钮（逐点移动）过程中悬停始终保留，按钮可命中
        for step in range(1, 6):
            current = (180.0 + (topmost_pt[0] - 180.0) * step / 5, 100.0 + (topmost_pt[1] - 100.0) * step / 5)
            point_at(*current)
            pump(app, 0.06)
        pump(app, 0.2)
        self.assertTrue(fw._hover, "移到置顶按钮时悬停不应丢失")
        self.assertEqual(fw._hit_test(*topmost_pt), "topmost")
        self.assertEqual(str(fw.canvas.cget("cursor")), "hand2")
        # 点击“置顶”：取消置顶并同步回卡片开关
        click_current()
        self.assertFalse(self.ctrl.config()["floating"]["topmost"])
        self.assertFalse(hc.sw_topmost.get())
        self.assertFalse(bool(win.wm_attributes("-topmost")))
        self.assertTrue(fw._hover)
        # 卡片上的“窗口置顶”开关再次切回置顶
        hc.sw_topmost._toggle()
        pump(app, 0.4)
        self.assertTrue(self.ctrl.config()["floating"]["topmost"])
        self.assertTrue(bool(win.wm_attributes("-topmost")))
        self.assertTrue(fw._fcfg["topmost"])

        # 4) 点击“锁定”后禁止拖动（几何与配置位置均不变）
        rects = dict(toolbar_rects(*fw._size_logical))
        x1, y1, x2, y2 = rects["locked"]
        lock_pt = ((x1 + x2) / 2, (y1 + y2) / 2)
        current = lock_pt
        point_at(*current)
        pump(app, 0.2)
        self.assertEqual(fw._hit_test(*current), "locked")
        click_current()
        self.assertTrue(self.ctrl.config()["floating"]["locked"])
        w_log, h_log = fw._size_logical
        point_at(w_log - 8, h_log - 8)
        pump(app, 0.2)
        self.assertNotEqual(fw._hit_test(w_log - 8, h_log - 8), "grip")
        geo_before = win.winfo_geometry()
        x_before, y_before = self.ctrl.config()["floating"]["x"], self.ctrl.config()["floating"]["y"]
        current = (100.0, 80.0)
        point_at(*current)
        pump(app, 0.2)
        drag_by(int(70 * scale), int(45 * scale))
        pump(app, 0.35)
        self.assertEqual(win.winfo_geometry(), geo_before)
        self.assertEqual((self.ctrl.config()["floating"]["x"], self.ctrl.config()["floating"]["y"]), (x_before, y_before))

        # 5) 再次点击“锁定”解锁后，光标在画面上按下拖动可移动窗口，位置写入配置
        current = lock_pt
        point_at(*current)
        pump(app, 0.2)
        self.assertEqual(fw._hit_test(*current), "locked")
        click_current()
        self.assertFalse(self.ctrl.config()["floating"]["locked"])
        rx0, ry0 = win.winfo_rootx(), win.winfo_rooty()
        dx, dy = int(120 * scale), int(80 * scale)
        current = (100.0, 80.0)
        point_at(*current)
        pump(app, 0.2)
        self.assertEqual(str(fw.canvas.cget("cursor")), "fleur")
        drag_by(dx, dy)
        pump(app, 0.55)
        fl = self.ctrl.config()["floating"]
        self.assertIsNotNone(fl["x"])
        self.assertIsNotNone(fl["y"])
        self.assertAlmostEqual(win.winfo_rootx() - rx0, dx, delta=int(3 * scale) + 1)
        self.assertAlmostEqual(win.winfo_rooty() - ry0, dy, delta=int(3 * scale) + 1)

        # 6) 拖右下角手柄缩放，尺寸写入配置；恢复默认大小
        w_log, h_log = fw._size_logical
        extent = (w_log - 8.0, h_log - 8.0)
        point_at(*extent)
        pump(app, 0.2)
        self.assertEqual(fw._hit_test(*extent), "grip", "右下角应可命中缩放手柄")
        self.assertEqual(str(fw.canvas.cget("cursor")), "size_nw_se")
        rdx, rdy = int(100 * scale), int(50 * scale)
        drag_by(rdx, rdy)
        pump(app, 0.55)
        fl = self.ctrl.config()["floating"]
        self.assertAlmostEqual(fl["width"], 460, delta=2)
        self.assertAlmostEqual(fl["height"], 226, delta=2)
        self.assertAlmostEqual(win.winfo_width(), 460 * scale, delta=3)
        app.reset_floating_size()
        pump(app, 0.5)
        fl = self.ctrl.config()["floating"]
        self.assertEqual((fl["width"], fl["height"]), (360, 176))
        self.assertAlmostEqual(win.winfo_width(), 360 * scale, delta=3)

        # 6b) 多显示器：虚拟桌面包含其他屏幕（副屏可在主屏左侧，坐标为负），可拖到副屏并持久化
        self.ctrl.update_floating({"x": 200, "y": 200})
        pump(app, 0.5)
        with mock.patch.object(floating_mod, "_virtual_screen_px", return_value=(-1920, 0, 4480, 1440)):
            # 位置钳制以整个虚拟桌面为范围：允许负坐标，仍保留 48 逻辑像素可见
            self.assertEqual(fw._clamp_pos(-1500.0, 300.0, 360.0, 176.0), (-1500.0, 300.0))
            self.assertEqual(fw._clamp_pos(-9999.0, 300.0, 360.0, 176.0), (-1920.0 - 360.0 + 48.0, 300.0))
            self.assertEqual(fw._clamp_pos(9999.0, 300.0, 360.0, 176.0), (-1920.0 + 4480.0 - 48.0, 300.0))
            # 拖拽路径：按住画面拖到左侧副屏（负坐标），位置写入配置
            current = (180.0, 100.0)
            point_at(*current)
            pump(app, 0.2)
            drag_by(-1400, 40)
            pump(app, 0.5)
            self.assertLess(win.winfo_rootx(), 0, "悬浮窗应能拖到副屏（负坐标）")
            self.assertAlmostEqual(fw._geo_px[0] / scale, 200 - 1400, delta=3)
            self.assertAlmostEqual(fw._geo_px[1] / scale, 200 + 40, delta=3)
            fl = self.ctrl.config()["floating"]
            self.assertAlmostEqual(fl["x"], 200 - 1400, delta=3)
            self.assertAlmostEqual(fl["y"], 200 + 40, delta=3)
            self.assertAlmostEqual(ConfigManager(self.cfg_path).get_floating()["x"], 200 - 1400, delta=3)
            # 副屏上悬停仍正常（工具栏按钮位置按窗口实际位置计算）
            current = (180.0, 100.0)
            point_at(*current)
            pump(app, 0.25)
            self.assertTrue(fw._hover)
            # 极端拖拽：不超出虚拟桌面（至少保留 48 逻辑像素可见）
            drag_by(-6000, 0)
            pump(app, 0.45)
            self.assertAlmostEqual(fw._geo_px[0] / scale, -1920.0 - 360.0 + 48.0, delta=3)
            # “恢复默认大小”保留副屏位置，不拉回主屏
            self.ctrl.update_floating({"x": -1200, "y": 120})
            pump(app, 0.5)
            app.reset_floating_size()
            pump(app, 0.5)
            fl = self.ctrl.config()["floating"]
            self.assertEqual((fl["x"], fl["y"]), (-1200, 120))
            # 恢复主屏位置，便于后续隐藏 / 重新显示校验
            self.ctrl.update_floating({"x": 200, "y": 200})
            pump(app, 0.5)
        # 光标移出窗口后悬停结束（工具栏与手柄隐藏）
        in_state["pos"] = (5, 5)
        pump(app, 0.25)
        self.assertFalse(fw._hover)
        fl = self.ctrl.config()["floating"]

        # 7) 隐藏与重新显示：保留尺寸和位置
        hc.sw_float._toggle()
        pump(app, 0.45)
        self.assertFalse(self.ctrl.config()["floating"]["enabled"])
        self.assertFalse(win.winfo_ismapped())
        self.assertFalse(hc.sw_float.get())
        app.set_floating_option("enabled", True)
        pump(app, 0.6)
        self.assertTrue(win.winfo_ismapped())
        self.assertTrue(hc.sw_float.get())
        self.assertEqual(self.ctrl.config()["floating"]["x"], fl["x"])
        self.assertEqual(self.ctrl.config()["floating"]["y"], fl["y"])

    def test_theme_cycle_light_dark_system(self) -> None:
        app = self.app
        dark_bg = widgets_mod.PALETTES["dark"]["BG"]
        light_bg = widgets_mod.PALETTES["light"]["BG"]
        light_log_bg = widgets_mod.PALETTES["light"]["LOG_BG"]
        self.assertEqual(app._theme_mode, "dark")
        self.assertEqual(app._theme_effective, "dark")
        self.assertEqual(widgets_mod.CURRENT_THEME, "dark")
        self.assertEqual(app.btn_theme._text, "主题：深色")
        self.assertEqual(app.cget("bg").lower(), dark_bg.lower())

        # 深色 -> 亮色：调色板、按钮文字、配置与日志同步，界面重建后仍停留在原页签
        app.show_tab("workout")
        pump(app, 0.25)
        self.assertTrue(app.workout_panel.winfo_ismapped())
        app.cycle_theme()
        pump(app, 0.5)
        self.assertEqual(app._theme_mode, "light")
        self.assertEqual(app._theme_effective, "light")
        self.assertEqual(widgets_mod.CURRENT_THEME, "light")
        self.assertEqual(widgets_mod.BG, light_bg)
        self.assertEqual(app.btn_theme._text, "主题：亮色")
        self.assertEqual(app.cget("bg").lower(), light_bg.lower())
        self.assertEqual(app.log_panel.text.cget("bg").lower(), light_log_bg.lower())
        self.assertEqual(self.ctrl.config()["appearance"]["theme"], "light")
        self.assertEqual(ConfigManager(self.cfg_path).get_appearance()["theme"], "light")
        self.assertEqual(app._tab, "workout")
        self.assertTrue(app.workout_panel.winfo_ismapped())
        # 重建后的控件仍可用：日志已回填、按钮已同步
        self.assertTrue(app.log_panel.get_text())
        self.assertEqual(app.log_panel.btn_live_log._text, "实时心率日志：关")
        self.assertTrue(app.workout_panel.btn_profile.winfo_exists())
        self.assertEqual(app.btn_live._text, "隐藏实时心率")
        msgs = [item["message"] for item in self.ctrl.state.get_logs()]
        self.assertTrue(any(m == "界面主题已切换为：亮色" for m in msgs), msgs)

        # 亮色 -> 跟随系统：按系统当前主题决定实际配色
        app.cycle_theme()
        pump(app, 0.5)
        expected = "light" if gui_mod._system_prefers_light() else "dark"
        self.assertEqual(app._theme_mode, "system")
        self.assertEqual(app._theme_effective, expected)
        self.assertEqual(widgets_mod.CURRENT_THEME, expected)
        self.assertEqual(app.btn_theme._text, "主题：跟随系统")
        self.assertEqual(ConfigManager(self.cfg_path).get_appearance()["theme"], "system")

        # 跟随系统：模拟系统主题变化后自动切换配色（不重建丢页签）
        flipped = "dark" if expected == "light" else "light"
        with mock.patch.object(gui_mod, "_system_prefers_light", return_value=(flipped == "light")):
            app._last_theme_check = 0.0
            pump(app, 0.4)
        self.assertEqual(app._theme_effective, flipped)
        self.assertEqual(widgets_mod.CURRENT_THEME, flipped)
        self.assertEqual(app.cget("bg").lower(), widgets_mod.PALETTES[flipped]["BG"].lower())
        self.assertEqual(app._tab, "workout")
        # 恢复真实系统主题检测
        app._last_theme_check = 0.0
        pump(app, 0.4)
        self.assertEqual(app._theme_effective, expected)
        self.assertEqual(widgets_mod.CURRENT_THEME, expected)

        # 跟随系统 -> 深色：回到默认深色主题
        app.cycle_theme()
        pump(app, 0.5)
        self.assertEqual(app._theme_mode, "dark")
        self.assertEqual(app._theme_effective, "dark")
        self.assertEqual(widgets_mod.CURRENT_THEME, "dark")
        self.assertEqual(app.btn_theme._text, "主题：深色")
        self.assertEqual(app.cget("bg").lower(), dark_bg.lower())
        self.assertEqual(ConfigManager(self.cfg_path).get_appearance()["theme"], "dark")

    def test_live_log_toggle_button_in_log_panel(self) -> None:
        app = self.app
        panel = app.log_panel
        self.assertEqual(panel.btn_live_log._text, "实时心率日志：关")
        self.assertFalse(self.ctrl.state.log_live_hr)
        self.assertFalse(self.ctrl.config()["logging"]["live_hr"])
        # 默认关闭：演示数据持续到达，但日志面板只保留关键事件，不写入逐条实时心率
        pump(app, 1.5)
        self.assertIn("已收到首个心率数据", panel.get_text())
        self.assertNotIn("实时接收到心率数据", panel.get_text())

        # 点击日志面板内的按钮开启
        panel._toggle_live_log()
        pump(app, 0.15)
        self.assertEqual(panel.btn_live_log._text, "实时心率日志：开")
        self.assertTrue(self.ctrl.state.log_live_hr)
        self.assertTrue(self.ctrl.config()["logging"]["live_hr"])
        deadline = time.time() + 4.0
        while time.time() < deadline and "实时接收到心率数据" not in panel.get_text():
            pump(app, 0.1)
        self.assertIn("实时接收到心率数据", panel.get_text())
        self.assertIn("实时心率日志已开启", panel.get_text())

        # 再次点击关闭：配置与状态同步关闭，之后不再追加逐条实时心率
        app.toggle_live_hr_log()
        pump(app, 0.3)
        self.assertEqual(panel.btn_live_log._text, "实时心率日志：关")
        self.assertFalse(self.ctrl.state.log_live_hr)
        self.assertFalse(self.ctrl.config()["logging"]["live_hr"])
        count = len([i for i in self.ctrl.state.get_logs() if i["message"].startswith("实时接收到心率数据")])
        time.sleep(1.3)
        pump(app, 0.25)
        after = len([i for i in self.ctrl.state.get_logs() if i["message"].startswith("实时接收到心率数据")])
        self.assertEqual(after, count)
        self.assertIn("实时心率日志已关闭", panel.get_text())
        # 关键事件日志不受开关影响
        self.assertIn("已收到首个心率数据", panel.get_text())

    def test_workout_profile_dialog_and_label(self) -> None:
        app = self.app
        app.show_tab("workout")
        pump(app, 0.35)
        panel = app.workout_panel
        self.assertTrue(panel.btn_profile.winfo_ismapped())
        self.assertEqual(panel.profile_lbl.cget("text"), "个人参数：170 cm · 65 kg · 30 岁 · 静息 60 BPM")

        dialog = panel.open_profile_dialog()
        self.assertIsNotNone(dialog)
        pump(app, 0.2)
        self.assertTrue(dialog.winfo_exists())
        self.assertEqual(dialog.preview_lbl.cget("text"), "最大心率 190 BPM · BMI 22.5（正常）")
        # 对话框已打开时再次点击只复用同一窗口
        self.assertIs(panel.open_profile_dialog(), dialog)

        # 非法身高：预览提示无效，保存被拦截并显示原因，配置不变
        dialog._vars["height_cm"].set("300")
        pump(app, 0.1)
        self.assertIn("请填写有效", dialog.preview_lbl.cget("text"))
        dialog._save()
        pump(app, 0.1)
        self.assertIn("身高需在 120–230 cm 之间", dialog.error_lbl.cget("text"))
        self.assertTrue(dialog.winfo_exists())
        self.assertEqual(self.ctrl.config()["workout"]["profile"]["height_cm"], 170)

        # 空值拦截
        dialog._vars["weight_kg"].set("")
        dialog._save()
        self.assertIn("请填写体重", dialog.error_lbl.cget("text"))

        # 合法参数：实时预览（最大心率、BMI 与分类），保存后落盘、刷新标签并关闭窗口
        dialog._vars["height_cm"].set("180")
        dialog._vars["weight_kg"].set("81")
        dialog._vars["age"].set("20")
        dialog._vars["rest_hr"].set("55")
        pump(app, 0.15)
        self.assertEqual(dialog.preview_lbl.cget("text"), "最大心率 200 BPM · BMI 25.0（超重）")
        dialog._save()
        pump(app, 0.4)
        self.assertFalse(bool(panel.profile_dialog.winfo_exists()))
        self.assertEqual(
            self.ctrl.workout.profile, {"age": 20, "height_cm": 180, "weight_kg": 81.0, "rest_hr": 55}
        )
        self.assertEqual(self.ctrl.workout.limits["hrmax"], 200)
        self.assertEqual(ConfigManager(self.cfg_path).get_workout()["profile"]["height_cm"], 180)
        self.assertEqual(panel.profile_lbl.cget("text"), "个人参数：180 cm · 81 kg · 20 岁 · 静息 55 BPM")
        self.assertIn("已保存个人参数：180 cm · 81 kg · 20 岁 · 静息 55 BPM", panel.start_hint.cget("text"))
        self.assertIn("个人参数已更新", app.log_panel.get_text())

        # 关闭后再次打开读取已保存的新值
        dialog2 = panel.open_profile_dialog()
        self.assertIsNotNone(dialog2)
        self.assertIsNot(dialog2, dialog)
        pump(app, 0.15)
        self.assertEqual(dialog2._raw_values(), {"height_cm": "180", "weight_kg": "81", "age": "20", "rest_hr": "55"})
        dialog2._cancel()
        pump(app, 0.1)

    def test_support_author_button_and_dialog(self) -> None:
        app = self.app
        pump(app, 0.25)
        # 顶栏“支持作者”按钮位于主题切换按钮左侧，样式一致
        self.assertEqual(app.btn_support._text, "支持作者")
        self.assertEqual(app.btn_support._kind, app.btn_theme._kind)
        self.assertLess(app.btn_support.winfo_x(), app.btn_theme.winfo_x())
        self.assertEqual(app.btn_support.winfo_y(), app.btn_theme.winfo_y())
        self.assertTrue(app.btn_support.winfo_ismapped())
        self.assertTrue(app.btn_theme.winfo_ismapped())
        # 收款码资源存在
        self.assertTrue(gui_mod.SUPPORT_QR_PATH.endswith(os.path.join("assets", "wechat_pay.png")))
        self.assertTrue(os.path.isfile(gui_mod.SUPPORT_QR_PATH))

        # 触发按钮命令打开弹窗
        app.btn_support._command()
        pump(app, 0.3)
        dialog = app.support_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.winfo_exists())
        self.assertIsInstance(dialog, gui_mod.SupportDialog)
        self.assertEqual(dialog.title_lbl.cget("text"), "支持作者")
        self.assertEqual(
            dialog.body_lbl.cget("text"),
            "这个软件完全免费，如果它帮助到了你，欢迎使用微信扫码支持作者，金额随意。",
        )
        self.assertEqual(dialog.caption_lbl.cget("text"), "微信收款码-打开微信「扫一扫」")
        self.assertIsNotNone(dialog._qr_image)
        self.assertEqual((dialog._qr_image.width(), dialog._qr_image.height()), (300, 300))
        self.assertTrue(bool(dialog.qr_label.cget("image")))
        self.assertEqual(dialog.btn_close._text, "关闭")
        # 布局顺序：标题 → 正文 → 收款码 → 说明文字
        self.assertLess(dialog.title_lbl.winfo_rooty(), dialog.body_lbl.winfo_rooty())
        self.assertLess(dialog.body_lbl.winfo_rooty(), dialog.qr_label.winfo_rooty())
        self.assertLess(dialog.qr_label.winfo_rooty(), dialog.caption_lbl.winfo_rooty())
        self.assertLess(dialog.caption_lbl.winfo_rooty(), dialog.btn_close.winfo_rooty())

        # 已打开时再次点击复用同一弹窗
        same = app.open_support_dialog()
        self.assertIs(same, dialog)
        dialog._close()
        pump(app, 0.2)
        self.assertFalse(bool(dialog.winfo_exists()))
        self.assertTrue(dialog._closed)

        # 关闭后可以重新打开新弹窗
        dialog2 = app.open_support_dialog()
        pump(app, 0.25)
        self.assertIsNot(dialog2, dialog)
        self.assertTrue(dialog2.winfo_exists())
        self.assertIsNotNone(dialog2._qr_image)
        dialog2._close()
        pump(app, 0.15)
        self.assertFalse(bool(dialog2.winfo_exists()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
