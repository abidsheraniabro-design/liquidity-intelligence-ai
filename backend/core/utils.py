"""Small, dependency-free helpers shared by the engines."""

from __future__ import annotations

import math
import time
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence


def now_ms() -> int:
    """Current UNIX time in milliseconds (UTC)."""

    return int(time.time() * 1000)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    """Clamp ``value`` into the ``[low, high]`` interval."""

    if value < low:
        return low
    if value > high:
        return high
    return value


def safe_div(numerator: float, denominator: float, default: float = 0.0) -> float:
    """Divide while treating a zero/NaN denominator as ``default``."""

    if denominator == 0 or not math.isfinite(denominator):
        return default
    result = numerator / denominator
    return result if math.isfinite(result) else default


def mean(values: Sequence[float]) -> float:
    """Arithmetic mean of ``values``; returns 0.0 for an empty sequence."""

    return sum(values) / len(values) if values else 0.0


def median(values: Sequence[float]) -> float:
    """Median of ``values``; returns 0.0 for an empty sequence."""

    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def stdev(values: Sequence[float]) -> float:
    """Population standard deviation (deterministic, no numpy dependency)."""

    if len(values) < 2:
        return 0.0
    m = mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / len(values))


def pct_change(start: float, end: float) -> float:
    """Relative change from ``start`` to ``end`` as a fraction (0.01 == 1%)."""

    return safe_div(end - start, start, 0.0)


def round_to_tick(price: float, tick: float, mode: str = "nearest") -> float:
    """Round ``price`` to an exchange tick size.

    ``mode`` is one of ``nearest``, ``up`` (away from zero) or ``down``.
    """

    if tick <= 0:
        return price
    steps = price / tick
    if mode == "up":
        steps = math.ceil(steps - 1e-12)
    elif mode == "down":
        steps = math.floor(steps + 1e-12)
    else:
        steps = round(steps)
    return steps * tick


def jsonable(value: Any) -> Any:
    """Recursively convert dataclasses/enums/tuples into JSON-safe structures."""

    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {k: jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in value]
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return None
        return value
    return value


def chunked(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    """Yield consecutive slices of ``items`` with at most ``size`` elements."""

    if size <= 0:
        raise ValueError("size must be positive")
    for start in range(0, len(items), size):
        yield items[start : start + size]


def weighted_average(pairs: Iterable[tuple[float, float]]) -> float:
    """Return ``sum(value * weight) / sum(weight)`` (0.0 when weightless)."""

    total_weight = 0.0
    total = 0.0
    for value, weight in pairs:
        total += value * weight
        total_weight += weight
    return safe_div(total, total_weight, 0.0)
