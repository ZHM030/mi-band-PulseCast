"""PulseCast 后端自动化测试（配置、状态、解析、HTTP/SSE/兼容接口、生命周期）。

运行方式（Python 3.11）：
    python -m unittest tests.test_pulsecast -v
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from pulsecast import paths as paths_mod
from pulsecast import widgets as widgets_mod
from pulsecast.chart import gap_limit, smooth_path, smooth_steps, split_segments
from pulsecast.config import (
    APP_DEFAULTS,
    FLOATING_DEFAULTS,
    ConfigManager,
    normalize_mac,
    validate_floating,
    validate_receiver,
    validate_server,
)
from pulsecast.controller import PulseController
from pulsecast.receiver import (
    BleReceiver,
    has_hrs_service,
    parse_heart_rate,
    parse_heart_rate_measurement,
)
from pulsecast.state import AppState, HISTORY_WINDOW
from pulsecast.themes import DISPLAY_DEFAULTS, PRESETS, apply_preset, normalize_display
from pulsecast.workout import (
    DEFAULT_PROFILE,
    GROUP_MAP,
    PROFILE_LABELS,
    WORKOUT_GROUPS,
    WORKOUT_PRESETS,
    ZONES,
    NullHeartRateSource,
    WorkoutManager,
    bmi_category,
    format_duration,
    get_preset,
    preset_public,
    profile_limits,
    validate_profile,
    zone_bounds,
    zone_index,
    zone_ranges,
)

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def http_get(url: str, timeout: float = 3.0) -> tuple[int, bytes, dict[str, str]]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def http_json(url: str, method: str = "GET", payload: dict | None = None, timeout: float = 3.0) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"raw": raw}
        return exc.code, body


class PathTests(unittest.TestCase):
    def test_source_mode_paths(self) -> None:
        self.assertFalse(paths_mod.is_frozen())
        self.assertEqual(paths_mod.data_dir(), ROOT)
        self.assertEqual(paths_mod.resource_dir(), ROOT)
        self.assertTrue((paths_mod.resource_dir() / "web" / "index.html").is_file())
        self.assertTrue((paths_mod.resource_dir() / "pulsecast" / "assets" / "wechat_pay.png").is_file())
        self.assertTrue((paths_mod.resource_dir() / "pulsecast" / "assets" / "pulsecast.ico").is_file())

    def test_frozen_paths(self) -> None:
        exe = str(ROOT / "dist" / "PulseCast" / "PulseCast.exe")
        internal = str(ROOT / "dist" / "PulseCast" / "_internal")
        with mock.patch.object(paths_mod.sys, "frozen", True, create=True), \
             mock.patch.object(paths_mod.sys, "executable", exe), \
             mock.patch.object(paths_mod.sys, "_MEIPASS", internal, create=True):
            self.assertTrue(paths_mod.is_frozen())
            # 数据（配置/历史）在 exe 同目录，可作为便携数据；资源在 _internal 解包目录
            self.assertEqual(paths_mod.data_dir(), Path(exe).parent)
            self.assertEqual(paths_mod.resource_dir(), Path(internal))
        # 打包环境缺少 _MEIPASS 时，资源目录回退到 exe 所在目录
        with mock.patch.object(paths_mod.sys, "frozen", True, create=True), \
             mock.patch.object(paths_mod.sys, "executable", exe), \
             mock.patch.object(paths_mod.sys, "_MEIPASS", None, create=True):
            self.assertEqual(paths_mod.resource_dir(), Path(exe).parent)
        # 退出模拟环境后恢复源码路径
        self.assertFalse(paths_mod.is_frozen())
        self.assertEqual(paths_mod.resource_dir(), ROOT)


class ConfigTests(unittest.TestCase):
    def test_normalize_mac(self) -> None:
        self.assertEqual(normalize_mac(""), "")
        self.assertEqual(normalize_mac(None), "")
        self.assertEqual(normalize_mac("aa-bb-cc-dd-ee-ff"), "AA:BB:CC:DD:EE:FF")
        self.assertEqual(normalize_mac("AABBCCDDEEFF"), "AA:BB:CC:DD:EE:FF")
        self.assertIsNone(normalize_mac("not-a-mac"))
        self.assertIsNone(normalize_mac("AA:BB:CC"))

    def test_validate_receiver(self) -> None:
        # 未开启手环运动模式时约 20 秒才上报一次，默认超时 30 秒，可调范围 5–60 秒
        self.assertEqual(APP_DEFAULTS["receiver"]["stale_seconds"], 30)
        base = {"mac": "", "demo_mode": False, "stale_seconds": 30}
        self.assertEqual(validate_receiver({"mac": "aa:bb:cc:dd:ee:ff"}, base)["mac"], "AA:BB:CC:DD:EE:FF")
        self.assertEqual(validate_receiver({"stale_seconds": 1}, base)["stale_seconds"], 5)
        self.assertEqual(validate_receiver({"stale_seconds": 999}, base)["stale_seconds"], 60)
        self.assertEqual(validate_receiver({"stale_seconds": 60}, base)["stale_seconds"], 60)
        self.assertEqual(validate_receiver({}, base)["stale_seconds"], 30)
        with self.assertRaises(ValueError):
            validate_receiver({"mac": "bad-mac"}, base)

    def test_validate_server(self) -> None:
        base = {"host": "127.0.0.1", "port": 3030, "feed_enabled": True, "feed_port": 2548}
        self.assertEqual(validate_server({"port": 3100, "feed_port": 2600}, base)["port"], 3100)
        with self.assertRaises(ValueError):
            validate_server({"port": 80}, base)
        with self.assertRaises(ValueError):
            validate_server({"feed_port": 70000}, base)

    def test_config_roundtrip_and_preset_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.json"
            cm = ConfigManager(path)
            self.assertTrue(path.exists())
            self.assertEqual(cm.get_display()["preset"], "crimson")

            d = cm.update_display(apply_preset(cm.get_display(), "aurora"))
            self.assertEqual(d["preset"], "aurora")
            self.assertEqual(d["primary"], PRESETS["aurora"]["primary"])

            # 只改一个颜色后，预设应变为 custom
            d = cm.update_display({"primary": "#123456"})
            self.assertEqual(d["primary"], "#123456")
            self.assertEqual(d["preset"], "custom")
            self.assertEqual(d["secondary"], PRESETS["aurora"]["secondary"])

            # 非法字段被忽略，非法数值回落默认
            d = cm.update_display({"unknown": 1, "fontScale": "oops", "glow": 999})
            self.assertNotIn("unknown", d)
            self.assertEqual(d["fontScale"], DISPLAY_DEFAULTS["fontScale"])
            self.assertEqual(d["glow"], 100)

            # 重新加载后保持一致
            cm2 = ConfigManager(path)
            self.assertEqual(cm2.get_display()["primary"], "#123456")
            self.assertEqual(cm2.get_display()["preset"], "custom")

            # 恢复默认
            d = cm2.reset_display()
            self.assertEqual(d, DISPLAY_DEFAULTS)

    def test_floating_config_defaults_validation_and_persistence(self) -> None:
        # 悬浮窗默认关闭、默认置顶、未锁定、360×176、位置自动
        self.assertEqual(APP_DEFAULTS["floating"], FLOATING_DEFAULTS)
        self.assertEqual(FLOATING_DEFAULTS, {
            "enabled": False, "topmost": True, "locked": False,
            "width": 360, "height": 176, "x": None, "y": None,
        })
        base = dict(FLOATING_DEFAULTS)
        # 尺寸越界会被夹到 160×80 – 1280×900；布尔化开关
        out = validate_floating({"enabled": 1, "topmost": 0, "locked": "yes", "width": 10, "height": 99999}, base)
        self.assertEqual((out["width"], out["height"]), (160, 900))
        self.assertTrue(out["enabled"])
        self.assertFalse(out["topmost"])
        self.assertTrue(out["locked"])
        # 非法尺寸/坐标被忽略（保留原值），非法布尔字符串外的合法数字可用；x/y 允许 None 清除
        out = validate_floating({"width": "bad", "height": True, "x": "abc", "y": 88.6}, base)
        self.assertEqual((out["width"], out["height"]), (360, 176))
        self.assertIsNone(out["x"])
        self.assertEqual(out["y"], 89)
        self.assertEqual(validate_floating({"x": 120, "y": 40}, base)["x"], 120)
        self.assertEqual(validate_floating({"x": 120}, base)["y"], None)
        self.assertIsNone(validate_floating({"x": None, "y": ""}, base)["x"])
        self.assertIsNone(validate_floating({"x": None, "y": ""}, base)["y"])

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.json"
            cm = ConfigManager(path)
            self.assertEqual(cm.get_floating(), FLOATING_DEFAULTS)
            saved = cm.update_floating({"enabled": True, "topmost": False, "width": 420, "height": 210, "x": 100, "y": 60})
            self.assertEqual(saved, {
                "enabled": True, "topmost": False, "locked": False,
                "width": 420, "height": 210, "x": 100, "y": 60,
            })
            saved = cm.update_floating({"locked": True, "width": 150, "unknown": 1})
            self.assertEqual(saved["locked"], True)
            self.assertEqual(saved["width"], 160)
            self.assertEqual(saved["x"], 100)
            # 重新加载后保持一致
            cm2 = ConfigManager(path)
            self.assertEqual(cm2.get_floating(), saved)
            # 损坏/缺失 floating 字段时按默认补齐
            path.write_text(json.dumps({"floating": {"width": "x", "enabled": "no"}}), encoding="utf-8")
            cm3 = ConfigManager(path)
            fl = cm3.get_floating()
            self.assertEqual((fl["width"], fl["height"]), (360, 176))
            self.assertTrue(fl["enabled"])

    def test_virtual_screen_bounds_support_multimonitor(self) -> None:
        import sys
        from pulsecast import floating as floating_mod
        if sys.platform != "win32":
            self.skipTest("仅 Windows 使用 GetSystemMetrics 计算虚拟桌面范围")
        # 双屏：主屏 2560×1440 在 (0,0)，副屏 1920×1080 在左侧 (-1920,0)
        metrics = {76: -1920, 77: 0, 78: 4480, 79: 1440}
        with mock.patch.object(floating_mod, "_user32") as fake_user32:
            fake_user32.GetSystemMetrics.side_effect = lambda idx: metrics[idx]
            self.assertEqual(floating_mod._virtual_screen_px(), (-1920, 0, 4480, 1440))
            vx, vy, vw, vh = floating_mod.virtual_screen_logical()
            self.assertEqual(
                (vx, vy, vw, vh),
                (-1920.0 / floating_mod.UI_SCALE, 0.0,
                 4480.0 / floating_mod.UI_SCALE, 1440.0 / floating_mod.UI_SCALE),
            )
            # 取不到虚拟桌面指标时退回 1920×1080，不抛异常
            fake_user32.GetSystemMetrics.side_effect = lambda idx: 0
            self.assertIsNone(floating_mod._virtual_screen_px())
            self.assertEqual(
                floating_mod.virtual_screen_logical(),
                (0.0, 0.0, 1920.0 / floating_mod.UI_SCALE, 1080.0 / floating_mod.UI_SCALE),
            )
        # 真实环境中虚拟桌面至少覆盖主屏宽度
        vx, vy, vw, vh = floating_mod.virtual_screen_logical()
        self.assertGreaterEqual(vw * floating_mod.UI_SCALE, 800)
        self.assertGreaterEqual(vh * floating_mod.UI_SCALE, 600)
        self.assertLessEqual(vx, 0.0)
        self.assertLessEqual(vy, 0.0)

    def test_floating_renderer_all_layouts_and_hover_chrome(self) -> None:
        from pulsecast.floating import render_floating
        now = time.time()
        hist = [[now - 45 + i, 72 + int(8 * ((i % 11) - 5) / 5.0)] for i in range(46)]
        snap = {
            "bpm": 78, "live": True, "demo": False, "stale": False,
            "receiver": {"state": "receiving"}, "serverTime": now,
            "historyWindow": 60, "staleSeconds": 30, "history": hist,
        }
        for layout in ("glass", "overlay", "minimal", "solo", "ring", "ecg"):
            disp = apply_preset(DISPLAY_DEFAULTS, "aurora")
            disp["layout"] = layout
            img = render_floating(disp, snap, 360, 176, now=now)
            self.assertEqual(img.size, (360, 176))
            self.assertEqual(img.mode, "RGBA")
            # 透明区域是真正的零 Alpha（逐像素透明），不再使用色键底色
            self.assertEqual(img.getpixel((0, 0))[3], 0)
            alpha = img.getchannel("A")
            self.assertIsNotNone(alpha.getbbox())
            # 存在半透明边缘像素（抗锯齿 / 柔和阴影），并非二值抠图
            vals = set(alpha.getdata())
            self.assertTrue(any(0 < v < 255 for v in vals), layout)
            # 空数据 / 隐藏实时心率 / 离线状态也可正常渲染
            for bad_snap in ({}, {"bpm": None, "live": False, "receiver": {"state": "stopped"}}):
                img2 = render_floating(disp, bad_snap, 360, 176, now=now)
                self.assertEqual(img2.size, (360, 176))
                self.assertEqual(img2.mode, "RGBA")
            hidden = dict(disp, showData=False)
            self.assertEqual(render_floating(hidden, snap, 360, 176, now=now).size, (360, 176))

        disp = apply_preset(DISPLAY_DEFAULTS, "crimson")
        base = render_floating(disp, snap, 360, 176, hover=False, now=now)
        hovered = render_floating(disp, snap, 360, 176, hover=True, locked=False, topmost=True, now=now)
        hovered_locked = render_floating(disp, snap, 360, 176, hover=True, locked=True, topmost=True, now=now)

        def diff(a, b, box):
            x1, y1, x2, y2 = box
            return sum(1 for y in range(y1, y2) for x in range(x1, x2) if a.getpixel((x, y)) != b.getpixel((x, y)))

        # 悬停后右上角出现“置顶 / 锁定”工具栏
        self.assertGreater(diff(base, hovered, (245, 4, 354, 34)), 500)
        # 未锁定时右下角出现缩放手柄；锁定后手柄消失
        self.assertGreater(diff(hovered, hovered_locked, (334, 152, 359, 175)), 12)

    def test_floating_rgba_antialias_and_meta_layout_alignment(self) -> None:
        from pulsecast.floating import _Art, _meta_layout
        # 圆角矩形边缘：预乘缩放 + 反预乘后应为带前景色的半透明像素，无黑边 / 锯齿
        art = _Art(64, 40)
        layer = art.new_layer()
        art.rounded(layer, (8, 8, 56, 32), 8, fill=(255, 70, 96), alpha=1.0)
        art.composite(layer)
        img = art.finalize()
        self.assertEqual(img.mode, "RGBA")
        self.assertEqual(img.size, (64, 40))
        self.assertEqual(img.getpixel((0, 0))[3], 0)
        self.assertEqual(img.getpixel((32, 20)), (255, 70, 96, 255))
        partials = []
        for y in range(img.height):
            for x in range(img.width):
                r, g, b, a = img.getpixel((x, y))
                if 10 <= a <= 245:
                    partials.append((r, g, b, a))
        self.assertGreater(len(partials), 20, "圆角边缘应有抗锯齿的半透明过渡")
        self.assertTrue(all(r > 200 and b < 140 for r, g, b, a in partials), partials[:8])

        # 元信息行：胶囊背景必须排在状态文字之后，文字位于胶囊正中，不再压到状态文字上
        m = _meta_layout(100, 50, 40, 20, scale=1.0, align="l", zone_text_h=10)
        status_end = 100 + 2 * 3.1 + 4.2 + 40
        self.assertAlmostEqual(m["status_x"] + 40, status_end)
        self.assertGreater(m["zone_rect"][0], status_end, "胶囊不能左移压到状态文字")
        self.assertAlmostEqual(m["sep_x"], status_end + 7.5)
        pill_cx = (m["zone_rect"][0] + m["zone_rect"][2]) / 2.0
        self.assertAlmostEqual(pill_cx, m["zone_text_x"] + 10.0, places=5)
        self.assertAlmostEqual((m["zone_rect"][1] + m["zone_rect"][3]) / 2.0, 50.0, places=5)

    def test_normalize_display(self) -> None:
        d = normalize_display({
            "preset": "nope", "layout": "nope", "primary": "zzz", "gradientAngle": -5,
            "backgroundMode": "weird", "fontFamily": "weird", "backgroundOpacity": 0,
            "borderGlow": False, "gradient": "yes",
        })
        self.assertEqual(d["preset"], DISPLAY_DEFAULTS["preset"])
        self.assertEqual(d["layout"], DISPLAY_DEFAULTS["layout"])
        self.assertEqual(d["primary"], DISPLAY_DEFAULTS["primary"])
        self.assertEqual(d["gradientAngle"], 0)
        self.assertEqual(d["backgroundMode"], DISPLAY_DEFAULTS["backgroundMode"])
        self.assertEqual(d["fontFamily"], DISPLAY_DEFAULTS["fontFamily"])
        self.assertEqual(d["backgroundOpacity"], 0)
        self.assertFalse(d["borderGlow"])
        # 新增“纯数字”版式可被配置规范化接受
        self.assertEqual(normalize_display({"layout": "solo"})["layout"], "solo")
        self.assertTrue(d["gradient"])
        # “实时心率数据”总开关默认展示，可关闭并保持
        self.assertTrue(DISPLAY_DEFAULTS["showData"])
        self.assertTrue(d["showData"])
        self.assertFalse(normalize_display({"showData": False}, d)["showData"])
        self.assertTrue(normalize_display({"showData": "no"}, d)["showData"])

    def test_config_recovers_from_corrupt_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.json"
            path.write_text("{broken json", encoding="utf-8")
            cm = ConfigManager(path)
            self.assertEqual(cm.get_display(), DISPLAY_DEFAULTS)
            self.assertEqual(cm.get()["server"]["port"], 3030)
            # 旧配置缺少新字段时，按默认值补齐
            self.assertEqual(cm.get()["appearance"], {"theme": "dark"})
            self.assertEqual(cm.get()["logging"], {"live_hr": False})
            self.assertEqual(cm.get()["workout"]["profile"], DEFAULT_PROFILE)

    def test_appearance_logging_and_profile_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cfg.json"
            cm = ConfigManager(path)
            self.assertEqual(cm.get()["appearance"], {"theme": "dark"})
            self.assertEqual(cm.get()["logging"], {"live_hr": False})
            self.assertEqual(cm.get()["workout"]["profile"], DEFAULT_PROFILE)
            self.assertEqual(cm.get()["workout"]["profile"], {"age": 30, "height_cm": 170, "weight_kg": 65, "rest_hr": 60})

            # 界面主题：dark / light / system 才合法，非法值抛错且不改动
            self.assertEqual(cm.update_appearance("light")["theme"], "light")
            self.assertEqual(cm.update_appearance("system")["theme"], "system")
            with self.assertRaises(ValueError):
                cm.update_appearance("neon")
            self.assertEqual(cm.get_appearance()["theme"], "system")

            # 实时心率日志开关（默认关闭）
            self.assertTrue(cm.update_logging({"live_hr": True})["live_hr"])
            self.assertTrue(cm.update_logging({})["live_hr"])
            self.assertFalse(cm.update_logging({"live_hr": 0})["live_hr"])

            # 个人参数：校验范围与类型，合法值落盘
            saved = cm.update_workout_profile({"height_cm": 178, "weight_kg": 72.5, "age": 28, "rest_hr": 58})["profile"]
            self.assertEqual(saved, {"age": 28, "height_cm": 178, "weight_kg": 72.5, "rest_hr": 58})
            for bad in ({"age": 5}, {"height_cm": 260}, {"weight_kg": 10}, {"rest_hr": 120},
                        {"age": "abc"}, {"height_cm": True}, {"weight_kg": None}):
                with self.assertRaises(ValueError):
                    cm.update_workout_profile(bad)
            # 失败不改动已保存值；未知字段被忽略
            self.assertEqual(cm.get_workout()["profile"], saved)
            self.assertEqual(cm.update_workout_profile({"unknown": 1})["profile"], saved)

            # 重新加载后保持一致
            cm2 = ConfigManager(path)
            self.assertEqual(cm2.get()["appearance"]["theme"], "system")
            self.assertFalse(cm2.get()["logging"]["live_hr"])
            self.assertEqual(cm2.get()["workout"]["profile"], saved)


class ParserTests(unittest.TestCase):
    def test_miband_vendor_data(self) -> None:
        bpm, kind = parse_heart_rate([0x57, 0x01, 0x00, 72, 0x00])
        self.assertEqual((bpm, kind), (72, "miband"))

    def test_vendor_invalid_value_falls_back(self) -> None:
        bpm, kind = parse_heart_rate([0x57, 0x01, 0x00, 0], None)
        self.assertEqual((bpm, kind), (None, None))

    def test_hrs_service_data_uint8_and_uint16(self) -> None:
        bpm, kind = parse_heart_rate(None, {"0000180d-0000-1000-8000-00805f9b34fb": [0x00, 88]})
        self.assertEqual((bpm, kind), (88, "hrs"))
        bpm, kind = parse_heart_rate(None, {"0000180d-0000-1000-8000-00805f9b34fb": [0x01, 0x7B, 0x00]})
        self.assertEqual((bpm, kind), (123, "hrs"))

    def test_gatt_heart_rate_measurement_parser(self) -> None:
        # flags bit0=0：8 位心率；bit1/2 传感器接触、bit3/4 附加字段不影响取值
        self.assertEqual(parse_heart_rate_measurement([0x06, 82]), 82)
        self.assertEqual(parse_heart_rate_measurement(bytes([0x16, 77, 0xAA, 0xBB, 0xCC, 0xDD])), 77)
        # flags bit0=1：16 位小端心率（与上游实现一致）
        self.assertEqual(parse_heart_rate_measurement([0x01, 0x96, 0x00]), 150)
        self.assertIsNone(parse_heart_rate_measurement([0x07, 0x2C, 0x01]))  # 16 位值 300 超出合理范围
        self.assertIsNone(parse_heart_rate_measurement([0x01, 0x96]))  # 缺高字节
        self.assertIsNone(parse_heart_rate_measurement([0x06]))       # 空数据
        self.assertIsNone(parse_heart_rate_measurement([0x06, 0]))
        self.assertIsNone(parse_heart_rate_measurement(None))
        self.assertIsNone(parse_heart_rate_measurement(object()))

    def test_has_hrs_service(self) -> None:
        self.assertTrue(has_hrs_service(["0000180d-0000-1000-8000-00805f9b34fb"]))
        self.assertTrue(has_hrs_service(["0000180D-0000-1000-8000-00805F9B34FB"]))
        self.assertTrue(has_hrs_service(["180d"]))
        self.assertTrue(has_hrs_service(["{0000180d-0000-1000-8000-00805f9b34fb}"]))
        self.assertFalse(has_hrs_service(["0000180f-0000-1000-8000-00805f9b34fb"]))
        self.assertFalse(has_hrs_service([]))
        self.assertFalse(has_hrs_service(None))


class ReceiverGattTests(unittest.TestCase):
    def _receiver(self) -> tuple[BleReceiver, ConfigManager, AppState]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cm = ConfigManager(Path(tmp.name) / "config.json")
        st = AppState(stale_seconds=5, live_hr_log=False)
        self.addCleanup(st.shutdown)
        recv = BleReceiver(cm, st)
        return recv, cm, st

    @staticmethod
    def _add_candidate(recv: BleReceiver, addr: str, name: str, age: float = 5.0, rssi: int = -60,
                       is_xiaomi: bool = False, seen_age: float = 0.0) -> None:
        now = time.time()
        recv._candidates[addr] = {
            "address": addr,
            "device": object(),
            "name": name,
            "rssi": rssi,
            "is_xiaomi": is_xiaomi,
            "band_name": any(k in name.lower() for k in ("xiaomi", "band", "手环", "miband")),
            "first_seen": now - age,
            "seen": now - seen_age,
        }

    def test_pick_prefers_band_and_respects_grace_period(self) -> None:
        recv, _cm, _st = self._receiver()
        # 普通标准心率设备刚出现 1 秒，不抢连
        self._add_candidate(recv, "AA:BB:CC:DD:EE:01", "Chest Strap", age=1.0, rssi=-40)
        self.assertIsNone(recv._pick_gatt_candidate())
        # 手环稳定出现 1 秒以上即优先于普通设备
        self._add_candidate(recv, "AA:BB:CC:DD:EE:02", "Xiaomi Smart Band 10", age=1.5, rssi=-75)
        cand = recv._pick_gatt_candidate()
        self.assertIsNotNone(cand)
        self.assertEqual(cand["address"], "AA:BB:CC:DD:EE:02")
        # 手环未满 1 秒时继续等待
        recv._candidates["AA:BB:CC:DD:EE:02"]["first_seen"] = time.time() - 0.5
        self.assertIsNone(recv._pick_gatt_candidate())
        # 普通设备满 3 秒后也可连接
        recv._candidates.pop("AA:BB:CC:DD:EE:02")
        recv._candidates["AA:BB:CC:DD:EE:01"]["first_seen"] = time.time() - 3.5
        cand = recv._pick_gatt_candidate()
        self.assertEqual(cand["address"], "AA:BB:CC:DD:EE:01")

    def test_pick_skips_legacy_ad_bpm_target_and_cooldown(self) -> None:
        recv, cm, _st = self._receiver()
        self._add_candidate(recv, "AA:BB:CC:DD:EE:02", "Xiaomi Smart Band 10", age=3.0)
        # 旧版厂商广播仍在持续上报心率：不建立 GATT 连接
        recv._last_ad_bpm["AA:BB:CC:DD:EE:02"] = time.time() - 1.0
        self.assertIsNone(recv._pick_gatt_candidate())
        # 旧版广播超过 5 秒未更新：允许尝试标准心率服务
        recv._last_ad_bpm["AA:BB:CC:DD:EE:02"] = time.time() - 6.0
        self.assertEqual(recv._pick_gatt_candidate()["address"], "AA:BB:CC:DD:EE:02")
        # 连接失败冷却期内不重复尝试
        recv._gatt_fail_until["AA:BB:CC:DD:EE:02"] = time.time() + 30.0
        self.assertIsNone(recv._pick_gatt_candidate())
        recv._gatt_fail_until.clear()
        # 指定 MAC 时只选目标设备，且不要求稳定观察 3 秒
        cm.update_receiver({"mac": "AA:BB:CC:DD:EE:03"})
        self._add_candidate(recv, "AA:BB:CC:DD:EE:03", "HR Monitor", age=0.1)
        recv._gatt_fail_until.clear()
        self.assertEqual(recv._pick_gatt_candidate()["address"], "AA:BB:CC:DD:EE:03")

    def test_gatt_receiver_connects_and_receives_notifications(self) -> None:
        recv, _cm, st = self._receiver()

        class FakeDevice:
            def __init__(self, address: str, name: str) -> None:
                self.address = address
                self.name = name

        class FakeAdv:
            def __init__(self) -> None:
                self.local_name = "Xiaomi Smart Band 10"
                self.rssi = -55
                self.manufacturer_data = {}
                self.service_data = {}
                self.service_uuids = ["0000180d-0000-1000-8000-00805f9b34fb"]

        class FakeScanner:
            def __init__(self, detection_callback=None, **_kwargs) -> None:
                self._cb = detection_callback
                self.started = False

            async def start(self) -> None:
                self.started = True
                if self._cb:
                    self._cb(FakeDevice("AA:BB:CC:DD:EE:10", "Xiaomi Smart Band 10"), FakeAdv())

            async def stop(self) -> None:
                self.started = False

        class FakeClient:
            instances: list["FakeClient"] = []

            def __init__(self, target, timeout=None, **_kwargs) -> None:
                self.target = target
                self.timeout = timeout
                self.is_connected = False
                self.notify_uuid = None
                self.stopped = False
                FakeClient.instances.append(self)

            async def connect(self) -> None:
                self.is_connected = True

            async def start_notify(self, uuid: str, callback) -> None:
                self.notify_uuid = uuid
                callback(None, bytearray([0x06, 82]))

            async def stop_notify(self, uuid: str) -> None:
                self.stopped = True

            async def disconnect(self) -> None:
                self.is_connected = False

        FakeClient.instances = []
        with mock.patch("bleak.BleakScanner", FakeScanner), mock.patch("bleak.BleakClient", FakeClient):
            recv.start()
            try:
                deadline = time.time() + 4.0
                while time.time() < deadline and st.bpm != 82:
                    time.sleep(0.05)
                self.assertEqual(st.bpm, 82)
                snap = st.snapshot(include_devices=True)
                self.assertEqual(snap["receiver"]["state"], "receiving")
                self.assertEqual(snap["deviceAddress"], "AA:BB:CC:DD:EE:10")
                self.assertEqual(snap["source"], "ble")
                self.assertEqual(FakeClient.instances[0].notify_uuid, "00002a37-0000-1000-8000-00805f9b34fb")
                self.assertEqual(FakeClient.instances[0].timeout, 10.0)
                # 该设备在“附近设备”里应标记为可提供心率（心率广播）
                self.assertTrue(any(d["address"] == "AA:BB:CC:DD:EE:10" and d["hr"] for d in snap["devices"]))
                logs = [item["message"] for item in st.get_logs()]
                self.assertTrue(any("标准心率服务" in m for m in logs), logs)
            finally:
                recv.stop()
                recv.join(timeout=4.0)
        self.assertFalse(recv.is_alive())
        self.assertFalse(FakeClient.instances[0].is_connected)
        self.assertTrue(FakeClient.instances[0].stopped)


class StateTests(unittest.TestCase):
    def test_push_and_snapshot(self) -> None:
        st = AppState(stale_seconds=5)
        try:
            st.push_bpm(76, "ble", "Xiaomi Smart Band 7", "C1:C6:E4:43:39:F8", demo=False)
            snap = st.snapshot(display={"preset": "aurora"}, include_devices=True)
            self.assertTrue(snap["live"])
            self.assertEqual(snap["bpm"], 76)
            self.assertEqual(snap["display"], {"preset": "aurora"})
            self.assertEqual(snap["receiver"]["state"], "receiving")
            self.assertEqual(snap["stats"]["max"], 76)
            self.assertEqual(snap["devices"], [])
            # 默认关闭“逐条实时心率”日志：只保留首条/关键事件，避免刷屏覆盖关键信息
            self.assertFalse(st.log_live_hr)
            msgs = [item["message"] for item in st.get_logs()]
            self.assertTrue(any(m.startswith("已收到首个心率数据：76 BPM") for m in msgs), msgs)
            self.assertFalse(any(m == "实时接收到心率数据：76 BPM（Xiaomi Smart Band 7）" for m in msgs), msgs)
            # 打开开关后，每次有效接收才写入实时心率日志
            st.set_live_hr_log(True)
            self.assertTrue(st.log_live_hr)
            st.push_bpm(78, "ble", "Xiaomi Smart Band 7", "C1:C6:E4:43:39:F8", demo=False)
            msgs = [item["message"] for item in st.get_logs()]
            self.assertIn("实时接收到心率数据：78 BPM（Xiaomi Smart Band 7）", msgs)
            # 关闭后不再追加
            st.set_live_hr_log(False)
            before = len([m for m in (item["message"] for item in st.get_logs()) if m.startswith("实时接收到心率数据")])
            st.push_bpm(79, "ble", "Xiaomi Smart Band 7", "C1:C6:E4:43:39:F8", demo=False)
            after = len([m for m in (item["message"] for item in st.get_logs()) if m.startswith("实时接收到心率数据")])
            self.assertEqual(before, after)
            # 越界心率被忽略
            st.push_bpm(999, "ble")
            self.assertEqual(st.snapshot()["bpm"], 79)
        finally:
            st.shutdown()

    def test_stale_detection(self) -> None:
        st = AppState(stale_seconds=5)
        try:
            st.push_bpm(80, "ble", "Band")
            st.last_update = time.time() - 10
            snap = st.snapshot()
            self.assertFalse(snap["live"])
            self.assertTrue(snap["stale"])
            deadline = time.time() + 2.0
            while time.time() < deadline and st.snapshot()["receiver"]["state"] != "stale":
                time.sleep(0.1)
            self.assertEqual(st.snapshot()["receiver"]["state"], "stale")
        finally:
            st.shutdown()

    def test_history_samples_for_chart(self) -> None:
        st = AppState(stale_seconds=5)
        try:
            # 初始为空态：history 为空列表，窗口与服务器时间可用于绘制空态
            snap = st.snapshot()
            self.assertEqual(snap["history"], [])
            self.assertEqual(snap["historyWindow"], HISTORY_WINDOW)
            self.assertAlmostEqual(snap["serverTime"], time.time(), delta=3)

            for bpm in (70, 78, 85):
                st.push_bpm(bpm, "demo", demo=True)
            # 异常读数不进入曲线
            st.push_bpm(5, "demo")
            st.push_bpm(999, "demo")
            snap = st.snapshot()
            hist = snap["history"]
            self.assertEqual([item[1] for item in hist], [70, 78, 85])
            stamps = [item[0] for item in hist]
            self.assertEqual(stamps, sorted(stamps))
            self.assertLessEqual(stamps[-1], snap["serverTime"] + 0.01)

            # 超出展示窗口的旧采样不再下发，但仍在保留期内；清理后为空
            old_ts = time.time() - HISTORY_WINDOW - 5
            st.hr_history.appendleft((old_ts, 66))
            self.assertEqual(len(st.snapshot()["history"]), 3)
            self.assertEqual(len(st.hr_history), 4)

            st.clear_data()
            snap = st.snapshot()
            self.assertEqual(snap["history"], [])
            self.assertIsNone(snap["bpm"])
        finally:
            st.shutdown()


class ChartTests(unittest.TestCase):
    def test_split_segments_keeps_sparse_series_and_breaks_long_gaps(self) -> None:
        # 常规 1 秒采样：一直连成一条；中间出现 6 秒缺口才断开
        dense = [(i * 1.0, 80 + i) for i in range(5)] + [(10.0, 99), (11.0, 100)]
        self.assertEqual(gap_limit(dense), 4.5)
        segs = split_segments(dense)
        self.assertEqual(len(segs), 2)
        self.assertEqual(len(segs[0]), 5)
        self.assertEqual(len(segs[1]), 2)

        # 稀疏数据源（每 5 秒一包）：阈值自动放宽，所有节点仍按顺序连成一条
        sparse = [(i * 5.0, 70 + i * 3) for i in range(6)]
        self.assertGreater(gap_limit(sparse), 5.0)
        self.assertEqual(len(split_segments(sparse)), 1)

        self.assertEqual(split_segments([]), [])
        self.assertEqual(split_segments([(1.0, 80)]), [[(1.0, 80)]])

    def test_split_segments_respects_stale_timeout(self) -> None:
        # 常规 1 秒采样，中间有 25 秒空洞：未提供超时时间时仍按自适应阈值断开
        pts = [(i * 1.0, 80 + i) for i in range(5)] + [(30.0, 96), (31.0, 97)]
        self.assertEqual(gap_limit(pts), 4.5)
        self.assertEqual(len(split_segments(pts)), 2)
        # 超时时间设为 30/60 秒：间隔没有超过超时时间，应连成一条、不留断点
        self.assertEqual(gap_limit(pts, stale_seconds=30), 30.0)
        self.assertEqual(gap_limit(pts, stale_seconds=60), 60.0)
        self.assertEqual(len(split_segments(pts, stale_seconds=30)), 1)
        self.assertEqual(len(split_segments(pts, stale_seconds=60)), 1)
        # 真正超过超时时间的空洞仍然断开
        far = pts + [(95.0, 88)]
        self.assertEqual(len(split_segments(far, stale_seconds=60)), 2)
        # 非法值回退到自适应阈值
        self.assertEqual(gap_limit(pts, stale_seconds=None), 4.5)
        self.assertEqual(gap_limit(pts, stale_seconds="bad"), 4.5)
        self.assertEqual(gap_limit(pts, stale_seconds=0), 4.5)

    def test_smooth_steps_passes_through_nodes_without_overshoot(self) -> None:
        pts = [(0.0, 100.0), (10.0, 120.0), (20.0, 90.0), (30.0, 130.0)]
        parts = smooth_steps(pts, steps=8)
        self.assertEqual(len(parts), 3)
        for i, sub in enumerate(parts):
            self.assertEqual(sub[0], pts[i])
            self.assertEqual(sub[-1], pts[i + 1])
            lo = min(pts[i][1], pts[i + 1][1])
            hi = max(pts[i][1], pts[i + 1][1])
            xs = [p[0] for p in sub]
            self.assertEqual(xs, sorted(xs))
            for _x, y in sub:
                self.assertGreaterEqual(y, lo - 1e-9)
                self.assertLessEqual(y, hi + 1e-9)
        # 曲线在节点之间是平滑弧线，而不是简单直线
        mid_y = parts[0][4][1]
        self.assertGreater(mid_y, 110.0)
        path = smooth_path(pts, steps=8)
        self.assertEqual(len(path), 3 * 8 + 1)
        for i, p in enumerate(pts):
            self.assertEqual(path[i * 8], p)

        # 两个点也能连成直线；重复时间点保留最新值
        two = smooth_steps([(0.0, 80.0), (10.0, 100.0)], steps=4)
        self.assertEqual(len(two), 1)
        self.assertEqual(two[0][0], (0.0, 80.0))
        self.assertEqual(two[0][-1], (10.0, 100.0))
        dup = smooth_steps([(0.0, 70.0), (0.0, 88.0), (10.0, 90.0)], steps=4)
        self.assertEqual(len(dup), 1)
        self.assertEqual(dup[0][0], (0.0, 88.0))


class FakeHeartRateSource:
    def __init__(self, bpm: int | None = None, live: bool = False, label: str = "测试手环"):
        self.bpm = bpm
        self.live = live
        self.label = label

    def set(self, bpm: int | None, live: bool = True) -> None:
        self.bpm, self.live = bpm, live

    def read(self) -> tuple[int | None, bool, str]:
        return (self.bpm if self.live else None, self.live, self.label)


class WorkoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.history_path = Path(self.tmp.name) / "workout_history.json"
        self.t0 = 1_700_000_000.0

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_presets_grouped_and_extensible(self) -> None:
        self.assertEqual([g["id"] for g in WORKOUT_GROUPS], ["game", "sport"])
        labels = {g["id"]: [p["label"] for p in WORKOUT_PRESETS if p["group"] == g["id"]] for g in WORKOUT_GROUPS}
        for name in ("FPS游戏", "VR游戏", "节奏光剑", "单机游戏", "音乐游戏", "日常直播"):
            self.assertIn(name, labels["game"])
        for name in ("室内健身", "自由活动", "跑步机", "室内单车", "划船机"):
            self.assertIn(name, labels["sport"])
        self.assertGreaterEqual(len(labels["sport"]), 8)
        ids = [p["id"] for p in WORKOUT_PRESETS]
        self.assertEqual(len(ids), len(set(ids)))
        for p in WORKOUT_PRESETS:
            self.assertIn(p["group"], GROUP_MAP)
            self.assertGreater(p["met"], 0)
            self.assertRegex(p["color"], r"^#[0-9A-Fa-f]{6}$")
            self.assertIsNotNone(get_preset(p["id"]))
        pub = preset_public()
        self.assertEqual(len(pub["groups"]), 2)
        self.assertEqual(len(pub["presets"]), len(WORKOUT_PRESETS))
        self.assertIn("age", pub["profile"])

    def test_zone_ranges_match_band_style(self) -> None:
        self.assertEqual(zone_bounds(189), [94, 113, 132, 151, 170])
        ranges = zone_ranges(189)
        self.assertEqual([r["label"] for r in ranges], ["热身", "燃脂", "有氧", "无氧", "极限"])
        self.assertEqual([r["range"] for r in ranges], ["<113 bpm", "113-131 bpm", "132-150 bpm", "151-169 bpm", "≥170 bpm"])
        self.assertEqual(zone_index(110, 189), 0)
        self.assertEqual(zone_index(113, 189), 1)
        self.assertEqual(zone_index(131, 189), 1)
        self.assertEqual(zone_index(132, 189), 2)
        self.assertEqual(zone_index(150, 189), 2)
        self.assertEqual(zone_index(151, 189), 3)
        self.assertEqual(zone_index(170, 189), 4)
        self.assertEqual(zone_index(200, 189), 4)
        # 范围连续且覆盖全部有效心率
        self.assertEqual(ranges[1]["lowBpm"], 113)
        self.assertEqual(ranges[1]["highBpm"], 131)
        self.assertEqual(ranges[4]["highBpm"], None)
        self.assertEqual(format_duration(90), "01:30")
        self.assertEqual(format_duration(3725), "01:02:05")

    def test_profile_validation_bmi_and_body_weight_effect(self) -> None:
        # 个人参数：缺省合并、数字解析、年龄/身高/体重/静息心率范围校验
        self.assertEqual(validate_profile({}), DEFAULT_PROFILE)
        self.assertEqual(validate_profile({"height_cm": 175}), {**DEFAULT_PROFILE, "height_cm": 175})
        got = validate_profile({"age": 40, "weight_kg": "80.4", "rest_hr": 55})
        self.assertEqual((got["age"], got["weight_kg"], got["rest_hr"]), (40, 80.4, 55))
        for bad in (
            {"age": 9}, {"age": 91}, {"height_cm": 119}, {"height_cm": 231},
            {"weight_kg": 29.9}, {"weight_kg": 200.1}, {"rest_hr": 34}, {"rest_hr": 101},
            {"age": "abc"}, {"age": 30.5}, {"age": True}, {"weight_kg": None},
        ):
            with self.assertRaises(ValueError):
                validate_profile(bad)
        self.assertEqual([k for k in PROFILE_LABELS], ["age", "height_cm", "weight_kg", "rest_hr"])

        # BMI 分类边界（中国成人参考标准）
        self.assertEqual(bmi_category(18.4), "偏瘦")
        self.assertEqual(bmi_category(18.5), "正常")
        self.assertEqual(bmi_category(23.9), "正常")
        self.assertEqual(bmi_category(24.0), "超重")
        self.assertEqual(bmi_category(27.9), "超重")
        self.assertEqual(bmi_category(28.0), "肥胖")
        lim = profile_limits({"age": 20, "height_cm": 180, "weight_kg": 81, "rest_hr": 55})
        self.assertEqual(lim["hrmax"], 200)
        self.assertEqual(lim["bmi"], 25.0)
        self.assertEqual(lim["lows"], zone_bounds(200))

        # 体重参与热量估算：同样心率与时长下体重越大消耗越高；报告带出身高/BMI
        reports = []
        for weight in (50, 100):
            src = FakeHeartRateSource(120, True)
            mgr = WorkoutManager(Path(self.tmp.name) / f"w{weight}.json", src, profile={"weight_kg": weight})
            mgr.start("free", now=self.t0, background=False)
            for i in range(1, 61):
                mgr.tick(self.t0 + i)
            reports.append(mgr.stop(now=self.t0 + 60))
        light, heavy = reports
        self.assertEqual(light["profile"]["weightKg"], 50.0)
        self.assertEqual(heavy["profile"]["weightKg"], 100.0)
        self.assertEqual(light["profile"]["heightCm"], 170.0)
        self.assertEqual(light["profile"]["bmi"], round(50 / 1.7 ** 2, 1))
        self.assertEqual(light["profile"]["hrmax"], 190)
        self.assertGreater(light["calories"], 0)
        self.assertGreater(heavy["calories"], light["calories"])
        # 个人参数影响区间划分：年龄越大 HRmax 越低，同样心率落入更高区间
        young = WorkoutManager(Path(self.tmp.name) / "young.json", FakeHeartRateSource(), profile={"age": 20})
        old = WorkoutManager(Path(self.tmp.name) / "old.json", FakeHeartRateSource(), profile={"age": 70})
        self.assertEqual((young.limits["hrmax"], old.limits["hrmax"]), (200, 150))
        self.assertGreater(zone_index(130, old.limits["hrmax"]), zone_index(130, young.limits["hrmax"]))

    def test_session_report_zones_and_effects(self) -> None:
        src = FakeHeartRateSource()
        mgr = WorkoutManager(self.history_path, src, poll_interval=0.05, sample_interval=2.0)
        mgr.start("free", now=self.t0, background=False)
        src.set(100, True)          # HRmax 190 -> 燃脂（zone 1）
        for i in range(1, 61):
            mgr.tick(self.t0 + i)
        src.set(145, True)          # 有氧（zone 2）
        for i in range(61, 151):
            mgr.tick(self.t0 + i)
        src.set(178, True)          # 极限（zone 4）
        for i in range(151, 181):
            mgr.tick(self.t0 + i)
        report = mgr.stop(now=self.t0 + 180)
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report["preset"]["id"], "free")
        self.assertEqual(report["preset"]["groupLabel"], "运动")
        self.assertEqual(report["durationSec"], 180)
        self.assertEqual(report["liveSec"], 180)
        self.assertEqual(report["minBpm"], 100)
        self.assertEqual(report["maxBpm"], 178)
        self.assertEqual(report["avgBpm"], round((60 * 100 + 90 * 145 + 30 * 178) / 180))
        self.assertGreater(report["calories"], 0)
        self.assertGreater(report["load"], 0)
        self.assertIn(report["loadLevel"], ("轻度", "适中", "较高", "偏高", "高负荷"))
        self.assertGreater(report["aerobicTe"], 1.0)
        self.assertLessEqual(report["aerobicTe"], 5.0)
        self.assertGreater(report["anaerobicTe"], 0.8)
        zones = report["zones"]
        self.assertEqual([z["id"] for z in zones], [z["id"] for z in ZONES])
        self.assertEqual([z["seconds"] for z in zones], [60, 0, 90, 0, 30])
        self.assertAlmostEqual(sum(z["percent"] for z in zones), 100.0, delta=0.3)
        self.assertAlmostEqual(zones[2]["percent"], 50.0, delta=0.2)
        self.assertAlmostEqual(zones[4]["percent"], 16.7, delta=0.2)
        self.assertTrue(report["timeline"])
        self.assertLessEqual(len(report["timeline"]), 90)
        self.assertGreaterEqual(report["timeline"][-1]["t"], 179.0)
        self.assertEqual(report["trend"]["direction"], "none")
        self.assertIn("首次记录", report["trend"]["text"])
        self.assertTrue(report["hasData"])
        self.assertFalse(report["preview"])
        # 历史已落盘
        self.assertTrue(self.history_path.exists())
        stored = WorkoutManager(self.history_path)
        self.assertEqual(len(stored.history()), 1)
        self.assertEqual(stored.history()[0]["id"], report["id"])

    def test_high_intensity_has_higher_load_and_trend(self) -> None:
        low_path = Path(self.tmp.name) / "low.json"
        high_path = Path(self.tmp.name) / "high.json"
        low_src, high_src = FakeHeartRateSource(105, True), FakeHeartRateSource(175, True)
        low, high = WorkoutManager(low_path, low_src), WorkoutManager(high_path, high_src)
        low.start("fps", now=self.t0, background=False)
        high.start("fps", now=self.t0, background=False)
        for i in range(1, 301):
            low.tick(self.t0 + i)
            high.tick(self.t0 + i)
        low_rep = low.stop(now=self.t0 + 300)
        high_rep = high.stop(now=self.t0 + 300)
        assert low_rep is not None and high_rep is not None
        self.assertGreater(high_rep["load"], low_rep["load"])
        self.assertGreater(high_rep["aerobicTe"], low_rep["aerobicTe"])
        self.assertGreater(high_rep["anaerobicTe"], low_rep["anaerobicTe"])
        self.assertGreater(high_rep["calories"], low_rep["calories"])
        self.assertEqual(high_rep["zones"][4]["seconds"], 300)
        self.assertEqual(low_rep["zones"][0]["seconds"], 300)

        # 趋势：第二段更短 → 负荷较上次下降
        src = FakeHeartRateSource(175, True)
        mgr = WorkoutManager(self.history_path, src, poll_interval=0.05)
        t = self.t0
        mgr.start("free", now=t, background=False)
        for i in range(1, 121):
            mgr.tick(t + i)
        first = mgr.stop(now=t + 120)
        t2 = t + 500
        mgr.start("free", now=t2, background=False)
        for i in range(1, 31):
            mgr.tick(t2 + i)
        second = mgr.stop(now=t2 + 30)
        assert first is not None and second is not None
        self.assertEqual(second["trend"]["count"], 1)
        self.assertLess(second["trend"]["deltaPct"], -3)
        self.assertEqual(second["trend"]["direction"], "down")
        self.assertIn("较近 1 次平均", second["trend"]["text"])
        hist = mgr.history()
        self.assertEqual([r["id"] for r in hist], [second["id"], first["id"]])

    def test_no_data_discarded_and_errors(self) -> None:
        null_mgr = WorkoutManager(self.history_path, NullHeartRateSource(), poll_interval=0.05)
        self.assertEqual(null_mgr.history(), [])
        with self.assertRaises(ValueError):
            null_mgr.start("not-a-preset", now=self.t0)
        null_mgr.start("fps", now=self.t0, background=False)
        with self.assertRaises(ValueError):
            null_mgr.start("vr", now=self.t0, background=False)
        for i in range(1, 11):
            null_mgr.tick(self.t0 + i)
        self.assertIsNone(null_mgr.stop(now=self.t0 + 10))
        self.assertIn("未采集到有效心率", null_mgr.last_discard_reason)
        self.assertEqual(null_mgr.history(), [])
        self.assertFalse(self.history_path.exists())

        # 损坏的历史文件应安全回落为空
        self.history_path.write_text("{broken", encoding="utf-8")
        broken = WorkoutManager(self.history_path)
        self.assertEqual(broken.history(), [])

    def test_realtime_preview(self) -> None:
        src = FakeHeartRateSource(138, True)
        mgr = WorkoutManager(self.history_path, src, poll_interval=0.05)
        self.assertTrue(mgr.live()["active"] is False)
        mgr.start("treadmill", now=self.t0)
        try:
            deadline = time.time() + 3.0
            live = mgr.live()
            while time.time() < deadline and (not live.get("active") or live.get("liveSec", 0) < 0.5):
                time.sleep(0.05)
                live = mgr.live()
            self.assertTrue(live["active"])
            self.assertGreaterEqual(live["liveSec"], 0.5)
            self.assertEqual(live["preset"]["label"], "跑步机")
            self.assertGreaterEqual(live["lastBpm"], 130)
            self.assertIn("report", live)
            self.assertTrue(live["report"]["preview"])
            self.assertGreater(live["report"]["calories"], 0)
        finally:
            mgr.shutdown()
        self.assertFalse(mgr.active)


class ControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg_path = Path(self.tmp.name) / "pulsecast_config.json"
        self.http_port = free_port()
        self.feed_port = free_port()
        self.cfg_path.write_text(json.dumps({
            "receiver": {"mac": "", "demo_mode": True, "stale_seconds": 5},
            "server": {"host": "127.0.0.1", "port": self.http_port, "feed_enabled": True, "feed_port": self.feed_port},
        }), encoding="utf-8")
        self.pc = PulseController(base_dir=ROOT, config_path=self.cfg_path)

    def tearDown(self) -> None:
        try:
            self.pc.shutdown()
        finally:
            self.tmp.cleanup()

    def _wait_live(self, timeout: float = 6.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            snap = self.pc.snapshot()
            if snap["live"]:
                return snap
            time.sleep(0.1)
        self.fail("等待演示数据超时")

    def test_full_lifecycle(self) -> None:
        pc = self.pc
        base = f"http://127.0.0.1:{self.http_port}"
        feed = f"http://127.0.0.1:{self.feed_port}"
        self.assertTrue(pc.start())
        snap = self._wait_live()
        self.assertTrue(snap["running"])
        self.assertTrue(snap["demo"])
        self.assertTrue(snap["server"]["httpRunning"])
        self.assertTrue(snap["server"]["feedRunning"])
        self.assertIsInstance(snap["display"], dict)

        # 页面与编辑器
        for path in ("/", "/editor"):
            status, body, headers = http_get(base + path)
            self.assertEqual(status, 200)
            self.assertIn("text/html", headers.get("Content-Type", ""))
            html = body.decode("utf-8")
            self.assertNotIn("__PULSECAST_BOOT_DATA__", html)
            self.assertIn("PulseCast", html)

        # /heartrate 文本接口与兼容源 JSON
        status, body, _ = http_get(base + "/heartrate")
        self.assertEqual(status, 200)
        self.assertRegex(body.decode("utf-8"), r"^\d+$")
        status, payload = http_json(feed + "/")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(payload["bpm"], 40)
        status, payload = http_json(feed + "/heartrate")
        self.assertEqual(status, 200)
        self.assertIn("bpm", payload)
        status, body, _ = http_get(feed + "/bpm")
        self.assertEqual(status, 200)
        self.assertRegex(body.decode("utf-8"), r"^\d+$")

        # 状态接口包含 display / devices / presets
        status, state = http_json(base + "/api/state?devices=1")
        self.assertEqual(status, 200)
        self.assertTrue(state["live"])
        self.assertTrue(state["server"]["httpRunning"])
        self.assertIn("display", state)
        self.assertIn("devices", state)
        self.assertEqual(len(state["presets"]), len(PRESETS))
        status, health = http_json(base + "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])

        # 显示配置写入与快照同步（GUI 依赖此字段）
        status, res = http_json(base + "/api/display", "POST", {"primary": "#12AB34", "showWave": False})
        self.assertEqual(status, 200)
        self.assertEqual(res["display"]["primary"], "#12AB34")
        self.assertFalse(res["display"]["showWave"])
        self.assertEqual(res["display"]["preset"], "custom")
        self.assertEqual(pc.snapshot()["display"]["primary"], "#12AB34")
        status, res = http_json(base + "/api/display/preset", "POST", {"preset": "violet"})
        self.assertEqual(status, 200)
        self.assertEqual(res["display"]["preset"], "violet")
        status, res = http_json(base + "/api/display", "POST", {"primary": "not-color"})
        self.assertEqual(status, 200)
        self.assertEqual(res["display"]["primary"], PRESETS["violet"]["primary"])
        status, res = http_json(base + "/api/display/preset", "POST", {"preset": "nope"})
        self.assertEqual(status, 400)
        status, res = http_json(base + "/api/display/reset", "POST", {})
        self.assertEqual(status, 200)
        self.assertEqual(res["display"], DISPLAY_DEFAULTS)

        # SSE 首个事件包含实时状态与显示配置
        with urllib.request.urlopen(base + "/api/events", timeout=5) as stream:
            self.assertIn("text/event-stream", stream.headers.get("Content-Type", ""))
            event_line = stream.readline().decode("utf-8").strip()
            self.assertEqual(event_line, "event: state")
            data_line = stream.readline().decode("utf-8").strip()
            self.assertTrue(data_line.startswith("data: "))
            event = json.loads(data_line[6:])
            self.assertIn("display", event)
            self.assertIn("bpm", event)

        # 停止后清空心率并关闭端口
        pc.stop()
        self.assertFalse(pc.snapshot()["running"])
        self.assertIsNone(pc.snapshot()["bpm"])
        self.assertFalse(pc.snapshot()["server"]["httpRunning"])
        with self.assertRaises(Exception):
            http_get(base + "/api/state", timeout=1.0)

    def test_apply_settings_validation_and_restart(self) -> None:
        pc = self.pc
        old = pc.config()
        # 端口冲突
        with self.assertRaises(ValueError):
            pc.apply_settings(old["receiver"], {**old["server"], "feed_port": self.http_port})
        # 非法端口
        with self.assertRaises(ValueError):
            pc.apply_settings(old["receiver"], {**old["server"], "port": 80})
        # 非法 MAC
        with self.assertRaises(ValueError):
            pc.apply_settings({**old["receiver"], "mac": "zzz"}, old["server"])
        self.assertEqual(pc.config()["server"]["port"], self.http_port)

        # 未运行时保存仅落盘，不启动端口
        new_r, new_s = pc.apply_settings({**old["receiver"], "stale_seconds": 22}, {**old["server"], "feed_enabled": False})
        self.assertEqual(new_r["stale_seconds"], 22)
        self.assertFalse(new_s["feed_enabled"])
        self.assertFalse(pc.snapshot()["server"]["httpRunning"])

        # 运行中修改服务器配置应重启生效
        pc.start()
        self._wait_live()
        old_port = self.http_port
        new_port = free_port()
        pc.apply_settings({**new_r, "demo_mode": True}, {**new_s, "port": new_port, "feed_enabled": True, "feed_port": free_port()})
        status, payload = http_json(f"http://127.0.0.1:{new_port}/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(payload["server"]["httpRunning"])
        self.assertTrue(payload["server"]["feedRunning"])
        self.assertEqual(payload["staleSeconds"], 22)
        with self.assertRaises(Exception):
            http_get(f"http://127.0.0.1:{old_port}/api/state", timeout=1.0)

    def test_workout_with_demo_source_and_history(self) -> None:
        pc = self.pc
        self.assertFalse(pc.workout.active)
        self.assertEqual(pc.workout_history(), [])
        # 未启动服务、没有心率源时开始记录：不会报错，等待数据
        info = pc.start_workout("free")
        self.assertEqual(info["preset"]["label"], "自由活动")
        self.assertTrue(pc.workout.active)
        with self.assertRaises(ValueError):
            pc.start_workout("fps")
        time.sleep(0.3)
        self.assertIsNone(pc.stop_workout())
        self.assertIn("未采集到有效心率", pc.workout.last_discard_reason)

        # 启动演示数据源后开始记录，等待若干次采样再结束
        pc.start()
        self._wait_live()
        pc.start_workout("beat_saber")
        deadline = time.time() + 5.0
        while time.time() < deadline and pc.workout.live().get("liveSec", 0) < 1.2:
            time.sleep(0.1)
        report = pc.stop_workout()
        self.assertIsNotNone(report)
        assert report is not None
        self.assertEqual(report["preset"]["id"], "beat_saber")
        self.assertEqual(report["preset"]["groupLabel"], "游戏")
        self.assertGreaterEqual(report["liveSec"], 1)
        self.assertIsNotNone(report["avgBpm"])
        hist_path = self.cfg_path.with_name("workout_history.json")
        self.assertTrue(hist_path.exists())
        self.assertEqual(len(pc.workout_history()), 1)
        self.assertEqual(pc.workout_history()[0]["id"], report["id"])
        logs = pc.state.get_logs()
        self.assertTrue(any("运动记录开始" in item["message"] for item in logs))
        self.assertTrue(any("运动记录已生成" in item["message"] for item in logs))
        self.assertTrue(any("运动记录已结束" in item["message"] for item in logs))

    def test_theme_live_log_and_profile_controller(self) -> None:
        pc = self.pc
        self.assertEqual(pc.config()["appearance"]["theme"], "dark")
        self.assertFalse(pc.state.log_live_hr)

        # 界面主题持久化并写入日志；非法主题抛错不改动
        self.assertEqual(pc.update_appearance("light")["theme"], "light")
        self.assertEqual(pc.update_appearance("system")["theme"], "system")
        with self.assertRaises(ValueError):
            pc.update_appearance("neon")
        self.assertEqual(pc.config()["appearance"]["theme"], "system")
        msgs = [item["message"] for item in pc.state.get_logs()]
        self.assertTrue(any(m == "界面主题已切换为：亮色" for m in msgs), msgs)
        self.assertTrue(any(m == "界面主题已切换为：跟随系统" for m in msgs), msgs)

        # 实时心率日志开关同步到状态并落盘：默认不记录逐条实时心率
        pc.start()
        self._wait_live()
        time.sleep(1.2)
        live_msgs = [i["message"] for i in pc.state.get_logs() if i["message"].startswith("实时接收到心率数据")]
        self.assertEqual(live_msgs, [])
        self.assertTrue(pc.set_live_hr_log(True))
        self.assertTrue(pc.state.log_live_hr)
        self.assertTrue(pc.config()["logging"]["live_hr"])
        deadline = time.time() + 4.0
        while time.time() < deadline and not any(
            i["message"].startswith("实时接收到心率数据") for i in pc.state.get_logs()
        ):
            time.sleep(0.1)
        counted = [i["message"] for i in pc.state.get_logs() if i["message"].startswith("实时接收到心率数据")]
        self.assertGreaterEqual(len(counted), 1)
        self.assertFalse(pc.set_live_hr_log(False))
        self.assertFalse(pc.state.log_live_hr)
        self.assertFalse(pc.config()["logging"]["live_hr"])
        time.sleep(1.2)
        after = [i["message"] for i in pc.state.get_logs() if i["message"].startswith("实时接收到心率数据")]
        self.assertEqual(len(after), len(counted))
        msgs = [item["message"] for item in pc.state.get_logs()]
        self.assertTrue(any("实时心率日志已开启" in m for m in msgs), msgs)
        self.assertTrue(any("实时心率日志已关闭" in m for m in msgs), msgs)
        pc.stop()

        # 个人参数：校验保存、同步到运动管理器、后续报告使用新参数
        res = pc.update_workout_profile({"height_cm": 180, "weight_kg": 81, "age": 20, "rest_hr": 55})
        self.assertEqual(res["bmi"], 25.0)
        self.assertEqual(res["hrmax"], 200)
        self.assertEqual(pc.workout.profile, {"age": 20, "height_cm": 180, "weight_kg": 81, "rest_hr": 55})
        self.assertEqual(pc.workout.limits["hrmax"], 200)
        self.assertEqual(pc.config()["workout"]["profile"]["weight_kg"], 81)
        with self.assertRaises(ValueError):
            pc.update_workout_profile({"age": 200})
        self.assertEqual(pc.workout.profile["age"], 20)
        msgs = [item["message"] for item in pc.state.get_logs()]
        self.assertTrue(any(m.startswith("个人参数已更新：身高 180 cm · 体重 81 kg · 年龄 20 岁 · 静息 55 BPM") for m in msgs), msgs)
        # 重新读取配置（模拟重启）仍保留个人参数与主题
        self.assertEqual(pc.cm.get()["appearance"]["theme"], "system")
        self.assertEqual(pc.cm.get()["workout"]["profile"]["height_cm"], 180)


class DpiScaleTests(unittest.TestCase):
    def test_detect_scale_env_override_and_fallback(self) -> None:
        with mock.patch.dict(os.environ, {"PULSECAST_UI_SCALE": "1.5"}):
            self.assertEqual(widgets_mod._detect_ui_scale(), 1.5)
        with mock.patch.dict(os.environ, {"PULSECAST_UI_SCALE": "9"}):
            self.assertEqual(widgets_mod._detect_ui_scale(), 3.0)
        with mock.patch.dict(os.environ, {"PULSECAST_UI_SCALE": "abc"}):
            with mock.patch.object(widgets_mod, "system_dpi", return_value=120):
                self.assertEqual(widgets_mod._detect_ui_scale(), 1.25)
        with mock.patch.dict(os.environ, {"PULSECAST_UI_SCALE": ""}):
            with mock.patch.object(widgets_mod, "system_dpi", return_value=0):
                self.assertEqual(widgets_mod._detect_ui_scale(), 1.0)

    def test_sc_helpers_follow_ui_scale(self) -> None:
        with mock.patch.object(widgets_mod, "UI_SCALE", 1.25):
            self.assertEqual(widgets_mod.sc(36), 45)
            self.assertEqual(widgets_mod.sc(204), 255)
            self.assertEqual(widgets_mod.sc(1), 1)
            self.assertEqual(widgets_mod.sc(0), 0)
            self.assertAlmostEqual(widgets_mod.scf(2.5), 3.125)
        with mock.patch.object(widgets_mod, "UI_SCALE", 1.5):
            self.assertEqual(widgets_mod.sc(30), 45)
            self.assertAlmostEqual(widgets_mod.scf(2.2), 3.3)

    def test_dpi_module_smoke(self) -> None:
        from pulsecast import dpi

        self.assertIsInstance(dpi.enable_dpi_awareness(), bool)
        self.assertGreaterEqual(dpi.system_dpi(), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
