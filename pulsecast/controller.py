"""PulseCast 控制器：统一管理配置、状态、HTTP 广播与 BLE 接收生命周期。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from .config import (
    BASE_DIR,
    ConfigManager,
    validate_receiver,
    validate_server,
)
from .paths import resource_dir
from .receiver import BleReceiver, DemoSimulator
from .server import FeedServer, PulseHttpServer
from .state import AppState
from .themes import PRESETS, apply_preset, preset_public
from .workout import (
    StateHeartRateSource,
    WorkoutManager,
    format_duration,
    get_preset as get_workout_preset,
    group_of as workout_group,
    profile_limits,
)


class PulseController:
    def __init__(self, base_dir: Path | str = BASE_DIR, config_path: Path | str | None = None):
        self.base_dir = Path(base_dir)
        self.cm = ConfigManager(config_path or (self.base_dir / "pulsecast_config.json"))
        cfg = self.cm.get()
        self.state = AppState(
            stale_seconds=cfg["receiver"]["stale_seconds"],
            live_hr_log=bool((cfg.get("logging") or {}).get("live_hr", False)),
        )
        s = cfg["server"]
        self.state.set_http_status(False, s["port"], "")
        self.state.set_feed_status(False, s["feed_port"], s["feed_enabled"], "")
        self._lock = threading.RLock()
        self.http_server: PulseHttpServer | None = None
        self.http_thread: threading.Thread | None = None
        self.feed_server: FeedServer | None = None
        self.feed_thread: threading.Thread | None = None
        self.receiver: BleReceiver | DemoSimulator | None = None
        self.workout = WorkoutManager(
            self.cm.path.with_name("workout_history.json"),
            StateHeartRateSource(self.state),
            profile=(cfg.get("workout") or {}).get("profile"),
        )
        self._running = False
        self.last_start_error = ""

    # ------------------------------------------------------------------ 属性
    @property
    def running(self) -> bool:
        with self._lock:
            return self._running

    def config(self) -> dict[str, Any]:
        return self.cm.get()

    def snapshot(self) -> dict[str, Any]:
        snap = self.state.snapshot(display=self.cm.get_display(), include_devices=True)
        snap["running"] = self.running
        return snap

    # ------------------------------------------------------------------ 启停
    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
            cfg = self.cm.get()
            self.state.reset_stats()
            self._start_servers_locked()
            self._start_receiver_locked()
            self._running = True
            self.state.log("success", "PulseCast 已启动，正在接收心率并对外广播")
            return self.http_server is not None

    def stop(self) -> None:
        with self._lock:
            if not self._running and self.http_server is None and self.receiver is None:
                return
            self._stop_receiver_locked()
            self.state.clear_data()
            self._stop_servers_locked()
            self._running = False
            self.state.log("info", "所有服务已停止")

    def shutdown(self) -> None:
        try:
            self.stop()
        finally:
            try:
                self.workout.shutdown()
            finally:
                self.state.shutdown()

    # ------------------------------------------------------------------ 运动记录
    def start_workout(self, preset_id: str) -> dict[str, Any]:
        """开始一段运动记录；心率来自当前接收/演示状态。"""
        info = self.workout.start(preset_id)
        preset = get_workout_preset(preset_id)
        group = workout_group(preset) if preset else {"label": ""}
        snap = self.state.snapshot()
        if snap.get("live"):
            tail = "正在采集当前心率数据"
        else:
            tail = "等待心率数据（请确认服务已启动且手环正在广播，或在接收设置中开启演示模式）"
        self.state.log("info", f"运动记录开始：{preset['label'] if preset else preset_id}（{group['label']}）· {tail}")
        self.state.notify()
        return info

    def stop_workout(self) -> dict[str, Any] | None:
        """结束运动记录并生成报告；未采集到有效心率时丢弃并返回 None。"""
        report = self.workout.stop()
        if report:
            preset = report["preset"]
            avg = report.get("avgBpm")
            avg_txt = f"{avg} BPM" if avg is not None else "—"
            self.state.log(
                "success",
                "运动记录已生成："
                f"{preset['label']} · {format_duration(report['durationSec'])} · "
                f"{report['calories']} 千卡 · 平均 {avg_txt} · "
                f"负荷 {report['load']}（{report['loadLevel']}）",
            )
        else:
            self.state.log("warn", f"运动记录已结束：{self.workout.last_discard_reason or '未采集到有效心率，本次记录未保存'}")
        self.state.notify()
        return report

    def workout_history(self) -> list[dict[str, Any]]:
        return self.workout.history()

    def update_workout_profile(self, profile: dict[str, Any]) -> dict[str, Any]:
        """校验并保存运动记录个人参数（年龄、身高、体重、静息心率），后续统计立即生效。"""
        saved = self.cm.update_workout_profile(profile)["profile"]
        self.workout.profile = dict(saved)
        self.workout.limits = profile_limits(self.workout.profile)
        limits = self.workout.limits
        self.state.log(
            "success",
            "个人参数已更新："
            f"身高 {limits['height_cm']:g} cm · 体重 {limits['weight_kg']:g} kg · "
            f"年龄 {limits['age']} 岁 · 静息 {limits['rest_hr']} BPM"
            f"（最大心率 {limits['hrmax']} BPM · BMI {limits['bmi']}）",
        )
        self.state.notify()
        return {"profile": dict(saved), **{k: v for k, v in limits.items() if k != "lows"}}

    # ------------------------------------------------------------------ 外观与日志
    def update_appearance(self, theme: str) -> dict[str, Any]:
        saved = self.cm.update_appearance(theme)
        label = {"dark": "深色", "light": "亮色", "system": "跟随系统"}.get(saved["theme"], saved["theme"])
        self.state.log("info", f"界面主题已切换为：{label}")
        return saved

    def set_live_hr_log(self, enabled: bool) -> bool:
        """开启/关闭逐条实时心率日志（关键事件日志始终保留）。"""
        saved = self.cm.update_logging({"live_hr": bool(enabled)})
        self.state.set_live_hr_log(saved["live_hr"])
        if saved["live_hr"]:
            self.state.log("info", "实时心率日志已开启：每次收到心率都会写入运行日志")
        else:
            self.state.log("info", "实时心率日志已关闭：运行日志仅保留关键事件")
        return bool(saved["live_hr"])

    def _start_servers_locked(self) -> None:
        cfg = self.cm.get()
        s = cfg["server"]
        host = s.get("host") or "127.0.0.1"
        port = int(s["port"])

        # 1) 主页面 + API + SSE
        self.http_server = None
        self.http_thread = None
        try:
            server = PulseHttpServer((host, port), self.state, self.cm, resource_dir())
        except OSError as exc:
            msg = f"页面端口 {port} 无法监听（可能已被占用）：{exc}"
            self.state.set_http_status(False, port, msg)
            self.state.log("error", msg)
            self.last_start_error = msg
        else:
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, name="pulsecast-http", daemon=True)
            thread.start()
            self.http_server, self.http_thread = server, thread
            self.state.set_http_status(True, port, "")
            self.state.log("success", f"直播显示页已启动：http://127.0.0.1:{port}/  （OBS 浏览器源填写此地址）")
            self.state.log("info", f"可视化页面编辑器：http://127.0.0.1:{port}/editor")

        # 2) 旧版 TXT.TO.HRCounter 兼容 JSON 源
        self.feed_server = None
        self.feed_thread = None
        feed_port = int(s["feed_port"])
        if not s.get("feed_enabled", True):
            self.state.set_feed_status(False, feed_port, False, "")
            self.state.log("info", "HRCounter 兼容源已关闭（可在接收设置中开启）")
        elif feed_port == port:
            self.state.set_feed_status(False, feed_port, True, "兼容源端口不能与页面端口相同")
            self.state.log("warn", "兼容源端口与页面端口相同，已跳过 HRCounter 兼容源")
        else:
            try:
                feed = FeedServer((host, feed_port), self.state)
            except OSError as exc:
                msg = f"兼容源端口 {feed_port} 不可用（可能被旧版 TXT.TO.HRCounter 占用）"
                self.state.set_feed_status(False, feed_port, True, msg)
                self.state.log("warn", f"{msg}：{exc}")
            else:
                thread = threading.Thread(target=feed.serve_forever, kwargs={"poll_interval": 0.2}, name="pulsecast-feed", daemon=True)
                thread.start()
                self.feed_server, self.feed_thread = feed, thread
                self.state.set_feed_status(True, feed_port, True, "")
                self.state.log("success", f"HRCounter 兼容源已启动：http://localhost:{feed_port}/  （返回 JSON：{{\"bpm\": 心率}}）")

    def _stop_servers_locked(self) -> None:
        cfg = self.cm.get()
        s = cfg["server"]
        if self.http_server is not None:
            server = self.http_server
            server.stop_event.set()
            self.state.notify()
            try:
                server.shutdown()
            finally:
                server.server_close()
                if self.http_thread is not None:
                    self.http_thread.join(timeout=2.0)
            self.http_server, self.http_thread = None, None
            self.state.log("info", "直播显示页已停止")
        self.state.set_http_status(False, int(s["port"]), "")
        if self.feed_server is not None:
            server = self.feed_server
            try:
                server.shutdown()
            finally:
                server.server_close()
                if self.feed_thread is not None:
                    self.feed_thread.join(timeout=2.0)
            self.feed_server, self.feed_thread = None, None
            self.state.log("info", "HRCounter 兼容源已停止")
        self.state.set_feed_status(False, int(s["feed_port"]), bool(s.get("feed_enabled", True)), "")

    def _start_receiver_locked(self) -> None:
        cfg = self.cm.get()
        r = cfg["receiver"]
        self.state.set_stale_seconds(r["stale_seconds"])
        if r.get("demo_mode"):
            sim = DemoSimulator(self.state)
            self.receiver = sim
            sim.start()
            self.state.log("info", "当前为演示模式：不会接收真实蓝牙广播")
        else:
            recv = BleReceiver(self.cm, self.state)
            self.receiver = recv
            recv.start()

    def _stop_receiver_locked(self) -> None:
        recv = self.receiver
        if recv is not None:
            recv.stop()
            try:
                recv.join(timeout=2.5)
            except RuntimeError:
                pass
            self.receiver = None

    def _restart_receiver_locked(self) -> None:
        self._stop_receiver_locked()
        self.state.clear_data()
        self._start_receiver_locked()

    # ------------------------------------------------------------------ 设置
    def apply_settings(self, receiver_raw: dict[str, Any], server_raw: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """校验并保存设置；正在运行时按需重启服务。校验失败抛出 ValueError 且不落盘。"""
        with self._lock:
            old = self.cm.get()
            new_receiver = validate_receiver(receiver_raw, old["receiver"])
            new_server = validate_server(server_raw, old["server"])
            if new_server.get("feed_enabled", True) and int(new_server["port"]) == int(new_server["feed_port"]):
                raise ValueError("兼容源端口不能与页面端口相同，请修改其中一个端口")
            self.cm.update_receiver(new_receiver)
            self.cm.update_server(new_server)
            self.state.set_stale_seconds(new_receiver["stale_seconds"])

            server_changed = old["server"] != new_server
            receiver_changed = old["receiver"] != new_receiver

            if self._running:
                if server_changed:
                    self._stop_servers_locked()
                    self._start_servers_locked()
                if receiver_changed:
                    self.state.log("info", "接收设置已更新，正在重新开始监听…")
                    self._restart_receiver_locked()
                if server_changed or receiver_changed:
                    self.state.log("success", "设置已保存并应用")
                else:
                    self.state.log("info", "设置未发生变化，已重新保存")
            else:
                s = new_server
                self.state.set_http_status(False, int(s["port"]), "")
                self.state.set_feed_status(False, int(s["feed_port"]), bool(s.get("feed_enabled", True)), "")
                if receiver_changed or server_changed:
                    self.state.log("success", "设置已保存（服务当前未启动，启动后生效）")
                else:
                    self.state.log("info", "设置已保存")
            return new_receiver, new_server

    def update_display(self, partial: dict[str, Any]) -> dict[str, Any]:
        display = self.cm.update_display(partial)
        self.state.notify()
        return display

    def update_floating(self, partial: dict[str, Any]) -> dict[str, Any]:
        """保存桌面悬浮窗设置（显示 / 置顶 / 锁定 / 尺寸 / 位置）。"""
        return self.cm.update_floating(partial)

    def apply_preset(self, preset_id: str) -> dict[str, Any]:
        if preset_id not in PRESETS:
            raise ValueError("未知的主题预设")
        display = self.cm.update_display(apply_preset(self.cm.get_display(), preset_id))
        self.state.notify()
        return display

    def reset_display(self) -> dict[str, Any]:
        display = self.cm.reset_display()
        self.state.notify()
        return display

    def presets(self) -> list[dict[str, Any]]:
        return preset_public()
