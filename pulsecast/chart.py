"""实时心率折线图的曲线处理：按时间分段、单调三次插值。

桌面控制台与网页展示页使用同一套算法：
- 相邻采样点之间用单调三次 Hermite 曲线过渡，曲线严格经过每个采样点，
  且不会在两点之间产生超出两端数值范围的过冲；
- 仅当采样间隔明显大于常规采样周期、且超过最小阈值时才断开，避免
  稀疏数据源被误拆成孤立的数据点；
- 传入 stale_seconds 时，断线阈值至少与“信号超时时间”一致：只要仍判定为
  实时同步（未超时），即使这段时间手环上报稀疏，曲线也会连续连接而不是
  在画面中留下断点。
"""

from __future__ import annotations

from typing import Any, Sequence

# 断线阈值（秒）：最小 4.5s，最大 20s，常规采样周期 × 2.8
GAP_MIN = 4.5
GAP_MAX = 20.0
GAP_FACTOR = 2.8
# 每段三次曲线离散为折线的采样份数（仅桌面 Canvas 绘制使用）
SMOOTH_STEPS = 8

Point = tuple[float, float]


def gap_limit(points: Sequence[Sequence[Any]], stale_seconds: float | None = None) -> float:
    """根据常规采样间隔推算断线阈值，兼容稀疏心率数据源。

    stale_seconds 为当前配置的信号超时时间（秒）。只要相邻采样的间隔没有超过
    超时时间，信号就仍被视为实时同步，曲线不应断开；因此阈值取常规估算值与
    超时时间中的较大者。
    """
    gaps = sorted(
        float(b[0]) - float(a[0])
        for a, b in zip(points, points[1:])
        if float(b[0]) > float(a[0])
    )
    adaptive = GAP_MIN
    if gaps:
        mid = len(gaps) // 2
        median = gaps[mid] if len(gaps) % 2 else (gaps[mid - 1] + gaps[mid]) / 2.0
        adaptive = max(GAP_MIN, min(GAP_MAX, median * GAP_FACTOR))
    limit = adaptive
    try:
        stale = float(stale_seconds) if stale_seconds is not None else 0.0
    except (TypeError, ValueError):
        stale = 0.0
    if stale > 0:
        limit = max(limit, stale)
    return limit


def split_segments(points: Sequence[Sequence[Any]], stale_seconds: float | None = None) -> list[list[Sequence[Any]]]:
    """按时间缺口切分连续数据系列；同一系列内的节点保持原有顺序。"""
    if not points:
        return []
    limit = gap_limit(points, stale_seconds)
    segments: list[list[Sequence[Any]]] = []
    current: list[Sequence[Any]] = [points[0]]
    for pt in points[1:]:
        if float(pt[0]) - float(current[-1][0]) > limit:
            segments.append(current)
            current = []
        current.append(pt)
    segments.append(current)
    return segments


def _clean_points(points: Sequence[Point]) -> list[Point]:
    cleaned: list[Point] = []
    for x, y in points:
        xf, yf = float(x), float(y)
        if cleaned and xf - cleaned[-1][0] <= 1e-9:
            # 同一时间点只保留最新数值，避免零宽区间导致斜率失真
            cleaned[-1] = (xf, yf)
        else:
            cleaned.append((xf, yf))
    return cleaned


def _tangents(points: Sequence[Point]) -> list[float]:
    """Fritsch–Carlson 单调切线：极值点切线为 0，其余取加权调和平均。"""
    n = len(points)
    if n < 2:
        return [0.0] * n
    h: list[float] = []
    d: list[float] = []
    for i in range(n - 1):
        dx = max(points[i + 1][0] - points[i][0], 1e-6)
        h.append(dx)
        d.append((points[i + 1][1] - points[i][1]) / dx)
    if n == 2:
        return [d[0], d[0]]
    m = [0.0] * n
    m[0] = d[0]
    m[-1] = d[-1]
    for i in range(1, n - 1):
        if d[i - 1] * d[i] <= 0:
            m[i] = 0.0
        else:
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    return m


def smooth_steps(points: Sequence[Point], steps: int = SMOOTH_STEPS) -> list[list[Point]]:
    """把相邻节点逐段平滑为三次曲线的离散采样，返回每对节点之间的子折线。

    每条子折线的首尾分别与原节点完全重合；每条子折线的 y 值限制在两端
    数值之间，不产生过冲。
    """
    pts = _clean_points(points)
    if len(pts) < 2:
        return []
    steps = max(1, int(steps))
    tangents = _tangents(pts)
    result: list[list[Point]] = []
    for i in range(len(pts) - 1):
        (x0, y0), (x1, y1) = pts[i], pts[i + 1]
        h = x1 - x0
        m0, m1 = tangents[i], tangents[i + 1]
        lo, hi = (y0, y1) if y0 <= y1 else (y1, y0)
        sub: list[Point] = [(x0, y0)]
        for k in range(1, steps):
            t = k / steps
            t2 = t * t
            t3 = t2 * t
            y = (
                (2.0 * t3 - 3.0 * t2 + 1.0) * y0
                + (t3 - 2.0 * t2 + t) * m0 * h
                + (-2.0 * t3 + 3.0 * t2) * y1
                + (t3 - t2) * m1 * h
            )
            y = max(lo, min(hi, y))
            sub.append((x0 + h * t, y))
        sub.append((x1, y1))
        result.append(sub)
    return result


def smooth_path(points: Sequence[Point], steps: int = SMOOTH_STEPS) -> list[Point]:
    """返回整条平滑曲线的离散点序列（用于面积填充等）。"""
    parts = smooth_steps(points, steps)
    if not parts:
        return _clean_points(points)[:1]
    path: list[Point] = [parts[0][0]]
    for sub in parts:
        path.extend(sub[1:])
    return path
