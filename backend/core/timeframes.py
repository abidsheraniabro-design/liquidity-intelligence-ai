"""Timeframe parsing and conversion helpers.

The 4H timeframe is the primary decision timeframe of the platform. Everything
else is optional and configurable.
"""

from __future__ import annotations

from .errors import ConfigurationError

PRIMARY_TIMEFRAME = "4h"

#: Canonical, lower-case timeframe -> duration in seconds.
_TIMEFRAME_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1_800,
    "1h": 3_600,
    "2h": 7_200,
    "4h": 14_400,
    "6h": 21_600,
    "8h": 28_800,
    "12h": 43_200,
    "1d": 86_400,
    "3d": 259_200,
    "1w": 604_800,
}

SUPPORTED_TIMEFRAMES: tuple[str, ...] = tuple(_TIMEFRAME_SECONDS)

#: Human-friendly aliases accepted from configuration and query strings.
_ALIASES: dict[str, str] = {
    "1min": "1m",
    "5min": "5m",
    "15min": "15m",
    "30min": "30m",
    "1hour": "1h",
    "4hour": "4h",
    "1day": "1d",
    "1week": "1w",
    "m1": "1m",
    "m5": "5m",
    "m15": "15m",
    "m30": "30m",
    "h1": "1h",
    "h4": "4h",
    "d1": "1d",
    "w1": "1w",
}


def normalize_timeframe(value: str) -> str:
    """Return the canonical lower-case timeframe or raise ``ConfigurationError``.

    Accepts aliases such as ``"4H"``, ``"H4"``, ``"4hour"`` and normalises them
    to ``"4h"``. Exchanges each use their own spelling; adapters translate from
    the canonical form.
    """

    if not isinstance(value, str) or not value.strip():
        raise ConfigurationError("timeframe must be a non-empty string")
    key = value.strip().lower().replace(" ", "")
    key = _ALIASES.get(key, key)
    if key not in _TIMEFRAME_SECONDS:
        supported = ", ".join(SUPPORTED_TIMEFRAMES)
        raise ConfigurationError(f"unsupported timeframe {value!r}; supported: {supported}")
    return key


def timeframe_seconds(timeframe: str) -> int:
    """Return the duration of ``timeframe`` in seconds."""

    return _TIMEFRAME_SECONDS[normalize_timeframe(timeframe)]


def timeframe_ms(timeframe: str) -> int:
    """Return the duration of ``timeframe`` in milliseconds."""

    return timeframe_seconds(timeframe) * 1_000


def parse_timeframe_list(value: str | list[str] | tuple[str, ...]) -> list[str]:
    """Parse a comma-separated timeframe list, preserving order and de-duping."""

    raw = value.split(",") if isinstance(value, str) else list(value)
    result: list[str] = []
    for item in raw:
        tf = normalize_timeframe(item)
        if tf not in result:
            result.append(tf)
    if PRIMARY_TIMEFRAME not in result:
        result.insert(0, PRIMARY_TIMEFRAME)
    return result
