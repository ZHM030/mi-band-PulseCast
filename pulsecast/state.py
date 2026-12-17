"""线程安全的运行状态、会话统计、日志与设备发现列表。"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

# 实时心率曲线展示窗口（秒）、内存保留时长（略大于展示窗口）与最大采样点数
HISTORY_WINDOW = 60.0
HISTORY_RETENTION = 90.0
HISTORY_MAX_POINTS = 360


class AppState:
    """被 GUI、BLE 接收线程、HTTP 线程共同访问的共享状态。

    通过 Condition 的版本号通知 SSE 客户端：任何需要推送到页面的变化都会
    让 version 自增并唤醒等待者；设备发现列表与日志不触发页面推送。
    """

    def __init__(self, stale_seconds: int = 30, log_capacity: int = 800, live_hr_log: bool = False):
        self.cond = threading.Condition(threading.RLock())
        self.version = 0
        # 是否逐条记录“实时接收到心率数据”日志；默认关闭，避免高频心率淹没关键事件
        self.log_live_hr: bool = bool(live_hr_log)

        self.bpm: int | None = None
        self.last_update: float = 0.0
        self.source: str = ""                 # "ble" / "demo" / ""
        self.device_name: str = ""
        self.device_address: str = ""
        self.demo: bool = False

        self.receiver_state: str = "stopped"  # stopped | scanning | receiving | stale | error
        self.receiver_message: str = "接收已停止"
        self.stale_seconds: int = max(5, min(60, int(stale_seconds)))

        self.http_running: bool = False
        self.http_port: int = 3030
        self.http_error: str = ""
        self.feed_running: bool = False
        self.feed_enabled: bool = True
        self.feed_port: int = 2548
        self.feed_error: str = ""

        self.stats_count: int = 0
        self.stats_sum: int = 0
        self.stats_max: int | None = None
        self.stats_min: int | None = None

        # 实时心率曲线采样：(unix 时间戳, bpm)，按时间升序，仅保留最近一段时间
        self.hr_history: deque[tuple[float, int]] = deque(maxlen=HISTORY_MAX_POINTS)

        self.devices: dict[str, dict[str, Any]] = {}
        self.logs: deque[dict[str, Any]] = deque(maxlen=log_capacity)
        self._log_seq = 0

        self._stop_event = threading.Event()
        self._watcher = threading.Thread(target=self._watch_stale, name="pulsecast-stale-watcher", daemon=True)
        self._watcher.start()

    # ------------------------------------------------------------------ 内部工具
    def _bump(self) -> None:
        """调用方需持有 cond 锁。"""
        self.version += 1
        self.cond.notify_all()

    def _is_live_locked(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return (
            self.receiver_state == "receiving"
            and self.bpm is not None
            and self.last_update > 0
            and (now - self.last_update) <= self.stale_seconds
        )

    def is_live(self) -> bool:
        with self.cond:
            return self._is_live_locked()

    @staticmethod
    def _age(now: float, ts: float) -> float:
        return round(max(0.0, now - ts), 1) if ts else 0.0

    # ------------------------------------------------------------------ 日志
    def log(self, level: str, message: str) -> None:
        """level: info | success | warn | error。"""
        now = time.time()
        with self.cond:
            self._log_seq += 1
            entry = {
                "id": self._log_seq,
                "ts": now,
                "time": time.strftime("%H:%M:%S", time.localtime(now)),
                "level": level,
                "message": str(message),
            }
            self.logs.append(entry)

    def get_new_logs(self, after_id: int = 0) -> list[dict[str, Any]]:
        with self.cond:
            return [dict(item) for item in self.logs if item["id"] > after_id]

    def get_logs(self) -> list[dict[str, Any]]:
        with self.cond:
            return [dict(item) for item in self.logs]

    # ------------------------------------------------------------------ 状态写入
    def set_live_hr_log(self, enabled: bool) -> None:
        with self.cond:
            self.log_live_hr = bool(enabled)

    def set_stale_seconds(self, seconds: int) -> None:
        seconds = max(5, min(60, int(seconds)))
        with self.cond:
            if seconds != self.stale_seconds:
                self.stale_seconds = seconds
                self._bump()

    def set_receiver_status(self, state: str, message: str) -> None:
        with self.cond:
            if state != self.receiver_state or message != self.receiver_message:
                self.receiver_state = state
                self.receiver_message = message
                self._bump()

    def set_http_status(self, running: bool, port: int, error: str = "") -> None:
        with self.cond:
            changed = (running, port, error) != (self.http_running, self.http_port, self.http_error)
            self.http_running, self.http_port, self.http_error = running, port, error
            if changed:
                self._bump()

    def set_feed_status(self, running: bool, port: int, enabled: bool, error: str = "") -> None:
        with self.cond:
            changed = (running, port, enabled, error) != (
                self.feed_running, self.feed_port, self.feed_enabled, self.feed_error
            )
            self.feed_running, self.feed_port, self.feed_enabled, self.feed_error = running, port, enabled, error
            if changed:
                self._bump()

    def reset_stats(self) -> None:
        with self.cond:
            self.stats_count = 0
            self.stats_sum = 0
            self.stats_max = None
            self.stats_min = None
            self._bump()

    def clear_data(self) -> None:
        """手动停止时清空实时数值，让页面与兼容源立即回到待机状态。"""
        with self.cond:
            self.bpm = None
            self.last_update = 0.0
            self.source = ""
            self.demo = False
            self.receiver_state = "stopped"
            self.receiver_message = "接收已停止"
            self.hr_history.clear()
            self._bump()

    def _record_history_locked(self, now: float, bpm: int) -> None:
        """记录一次有效心率采样并丢弃过旧数据。调用方需持有 cond 锁。"""
        self.hr_history.append((now, bpm))
        cutoff = now - HISTORY_RETENTION
        while self.hr_history and self.hr_history[0][0] < cutoff:
            self.hr_history.popleft()

    def push_bpm(self, bpm: int, source: str, device_name: str = "", device_address: str = "", demo: bool = False) -> None:
        try:
            value = int(bpm)
        except (TypeError, ValueError):
            return
        if not (20 <= value <= 260):
            self.log("warn", f"忽略异常心率值：{value}")
            return
        now = time.time()
        with self.cond:
            was_live = self._is_live_locked(now)
            had_previous = self.bpm is not None
            self.bpm = value
            self.last_update = now
            self.source = source
            self.device_name = device_name or ("演示数据" if source == "demo" else "小米手环")
            self.device_address = device_address
            self.demo = bool(demo)
            self.receiver_state = "receiving"
            if source == "demo":
                self.receiver_message = "演示模式 · 正在输出模拟心率"
            else:
                self.receiver_message = f"已接收心率 · {self.device_name}"
            self.stats_count += 1
            self.stats_sum += value
            self.stats_max = value if self.stats_max is None else max(self.stats_max, value)
            self.stats_min = value if self.stats_min is None else min(self.stats_min, value)
            self._record_history_locked(now, value)
            if self.log_live_hr:
                self.log("info", f"实时接收到心率数据：{value} BPM（{self.device_name}）")
            if not had_previous:
                self.log("success", f"已收到首个心率数据：{value} BPM（{self.device_name}）")
            elif not was_live:
                self.log("success", f"心率信号已恢复：{value} BPM（{self.device_name}）")
            self._bump()

    # ------------------------------------------------------------------ 设备列表
    def upsert_device(self, address: str, name: str, rssi: int | None, is_xiaomi: bool, has_hr: bool) -> None:
        if not address:
            return
        now = time.time()
        with self.cond:
            prev = self.devices.get(address)
            entry = prev or {"address": address, "name": "", "rssi": None, "xiaomi": False, "hr": False, "first_seen": now}
            old_name = entry["name"]
            if name and (not old_name or name != "未知设备"):
                entry["name"] = name
            if rssi is not None:
                entry["rssi"] = int(rssi)
            entry["xiaomi"] = bool(entry["xiaomi"] or is_xiaomi)
            entry["hr"] = bool(has_hr or entry["hr"])
            entry["last_seen"] = now
            is_new_xiaomi = bool(is_xiaomi and not prev and (entry["name"] or "小米手环"))
            self.devices[address] = entry
            if is_new_xiaomi:
                label = entry["name"] or "小米手环"
                self.log("info", f"发现小米手环广播：{label}（{address}）")

    def clear_devices(self) -> None:
        with self.cond:
            self.devices.clear()

    def list_devices(self) -> list[dict[str, Any]]:
        now = time.time()
        with self.cond:
            items = []
            for d in self.devices.values():
                # 超过 45 秒未再出现的设备不展示，避免列表长期堆积
                if now - d.get("last_seen", 0) > 45:
                    continue
                items.append({
                    "address": d["address"],
                    "name": d["name"] or "未知设备",
                    "rssi": d["rssi"],
                    "xiaomi": d["xiaomi"],
                    "hr": d["hr"],
                    "age": self._age(now, d.get("last_seen", 0)),
                })
        items.sort(key=lambda x: (not x["hr"], not x["xiaomi"], -(x["rssi"] if x["rssi"] is not None else -999), x["name"]))
        return items

    # ------------------------------------------------------------------ 快照与通知
    def snapshot(self, display: dict[str, Any] | None = None, include_devices: bool = False) -> dict[str, Any]:
        now = time.time()
        with self.cond:
            live = self._is_live_locked(now)
            age = self._age(now, self.last_update) if self.last_update else None
            window_start = now - HISTORY_WINDOW
            history = [[round(ts, 2), bpm] for ts, bpm in self.hr_history if ts >= window_start]
            data: dict[str, Any] = {
                "version": self.version,
                "bpm": self.bpm,
                "live": live,
                "stale": bool(self.bpm is not None and not live),
                "demo": self.demo,
                "source": self.source,
                "deviceName": self.device_name,
                "deviceAddress": self.device_address,
                "age": age,
                "serverTime": round(now, 3),
                "historyWindow": HISTORY_WINDOW,
                "history": history,
                "stats": {
                    "count": self.stats_count,
                    "max": self.stats_max,
                    "min": self.stats_min,
                    "avg": round(self.stats_sum / self.stats_count, 1) if self.stats_count else None,
                },
                "receiver": {"state": self.receiver_state, "message": self.receiver_message},
                "server": {
                    "httpRunning": self.http_running,
                    "httpPort": self.http_port,
                    "httpError": self.http_error,
                    "feedRunning": self.feed_running,
                    "feedEnabled": self.feed_enabled,
                    "feedPort": self.feed_port,
                    "feedError": self.feed_error,
                    "url": f"http://127.0.0.1:{self.http_port}/",
                    "editorUrl": f"http://127.0.0.1:{self.http_port}/editor",
                    "feedUrl": f"http://localhost:{self.feed_port}/",
                },
                "staleSeconds": self.stale_seconds,
            }
            if display is not None:
                data["display"] = display
            if include_devices:
                data["devices"] = None  # 在锁外填充，避免嵌套调用
        if include_devices:
            data["devices"] = self.list_devices()
        return data

    def notify(self) -> None:
        """外部修改（如页面保存显示配置）后通知所有 SSE 客户端刷新。"""
        with self.cond:
            self._bump()

    def wait_for_change(self, last_version: int, timeout: float = 20.0) -> int:
        with self.cond:
            if self.version == last_version:
                self.cond.wait(timeout)
            return self.version

    def shutdown(self) -> None:
        self._stop_event.set()
        with self.cond:
            self._bump()

    # ------------------------------------------------------------------ 超时监测
    def _watch_stale(self) -> None:
        while not self._stop_event.wait(0.4):
            timed_out = False
            with self.cond:
                if (
                    self.receiver_state == "receiving"
                    and self.bpm is not None
                    and not self._is_live_locked()
                ):
                    self.receiver_state = "stale"
                    self.receiver_message = "信号中断，正在等待下一次广播…"
                    self._bump()
                    timed_out = True
            if timed_out:
                self.log("warn", f"超过 {self.stale_seconds} 秒未收到心率数据，信号已中断")
