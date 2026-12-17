"""BLE 心率广播接收与演示数据源。

支持三类来源：
1. 旧款小米手环（4–7 等）厂商广播：Manufacturer Specific Data，Company ID = 343
   （0x0157），第 4 个字节为心率值（上游 miband-4-to-7 标签的做法）；
2. 广播中携带标准心率服务（0x180D）Service Data 的设备；
3. 新款机型（如小米手环 10）的运动心率广播：扫描到广播 0x180D 的设备后建立
   GATT 连接，订阅 Heart Rate Measurement 特征（0x2A37）的 Notify，并按蓝牙
   规范解析 flags 与心率值（与上游 Tnze/miband-heart-rate “Support MiBand 10”
   的做法一致）。旧款厂商广播仍持续可用，两条路径自动择一生效。
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from typing import Any

from .config import ConfigManager
from .state import AppState

BAND_KEYWORDS = (
    "band", "xiaomi", "mi smart", "redmi", "amazfit", "zepp",
    "小米", "手环", "haylou", "miband",
)

HRS_UUID = "0000180d-0000-1000-8000-00805f9b34fb"
HRM_UUID = "00002a37-0000-1000-8000-00805f9b34fb"
_HRS_UUID_HEX = "0000180d00001000800000805f9b34fb"

GATT_CONNECT_TIMEOUT = 10.0   # 连接标准心率服务的超时时间（秒）
GATT_RETRY_COOLDOWN = 10.0    # 连接失败后同一设备的冷却时间（秒）
GATT_RECONNECT_DELAY = 2.0    # 连接断开后重新扫描前的短暂等待（秒）


def _uuid_hex(value: Any) -> str:
    """把 UUID 规范为 32 位十六进制字符串（无连字符、小写）；兼容 16 位短 UUID。"""
    s = str(value or "").strip().lower().strip("{}")
    if s.startswith("0x"):
        s = s[2:]
    s = s.replace("-", "")
    if len(s) == 4:
        return f"0000{s}00001000800000805f9b34fb"
    return s


def has_hrs_service(service_uuids: Any) -> bool:
    """广播的 Service UUID 列表中是否包含标准心率服务 0x180D。"""
    if not service_uuids:
        return False
    for value in service_uuids:
        if _uuid_hex(value) == _HRS_UUID_HEX:
            return True
    return False


def parse_heart_rate_measurement(data: Any) -> int | None:
    """解析 GATT 心率测量特征（0x2A37）通知数据，返回 bpm 或 None。

    flags（第 1 字节）：
      bit0：心率值格式，0 = uint8，1 = uint16 小端；
      bit1/bit2：传感器接触检测（本函数不展示）；
      bit3/bit4：能量消耗 / RR 间期字段（位于心率值之后，本函数忽略）。
    与上游实现一致，只取心率值并校验合理范围。
    """
    try:
        raw = bytes(data)
    except (TypeError, ValueError):
        return None
    if len(raw) < 2:
        return None
    flags = raw[0]
    if flags & 0x01:
        if len(raw) < 3:
            return None
        bpm = raw[1] | (raw[2] << 8)
    else:
        bpm = raw[1]
    if 25 <= bpm <= 240:
        return bpm
    return None


def parse_heart_rate(mfr_data: Any, service_data: Any = None) -> tuple[int | None, str | None]:
    """从广播数据解析心率，返回 (bpm, kind)。无法解析时返回 (None, None)。"""
    if mfr_data:
        try:
            data = bytes(mfr_data)
        except (TypeError, ValueError):
            data = b""
        if len(data) >= 4:
            bpm = data[3]
            if 25 <= bpm <= 240:
                return bpm, "miband"
    if service_data:
        try:
            items = service_data.items()
        except AttributeError:
            items = []
        for uuid, raw in items:
            if "180d" not in str(uuid).lower():
                continue
            try:
                data = bytes(raw)
            except (TypeError, ValueError):
                continue
            if len(data) >= 2:
                if data[0] & 0x01 and len(data) >= 3:
                    bpm = int.from_bytes(data[1:3], "little")
                else:
                    bpm = data[1]
                if 25 <= bpm <= 240:
                    return bpm, "hrs"
    return None, None


def _is_band_name(name: str) -> bool:
    low = (name or "").lower()
    return any(k in low for k in BAND_KEYWORDS)


class BleReceiver(threading.Thread):
    """在后台 asyncio 线程中持续扫描 BLE 广播。"""

    def __init__(self, config: ConfigManager, state: AppState):
        super().__init__(name="pulsecast-ble-receiver", daemon=True)
        self.cm = config
        self.state = state
        self._stop_event = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._auto_locked: str = ""
        self._last_target: str | None = None
        self._last_accepted: str = ""
        self._last_callback_error = 0.0
        self._scan_started_logged = False
        # 广播 0x180D 的候选设备、旧版厂商广播最近一次有效心率时间、GATT 失败冷却
        self._candidates: dict[str, dict[str, Any]] = {}
        self._last_ad_bpm: dict[str, float] = {}
        self._gatt_fail_until: dict[str, float] = {}

    def stop(self) -> None:
        self._stop_event.set()

    # ------------------------------------------------------------------ 扫描主循环
    def run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._run())
        except Exception as exc:  # noqa: BLE001
            self.state.set_receiver_status("error", f"蓝牙接收异常：{exc}")
            self.state.log("error", f"蓝牙接收线程异常：{exc}")
        finally:
            try:
                pending = asyncio.all_tasks(self._loop)
                for task in pending:
                    task.cancel()
                if pending:
                    self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:
                pass
            try:
                self._loop.close()
            except Exception:
                pass

    async def _run(self) -> None:
        try:
            from bleak import BleakClient, BleakScanner  # type: ignore
        except Exception as exc:  # noqa: BLE001
            msg = "缺少 bleak 依赖，无法接收蓝牙广播。请运行“安装依赖.bat”后重启。"
            self.state.set_receiver_status("error", msg)
            self.state.log("error", f"{msg}（{exc}）")
            return

        attempts = 0
        while not self._stop_event.is_set():
            if self.cm.get()["receiver"].get("demo_mode"):
                return
            scanner = None
            candidate: dict[str, Any] | None = None
            failed = False
            try:
                scanner = BleakScanner(detection_callback=self._on_advertisement)
                await scanner.start()
                attempts = 0
                self.state.set_receiver_status("scanning", "正在扫描附近的小米手环广播…")
                if not self._scan_started_logged:
                    self.state.log("info", "蓝牙扫描已启动，正在监听手环广播（请确保手环已开启心率广播）")
                    self._scan_started_logged = True
                while not self._stop_event.is_set():
                    if self.cm.get()["receiver"].get("demo_mode"):
                        break
                    candidate = self._pick_gatt_candidate()
                    if candidate is not None:
                        break
                    await asyncio.sleep(0.2)
            except Exception as exc:  # noqa: BLE001
                failed = True
                attempts += 1
                msg = f"蓝牙扫描启动失败：{exc}"
                self.state.set_receiver_status("error", msg)
                if attempts == 1 or attempts % 10 == 0:
                    self.state.log("error", f"{msg}；将自动重试（请检查系统蓝牙是否开启）")
                for _ in range(25):
                    if self._stop_event.is_set():
                        break
                    await asyncio.sleep(0.1)
            finally:
                if scanner is not None:
                    try:
                        await scanner.stop()
                    except Exception:
                        pass

            if self._stop_event.is_set() or self.cm.get()["receiver"].get("demo_mode"):
                return
            if failed or candidate is None:
                continue
            # 扫描已停止，避免与 GATT 连接争用蓝牙射频；断开后自动回到扫描阶段
            await self._gatt_session(BleakClient, candidate)

    # ------------------------------------------------------------------ 标准心率服务（GATT）
    def _pick_gatt_candidate(self) -> dict[str, Any] | None:
        """从广播 0x180D 的设备中选出应建立连接的一台；无合适设备时返回 None。"""
        cfg = self.cm.get()["receiver"]
        if cfg.get("demo_mode"):
            return None
        target = cfg.get("mac") or ""
        now = time.time()
        # 自动识别模式已锁定在旧版广播设备时，不再另连其他设备
        if not target and self._auto_locked:
            return None
        best: dict[str, Any] | None = None
        best_score: tuple[int, int] | None = None
        for addr, info in list(self._candidates.items()):
            if now - info["seen"] > 10.0:
                self._candidates.pop(addr, None)
                continue
            fail_until = self._gatt_fail_until.get(addr, 0.0)
            if now < fail_until:
                continue
            if fail_until:
                self._gatt_fail_until.pop(addr, None)
            if target and addr != target:
                continue
            # 仍能通过旧版厂商广播持续给出有效心率时，无需建立 GATT 连接
            if now - self._last_ad_bpm.get(addr, 0.0) < 5.0:
                continue
            is_band = bool(info.get("band_name") or info.get("is_xiaomi"))
            # 自动识别时先观察一小段时间：手环 1 秒（避免刚收到单个广播包就抢连），
            # 普通标准心率设备 3 秒（优先等待附近的小米手环）
            if not target:
                age = now - info["first_seen"]
                if age < (1.0 if is_band else 3.0):
                    continue
            rssi = info.get("rssi")
            score = (1 if is_band else 0, int(rssi) if rssi is not None else -999)
            if best_score is None or score > best_score:
                best, best_score = info, score
        return best

    async def _gatt_session(self, client_cls: Any, candidate: dict[str, Any]) -> None:
        """连接设备、订阅 0x2A37 通知并持续接收，直至断开、超时或停止。"""
        address = str(candidate.get("address") or "")
        label = candidate.get("name") or ("小米手环" if candidate.get("is_xiaomi") else "蓝牙心率设备")
        is_xiaomi = bool(candidate.get("is_xiaomi"))
        client = None
        connected = False
        failed = False
        last_notify = [0.0]
        stale_seconds = float(self.cm.get()["receiver"].get("stale_seconds", 30))
        silence_limit = max(45.0, stale_seconds * 2.0)

        def _on_notify(_sender: Any, data: Any) -> None:
            try:
                bpm = parse_heart_rate_measurement(data)
                if bpm is None:
                    return
                last_notify[0] = time.time()
                self._deliver_bpm(bpm, address, label, is_xiaomi)
            except Exception as exc:  # noqa: BLE001
                now = time.time()
                if now - self._last_callback_error > 10:
                    self._last_callback_error = now
                    self.state.log("warn", f"解析心率通知时出错：{exc}")

        try:
            self.state.set_receiver_status("scanning", f"发现 {label}，正在连接标准心率服务…")
            self.state.log("info", f"发现支持标准心率服务（0x180D）的设备：{label}（{address}），正在连接…")
            client = client_cls(candidate.get("device") or address, timeout=GATT_CONNECT_TIMEOUT)
            await client.connect()
            connected = True
            if self._stop_event.is_set():
                return
            self.state.set_receiver_status("scanning", f"已连接 {label}，等待心率通知…")
            await client.start_notify(HRM_UUID, _on_notify)
            if self._stop_event.is_set():
                return
            self.state.log("success", f"已连接 {label}（{address}）的标准心率服务，正在接收心率通知")
            last_notify[0] = time.time()
            while not self._stop_event.is_set():
                if self.cm.get()["receiver"].get("demo_mode"):
                    break
                if not bool(getattr(client, "is_connected", False)):
                    break
                if last_notify[0] and time.time() - last_notify[0] > silence_limit:
                    self.state.log("warn", f"超过 {int(silence_limit)} 秒未收到 {label} 的心率通知，重新扫描连接")
                    break
                await asyncio.sleep(0.25)
        except Exception as exc:  # noqa: BLE001
            failed = True
            if not self._stop_event.is_set():
                self._gatt_fail_until[address] = time.time() + GATT_RETRY_COOLDOWN
                self.state.log("warn", f"连接 {label}（{address}）的标准心率服务失败：{exc}；稍后重试")
        finally:
            if client is not None:
                try:
                    if bool(getattr(client, "is_connected", False)):
                        try:
                            await client.stop_notify(HRM_UUID)
                        except Exception:
                            pass
                        await client.disconnect()
                except Exception:
                    pass
            if connected and not failed and not self._stop_event.is_set():
                self._gatt_fail_until[address] = max(
                    self._gatt_fail_until.get(address, 0.0), time.time() + GATT_RECONNECT_DELAY
                )
                if not self.cm.get()["receiver"].get("demo_mode"):
                    self.state.log("info", f"与 {label} 的连接已断开，正在重新扫描…")

    # ------------------------------------------------------------------ 广播回调
    def _on_advertisement(self, device: Any, adv: Any) -> None:
        try:
            self._process(device, adv)
        except Exception as exc:  # noqa: BLE001
            now = time.time()
            if now - self._last_callback_error > 10:
                self._last_callback_error = now
                self.state.log("warn", f"解析蓝牙广播时出错：{exc}")

    def _process(self, device: Any, adv: Any) -> None:
        address = str(getattr(device, "address", "") or "").upper()
        adv_name = getattr(adv, "local_name", None) or ""
        name = str(getattr(device, "name", None) or adv_name or "").strip()
        rssi = getattr(adv, "rssi", None)
        md = getattr(adv, "manufacturer_data", None) or {}
        sd = getattr(adv, "service_data", None) or {}
        mfr = md.get(343) if hasattr(md, "get") else None
        if mfr is None and hasattr(md, "get"):
            mfr = md.get("343")
        bpm, kind = parse_heart_rate(mfr, sd)
        is_xiaomi = mfr is not None
        has_hrs = has_hrs_service(getattr(adv, "service_uuids", None))
        now = time.time()

        if address and has_hrs:
            prev = self._candidates.get(address)
            self._candidates[address] = {
                "address": address,
                "device": device,
                "name": name,
                "rssi": rssi,
                "is_xiaomi": is_xiaomi,
                "band_name": _is_band_name(name),
                "first_seen": prev["first_seen"] if prev else now,
                "seen": now,
            }
            if len(self._candidates) > 64:
                for addr in list(self._candidates):
                    if now - self._candidates[addr]["seen"] > 10.0:
                        self._candidates.pop(addr, None)

        # 只记录可能相关的心率设备，避免设备列表被电视、耳机等刷屏
        if address and (is_xiaomi or bpm is not None or has_hrs or _is_band_name(name)):
            label = name or ("小米手环" if is_xiaomi else "蓝牙心率设备")
            self.state.upsert_device(address, label, rssi, bool(is_xiaomi), bool(bpm is not None or has_hrs))

        if bpm is None or not address:
            return
        self._last_ad_bpm[address] = now
        label = name or ("小米手环" if is_xiaomi else "蓝牙心率设备")
        self._deliver_bpm(bpm, address, label, is_xiaomi)

    def _deliver_bpm(self, bpm: int, address: str, label: str, is_xiaomi: bool = False) -> None:
        """按目标设备（自动/指定 MAC）过滤并写入一次有效心率。"""
        if not address or self._stop_event.is_set():
            return
        cfg = self.cm.get()["receiver"]
        if cfg.get("demo_mode"):
            return
        target = cfg.get("mac") or ""
        if target:
            if self._last_target != target:
                self._last_target = target
                self._auto_locked = ""
            if address != target:
                return
            auto = False
        else:
            if self._last_target not in (None, ""):
                self._auto_locked = ""
            self._last_target = ""
            if not self._auto_locked:
                self._auto_locked = address
            elif self._auto_locked != address:
                return
            auto = True

        label = label or ("小米手环" if is_xiaomi else "蓝牙心率设备")
        if self._last_accepted != address:
            self._last_accepted = address
            mode = "自动识别" if auto else "指定设备"
            self.state.log("info", f"目标设备已锁定：{label}（{address} · {mode}）")
        self.state.push_bpm(bpm, "ble", label, address, demo=False)


class DemoSimulator(threading.Thread):
    """演示模式：生成平滑、可信的模拟心率，便于调试页面与 OBS 场景。"""

    def __init__(self, state: AppState):
        super().__init__(name="pulsecast-demo-simulator", daemon=True)
        self.state = state
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        self.state.log("info", "演示模式已开启：正在生成模拟心率数据（不会接收真实蓝牙广播）")
        t0 = time.time()
        while not self._stop_event.is_set():
            t = time.time() - t0
            bpm = 74 + 6 * math.sin(t / 5.2) + 3 * math.sin(t / 1.7) + 22 * max(0.0, math.sin(t / 4.2 - 0.8)) ** 2
            bpm_int = int(round(bpm))
            self.state.push_bpm(max(52, min(130, bpm_int)), "demo", "演示数据", "DEMO", demo=True)
            if self._stop_event.wait(1.0):
                break
