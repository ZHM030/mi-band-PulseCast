"""运动记录：分组预设、心率源接口、会话统计与历史报告持久化。

设计要点：
- 心率数据通过 ``HeartRateSource`` 协议读取（默认接入现有 ``AppState``），
  无数据源时可用 ``NullHeartRateSource`` 占位或自行实现 ``read()`` 接入。
- 统计在后台线程按固定周期采样，不依赖 GUI 是否可见；GUI/HTTP 都可读取实时预览。
- 报告计算（热量、心率区间、有氧/无氧训练效果、运动负荷与趋势）全部在
  ``WorkoutManager`` 内完成，报告以 JSON 保存在配置文件同目录的
  ``workout_history.json``。
"""

from __future__ import annotations

import copy
import json
import math
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Protocol

# --------------------------------------------------------------------------- 预设
WORKOUT_GROUPS: list[dict[str, Any]] = [
    {"id": "game", "label": "游戏", "hint": "对战、沉浸体验与直播互动", "color": "#55A8FF"},
    {"id": "sport", "label": "运动", "hint": "健身房、居家与户外训练", "color": "#35D6A2"},
]

WORKOUT_PRESETS: list[dict[str, Any]] = [
    # 游戏
    {"id": "fps", "group": "game", "label": "FPS游戏", "hint": "战术射击 · 低中强度", "met": 2.2, "color": "#FF7A59"},
    {"id": "vr", "group": "game", "label": "VR游戏", "hint": "全身沉浸 · 中强度", "met": 4.0, "color": "#A78BFA"},
    {"id": "beat_saber", "group": "game", "label": "节奏光剑", "hint": "高频挥砍 · 中高强度", "met": 5.5, "color": "#FF4D6D"},
    {"id": "single", "group": "game", "label": "单机游戏", "hint": "剧情探索 · 低强度", "met": 1.5, "color": "#7C8BA8"},
    {"id": "rhythm", "group": "game", "label": "音乐游戏", "hint": "节奏打击 · 中强度", "met": 3.0, "color": "#FFB43D"},
    {"id": "stream", "group": "game", "label": "日常直播", "hint": "互动直播 · 低强度", "met": 1.8, "color": "#3D9BFF"},
    # 运动
    {"id": "indoor_fitness", "group": "sport", "label": "室内健身", "hint": "力量与循环训练", "met": 5.0, "color": "#35D6A2"},
    {"id": "free", "group": "sport", "label": "自由活动", "hint": "综合日常活动", "met": 3.5, "color": "#55A8FF"},
    {"id": "treadmill", "group": "sport", "label": "跑步机", "hint": "匀速 / 间歇跑", "met": 7.0, "color": "#FF9F43"},
    {"id": "spin", "group": "sport", "label": "室内单车", "hint": "踏频与耐力", "met": 7.5, "color": "#22C7C7"},
    {"id": "rowing", "group": "sport", "label": "划船机", "hint": "全身拉划", "met": 7.0, "color": "#C39BFF"},
    {"id": "elliptical", "group": "sport", "label": "椭圆机", "hint": "低冲击有氧", "met": 6.0, "color": "#4FD1C5"},
    {"id": "jump_rope", "group": "sport", "label": "跳绳", "hint": "高频率燃脂", "met": 8.0, "color": "#FF6B9A"},
    {"id": "yoga", "group": "sport", "label": "瑜伽拉伸", "hint": "柔韧与呼吸", "met": 2.5, "color": "#9BE37A"},
]

PRESET_MAP: dict[str, dict[str, Any]] = {p["id"]: p for p in WORKOUT_PRESETS}
GROUP_MAP: dict[str, dict[str, Any]] = {g["id"]: g for g in WORKOUT_GROUPS}

DEFAULT_PROFILE: dict[str, Any] = {"age": 30, "height_cm": 170, "weight_kg": 65, "rest_hr": 60}
PROFILE_RANGES: dict[str, tuple[float, float]] = {
    "age": (10, 90),
    "height_cm": (120, 230),
    "weight_kg": (30, 200),
    "rest_hr": (35, 100),
}
PROFILE_LABELS: dict[str, tuple[str, str]] = {
    "age": ("年龄", "岁"),
    "height_cm": ("身高", "cm"),
    "weight_kg": ("体重", "kg"),
    "rest_hr": ("静息心率", "BPM"),
}

# 五个心率区间（与手环 App 一致），比例针对最大心率 HRmax = 220 - 年龄。
# 低于 60% HRmax 的心率统一归入热身区，保证有效心率均能归类。
ZONES: list[dict[str, str]] = [
    {"id": "warmup", "label": "热身", "color": "#8B7CFF"},
    {"id": "fatburn", "label": "燃脂", "color": "#3D9BFF"},
    {"id": "aerobic", "label": "有氧", "color": "#2EE59D"},
    {"id": "anaerobic", "label": "无氧", "color": "#FFB43D"},
    {"id": "extreme", "label": "极限", "color": "#FF5470"},
]
ZONE_COLORS: dict[str, str] = {z["id"]: z["color"] for z in ZONES}

MIN_BPM = 25
MAX_BPM = 260
MAX_RECORDS = 100
TIMELINE_POINTS = 90
MIN_LIVE_SECONDS = 0.25


def preset_public() -> dict[str, Any]:
    """返回给界面使用的预设分组与列表。"""
    return {
        "groups": copy.deepcopy(WORKOUT_GROUPS),
        "presets": copy.deepcopy(WORKOUT_PRESETS),
        "profile": dict(DEFAULT_PROFILE),
    }


def get_preset(preset_id: str) -> dict[str, Any] | None:
    return PRESET_MAP.get(str(preset_id or ""))


def group_of(preset: dict[str, Any]) -> dict[str, Any]:
    return GROUP_MAP.get(preset.get("group", ""), WORKOUT_GROUPS[0])


def _clamp(value: float, lo: float, hi: float) -> float:
    return lo if value < lo else hi if value > hi else value


def format_duration(seconds: float) -> str:
    """把秒数格式化为 MM:SS（超过 1 小时为 HH:MM:SS）。"""
    total = max(0, int(round(float(seconds or 0))))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def format_timer(seconds: float) -> str:
    """固定时:分:秒，供计时器显示。"""
    total = max(0, int(float(seconds or 0)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


# --------------------------------------------------------------------------- 区间与指标
def validate_profile(raw: dict[str, Any] | None, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """校验个人参数（年龄、身高、体重、静息心率），非法值抛出带说明的 ValueError。"""
    merged = dict(DEFAULT_PROFILE)
    if isinstance(base, dict):
        merged.update({k: v for k, v in base.items() if k in PROFILE_RANGES})
    src = raw if isinstance(raw, dict) else {}
    for key, (lo, hi) in PROFILE_RANGES.items():
        if key not in src:
            continue
        label, unit = PROFILE_LABELS[key]
        value = src[key]
        if isinstance(value, bool) or value is None:
            raise ValueError(f"{label}必须是有效数字")
        try:
            num = float(str(value).strip())
        except (TypeError, ValueError):
            raise ValueError(f"{label}必须是数字")
        if not math.isfinite(num):
            raise ValueError(f"{label}必须是有效数字")
        if num < lo or num > hi:
            raise ValueError(f"{label}需在 {lo:g}–{hi:g} {unit} 之间")
        if key == "weight_kg":
            merged[key] = round(num, 1)
        else:
            if abs(num - round(num)) > 1e-6:
                raise ValueError(f"{label}需为整数（单位：{unit}）")
            merged[key] = int(round(num))
    limits = profile_limits(merged)
    merged["rest_hr"] = limits["rest_hr"]  # 保证静息心率低于最大心率安全值
    return {k: merged[k] for k in DEFAULT_PROFILE}


def bmi_category(bmi: float) -> str:
    """按中国成人 BMI 参考区间给出体型分类。"""
    if bmi < 18.5:
        return "偏瘦"
    if bmi < 24.0:
        return "正常"
    if bmi < 28.0:
        return "超重"
    return "肥胖"


def profile_limits(profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """把个人参数规整为心率区间与热量计算所需的限值。"""
    raw = dict(DEFAULT_PROFILE)
    if isinstance(profile, dict):
        raw.update(profile)
    try:
        age = int(round(float(raw.get("age", 30))))
    except (TypeError, ValueError):
        age = 30
    try:
        height = float(raw.get("height_cm", 170))
    except (TypeError, ValueError):
        height = 170.0
    try:
        weight = float(raw.get("weight_kg", 65))
    except (TypeError, ValueError):
        weight = 65.0
    try:
        rest = int(round(float(raw.get("rest_hr", 60))))
    except (TypeError, ValueError):
        rest = 60
    age = max(10, min(90, age))
    height = max(120.0, min(230.0, height))
    weight = max(30.0, min(200.0, weight))
    hrmax = 220 - age
    rest = max(35, min(min(100, hrmax - 25), rest))
    bmi = round(weight / ((height / 100.0) ** 2), 1)
    return {
        "age": age,
        "height_cm": round(height, 1),
        "weight_kg": round(weight, 1),
        "rest_hr": rest,
        "hrmax": hrmax,
        "bmi": bmi,
        "lows": zone_bounds(hrmax),
    }


def zone_bounds(hrmax: int) -> list[int]:
    """五个区间的低端心率阈值：[50%, 60%, 70%, 80%, 90%] × HRmax（四舍五入）。"""
    return [int(round(f * hrmax)) for f in (0.5, 0.6, 0.7, 0.8, 0.9)]


def zone_index(bpm: int, hrmax: int) -> int:
    """返回 0–4 的区间索引；低于 60% HRmax 计入热身区。"""
    lows = zone_bounds(hrmax)
    if bpm < lows[1]:
        return 0
    if bpm < lows[2]:
        return 1
    if bpm < lows[3]:
        return 2
    if bpm < lows[4]:
        return 3
    return 4


def zone_ranges(hrmax: int) -> list[dict[str, Any]]:
    """返回与 ZONES 顺序对应的区间范围，供报告和界面展示。"""
    lows = zone_bounds(hrmax)
    texts = (
        f"<{lows[1]} bpm",
        f"{lows[1]}-{lows[2] - 1} bpm",
        f"{lows[2]}-{lows[3] - 1} bpm",
        f"{lows[3]}-{lows[4] - 1} bpm",
        f"\u2265{lows[4]} bpm",
    )
    out: list[dict[str, Any]] = []
    for i, z in enumerate(ZONES):
        out.append({
            "id": z["id"],
            "label": z["label"],
            "color": z["color"],
            "range": texts[i],
            "lowBpm": 0 if i == 0 else lows[i],
            "highBpm": None if i == 4 else lows[i + 1] - 1,
        })
    return out


def zone_for_bpm(bpm: int | None, hrmax: int) -> dict[str, Any] | None:
    """返回某个心率所属区间（含标签与颜色），bpm 为空时返回 None。"""
    if bpm is None:
        return None
    idx = zone_index(int(bpm), hrmax)
    z = ZONES[idx]
    return {"index": idx, "id": z["id"], "label": z["label"], "color": z["color"]}


def kcal_per_second(bpm: int, preset: dict[str, Any], limits: dict[str, Any]) -> float:
    """按预设 MET 估算热量，并按当前心率相对强度修正（千卡/秒）。"""
    met = float(preset.get("met", 3.0))
    base_per_min = met * 3.5 * float(limits["weight_kg"]) / 200.0
    reference = max(1.0, 0.62 * float(limits["hrmax"]))
    intensity = _clamp(float(bpm) / reference, 0.55, 1.75)
    return base_per_min * intensity / 60.0


def trimp_per_second(bpm: int, limits: dict[str, Any]) -> tuple[float, float]:
    """Banister TRIMP（男）每秒增量与心率储备比 HRr。"""
    span = max(1, int(limits["hrmax"]) - int(limits["rest_hr"]))
    hrr = _clamp((float(bpm) - float(limits["rest_hr"])) / span, 0.0, 1.0)
    return hrr * 0.64 * math.exp(1.92 * hrr) / 60.0, hrr


def anaerobic_per_second(hrr: float) -> float:
    """高强度心率储备累计量（用于无氧训练效果），与 HRr 的三次方成正比。"""
    return (max(0.0, min(1.0, hrr)) ** 3) * 3.0 / 60.0


LOAD_LEVELS: list[tuple[float, str, str]] = [
    (15.0, "轻度", "#55A8FF"),
    (40.0, "适中", "#35D6A2"),
    (80.0, "较高", "#FFC857"),
    (130.0, "偏高", "#FF8A4C"),
    (float("inf"), "高负荷", "#FF4D6D"),
]

TE_LEVELS: list[tuple[float, str, str]] = [
    (1.5, "轻微活动", "#8492AA"),
    (2.5, "维持体能", "#55A8FF"),
    (3.5, "提升体能", "#35D6A2"),
    (4.5, "高效提升", "#FFC857"),
    (float("inf"), "极限挑战", "#FF4D6D"),
]


def load_level(load: float) -> dict[str, str]:
    for limit, label, color in LOAD_LEVELS:
        if load < limit:
            return {"label": label, "color": color}
    return {"label": LOAD_LEVELS[-1][1], "color": LOAD_LEVELS[-1][2]}


def te_level(te: float) -> dict[str, str]:
    for limit, label, color in TE_LEVELS:
        if te < limit:
            return {"label": label, "color": color}
    return {"label": TE_LEVELS[-1][1], "color": TE_LEVELS[-1][2]}


def _downsample(samples: list[tuple[float, int]], max_points: int = TIMELINE_POINTS) -> list[dict[str, Any]]:
    """按时间均值把采样点压缩到不超过 max_points，供心率曲线展示与存储。"""
    if not samples:
        return []
    if len(samples) <= max_points:
        return [{"t": round(float(t), 1), "bpm": int(round(b))} for t, b in samples]
    out: list[dict[str, Any]] = []
    n = len(samples)
    for i in range(max_points):
        a = int(i * n / max_points)
        b = max(a + 1, int((i + 1) * n / max_points))
        chunk = samples[a:b]
        t = sum(x[0] for x in chunk) / len(chunk)
        bpm = sum(x[1] for x in chunk) / len(chunk)
        out.append({"t": round(float(t), 1), "bpm": int(round(bpm))})
    out[-1] = {"t": round(float(samples[-1][0]), 1), "bpm": int(round(samples[-1][1]))}
    return out


# --------------------------------------------------------------------------- 心率源接口
class HeartRateSource(Protocol):
    """可扩展的心率数据源接口：实现 read() 即可接入运动记录。

    read() 返回 ``(bpm, live, source_label)``：
    - bpm: 当前心率整数，暂无数据时为 None；
    - live: 数据是否实时有效（过期数据应为 False）；
    - source_label: 数据来源说明（如设备名），用于报告备注。
    """

    def read(self) -> tuple[int | None, bool, str]:  # pragma: no cover - 协议定义
        ...


class NullHeartRateSource:
    """占位数据源：始终没有有效心率，用于尚未接入真实来源时预览界面。"""

    def read(self) -> tuple[int | None, bool, str]:
        return None, False, ""


class StateHeartRateSource:
    """接入现有 PulseCast 状态（BLE 手环广播或演示数据）。"""

    def __init__(self, state: Any):
        self.state = state

    def read(self) -> tuple[int | None, bool, str]:
        snap = self.state.snapshot()
        live = bool(snap.get("live"))
        bpm = snap.get("bpm") if live else None
        label = str(snap.get("deviceName") or "")
        if live and bpm is not None:
            try:
                value = int(bpm)
            except (TypeError, ValueError):
                return None, False, label
            return value, True, label
        return None, False, label


# --------------------------------------------------------------------------- 历史记录管理
class WorkoutManager:
    """管理运动记录会话、实时预览与历史报告。"""

    def __init__(
        self,
        history_path: Path | str,
        source: HeartRateSource | None = None,
        profile: dict[str, Any] | None = None,
        poll_interval: float = 0.5,
        sample_interval: float = 2.0,
        max_records: int = MAX_RECORDS,
    ):
        self.history_path = Path(history_path)
        self.source: HeartRateSource = source if source is not None else NullHeartRateSource()
        self.profile = dict(DEFAULT_PROFILE)
        if isinstance(profile, dict):
            self.profile.update(profile)
        self.limits = profile_limits(self.profile)
        self.poll_interval = max(0.05, float(poll_interval))
        self.sample_interval = max(0.1, float(sample_interval))
        self.max_records = max(1, int(max_records))
        self._lock = threading.RLock()
        self._session: dict[str, Any] | None = None
        self._thread: threading.Thread | None = None
        self._thread_stop = threading.Event()
        self._records: list[dict[str, Any]] = self._load_history()
        self.last_discard_reason = ""

    # ------------------------------------------------------------------ 历史读写
    def _load_history(self) -> list[dict[str, Any]]:
        if not self.history_path.exists():
            return []
        try:
            raw = json.loads(self.history_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return []
        items = raw.get("records") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return []
        records = [copy.deepcopy(r) for r in items if isinstance(r, dict) and isinstance(r.get("preset"), dict)]
        records.sort(key=lambda r: float(r.get("startedAt") or 0), reverse=True)
        return records[: self.max_records]

    def _save_history(self) -> bool:
        with self._lock:
            payload = {"version": 1, "records": copy.deepcopy(self._records)}
        tmp = self.history_path.with_suffix(self.history_path.suffix + ".tmp")
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.history_path)
            return True
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def history(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._records)

    def get_record(self, record_id: str) -> dict[str, Any] | None:
        with self._lock:
            for rec in self._records:
                if rec.get("id") == record_id:
                    return copy.deepcopy(rec)
        return None

    def clear_history(self) -> None:
        """清空历史记录（供后续扩展/管理使用）。"""
        with self._lock:
            self._records = []
        self._save_history()

    # ------------------------------------------------------------------ 会话控制
    @property
    def active(self) -> bool:
        with self._lock:
            return self._session is not None

    def set_source(self, source: HeartRateSource) -> None:
        """运行时切换心率数据源（例如接入新的采集器）。"""
        self.source = source

    def start(self, preset_id: str, now: float | None = None, background: bool = True) -> dict[str, Any]:
        preset = get_preset(preset_id)
        if not preset:
            raise ValueError("未知的运动预设")
        with self._lock:
            if self._session is not None:
                raise ValueError("已有正在进行的运动记录，请先结束当前记录")
            t = time.time() if now is None else float(now)
            self._session = {
                "id": f"{int(t * 1000)}-{uuid.uuid4().hex[:6]}",
                "preset_id": preset["id"],
                "started_at": t,
                "last_poll": t,
                "last_sample_t": 0.0,
                "zone_secs": [0.0] * len(ZONES),
                "kcal": 0.0,
                "trimp": 0.0,
                "ana_trimp": 0.0,
                "count": 0,
                "sum_bpm": 0,
                "max_bpm": 0,
                "min_bpm": None,
                "live_sec": 0.0,
                "gap_sec": 0.0,
                "samples": [],
                "last_live": False,
                "last_bpm": None,
                "source_name": "",
            }
            self.last_discard_reason = ""
            if background:
                self._thread_stop = threading.Event()
                self._thread = threading.Thread(
                    target=self._run, args=(self._thread_stop,),
                    name="pulsecast-workout", daemon=True,
                )
                self._thread.start()
            return {"preset": copy.deepcopy(preset), "startedAt": t, "id": self._session["id"]}

    def _run(self, stop_event: threading.Event) -> None:
        while not stop_event.wait(self.poll_interval):
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                # 单个采样周期异常不应终止统计线程，下一周期继续尝试
                pass

    def tick(self, now: float | None = None) -> dict[str, Any] | None:
        """执行一次采样：累计区间时长、热量、负荷与曲线点。可手动调用用于测试或外部驱动。"""
        with self._lock:
            sess = self._session
            if sess is None:
                return None
            t = time.time() if now is None else float(now)
            dt = t - sess["last_poll"]
            if dt <= 0:
                return self._live_locked(t)
            sess["last_poll"] = t
            try:
                bpm_raw, live, source_name = self.source.read()
            except Exception:  # noqa: BLE001
                bpm_raw, live, source_name = None, False, ""
            if source_name:
                sess["source_name"] = str(source_name)
            bpm: int | None = None
            if live and bpm_raw is not None:
                try:
                    candidate = int(bpm_raw)
                except (TypeError, ValueError):
                    candidate = -1
                if MIN_BPM <= candidate <= MAX_BPM:
                    bpm = candidate
            if bpm is not None:
                preset = PRESET_MAP[sess["preset_id"]]
                idx = zone_index(bpm, self.limits["hrmax"])
                sess["zone_secs"][idx] += dt
                sess["kcal"] += kcal_per_second(bpm, preset, self.limits) * dt
                trimp_rate, hrr = trimp_per_second(bpm, self.limits)
                sess["trimp"] += trimp_rate * dt
                sess["ana_trimp"] += anaerobic_per_second(hrr) * dt
                sess["live_sec"] += dt
                sess["count"] += 1
                sess["sum_bpm"] += bpm
                sess["max_bpm"] = max(sess["max_bpm"], bpm)
                sess["min_bpm"] = bpm if sess["min_bpm"] is None else min(sess["min_bpm"], bpm)
                sess["last_live"] = True
                sess["last_bpm"] = bpm
                elapsed = t - sess["started_at"]
                if not sess["samples"] or elapsed - sess["last_sample_t"] >= self.sample_interval:
                    sess["samples"].append((round(elapsed, 1), bpm))
                    sess["last_sample_t"] = elapsed
            else:
                sess["gap_sec"] += dt
                sess["last_live"] = False
                if not sess["samples"]:
                    sess["last_bpm"] = None
            return self._live_locked(t)

    def stop(self, now: float | None = None) -> dict[str, Any] | None:
        """结束当前记录：有有效心率则生成报告并写入历史，否则丢弃并返回 None。"""
        with self._lock:
            sess = self._session
            if sess is None:
                return None
            t = time.time() if now is None else float(now)
            if t > sess["last_poll"]:
                self.tick(t)
            self._thread_stop.set()
            thread = self._thread
            self._session = None
            self._thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=max(1.0, self.poll_interval * 3))
        if sess["count"] <= 0 or sess["live_sec"] < MIN_LIVE_SECONDS:
            self.last_discard_reason = "未采集到有效心率数据，本次记录未保存"
            return None
        with self._lock:
            trend = self._trend_for(sess["trimp"], self._records)
        report = self._build_report(sess, t, preview=False, trend=trend)
        self.last_discard_reason = ""
        with self._lock:
            self._records.insert(0, report)
            del self._records[self.max_records:]
        self._save_history()
        return copy.deepcopy(report)

    def shutdown(self) -> None:
        """退出程序时停止统计线程（不保存未完成的会话）。"""
        with self._lock:
            self._thread_stop.set()
            thread = self._thread
            self._thread = None
            self._session = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=max(1.0, self.poll_interval * 3))

    def live(self, now: float | None = None) -> dict[str, Any]:
        with self._lock:
            return self._live_locked(now)

    def live_report(self, now: float | None = None) -> dict[str, Any] | None:
        with self._lock:
            if self._session is None:
                return None
            return self._live_locked(now)["report"]

    # ------------------------------------------------------------------ 报告构建
    def _live_locked(self, now: float | None = None) -> dict[str, Any]:
        sess = self._session
        if sess is None:
            return {"active": False}
        t = time.time() if now is None else float(now)
        elapsed = max(0.0, t - sess["started_at"])
        report = self._build_report(sess, t, preview=True, trend=None)
        return {
            "active": True,
            "id": sess["id"],
            "elapsed": elapsed,
            "preset": report["preset"],
            "lastLive": bool(sess["last_live"]),
            "lastBpm": sess["last_bpm"],
            "calories": round(sess["kcal"], 1),
            "load": int(round(sess["trimp"])),
            "liveSec": round(sess["live_sec"], 1),
            "report": report,
        }

    def _trend_for(self, load: float, history: list[dict[str, Any]]) -> dict[str, Any]:
        recent: list[float] = []
        for rec in history[:5]:
            try:
                val = float(rec.get("load") or 0)
            except (TypeError, ValueError):
                continue
            if val > 0:
                recent.append(val)
        current = int(round(load))
        if not recent:
            return {
                "deltaPct": None,
                "avgLoad": None,
                "count": 0,
                "direction": "none",
                "text": "首次记录，暂无历史对比",
            }
        avg = sum(recent) / len(recent)
        delta = (current - avg) / avg * 100.0 if avg > 0 else 0.0
        pct = int(round(delta))
        if pct > 3:
            direction = "up"
        elif pct < -3:
            direction = "down"
        else:
            direction = "flat"
        return {
            "deltaPct": pct,
            "avgLoad": round(avg, 1),
            "count": len(recent),
            "direction": direction,
            "text": f"较近 {len(recent)} 次平均 {pct:+d}%",
        }

    def _build_report(
        self,
        sess: dict[str, Any],
        now: float,
        preview: bool,
        trend: dict[str, Any] | None,
    ) -> dict[str, Any]:
        limits = self.limits
        preset = PRESET_MAP[sess["preset_id"]]
        group = group_of(preset)
        hrmax = int(limits["hrmax"])
        duration = max(0.0, now - sess["started_at"])
        count = int(sess["count"])
        avg_bpm = int(round(sess["sum_bpm"] / count)) if count else None
        max_bpm = int(sess["max_bpm"]) if count else None
        min_bpm = int(sess["min_bpm"]) if count and sess["min_bpm"] is not None else None
        live_sec = float(sess["live_sec"])
        ranges = zone_ranges(hrmax)
        zone_secs = [max(0.0, float(x)) for x in sess["zone_secs"]]
        total_zone = sum(zone_secs)
        zones: list[dict[str, Any]] = []
        for i, meta in enumerate(ranges):
            sec = zone_secs[i]
            pct = (sec / total_zone * 100.0) if total_zone > 0 else 0.0
            zones.append({
                "id": meta["id"],
                "label": meta["label"],
                "color": meta["color"],
                "range": meta["range"],
                "lowBpm": meta["lowBpm"],
                "highBpm": meta["highBpm"],
                "seconds": int(round(sec)),
                "percent": round(pct, 1),
            })
        calories = int(round(sess["kcal"])) if count else 0
        load = int(round(sess["trimp"])) if count else 0
        lv = load_level(load)
        aerobic_te = round(_clamp(1.0 + sess["trimp"] / 28.0, 1.0, 5.0), 1) if count else None
        anaerobic_te = round(_clamp(0.8 + sess["ana_trimp"] / 14.0, 0.0, 5.0), 1) if count else None
        aer = te_level(aerobic_te if aerobic_te is not None else 1.0)
        ana = te_level(anaerobic_te if anaerobic_te is not None else 0.8)
        if trend is None:
            if preview:
                trend = {
                    "deltaPct": None,
                    "avgLoad": None,
                    "count": 0,
                    "direction": "none",
                    "text": "结束统计后生成负荷趋势",
                }
            else:
                trend = self._trend_for(load, self._records)
        profile = {
            "age": limits["age"],
            "heightCm": limits["height_cm"],
            "weightKg": limits["weight_kg"],
            "restHr": limits["rest_hr"],
            "hrmax": hrmax,
            "bmi": limits["bmi"],
        }
        return {
            "id": sess["id"],
            "preset": {
                "id": preset["id"],
                "label": preset["label"],
                "hint": preset["hint"],
                "group": preset["group"],
                "groupLabel": group["label"],
                "met": preset["met"],
                "color": preset["color"],
            },
            "startedAt": sess["started_at"],
            "endedAt": now,
            "durationSec": int(round(duration)),
            "liveSec": int(round(live_sec)),
            "avgBpm": avg_bpm,
            "maxBpm": max_bpm,
            "minBpm": min_bpm,
            "calories": calories,
            "load": load,
            "loadLevel": lv["label"],
            "loadColor": lv["color"],
            "aerobicTe": aerobic_te,
            "aerobicLabel": aer["label"],
            "aerobicColor": aer["color"],
            "anaerobicTe": anaerobic_te,
            "anaerobicLabel": ana["label"],
            "anaerobicColor": ana["color"],
            "zones": zones,
            "timeline": _downsample(sess["samples"]),
            "trend": trend,
            "profile": profile,
            "source": sess.get("source_name") or "",
            "hasData": count > 0,
            "preview": bool(preview),
        }
