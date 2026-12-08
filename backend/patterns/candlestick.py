"""Candlestick pattern recognition.

Patterns are *context*: the decision engine only rewards them when they form at
a confirmed liquidity pool, order block or fair value gap. A pattern alone can
never create a trade.
"""

from __future__ import annotations

from typing import Sequence

from ..core.types import Candle, PatternHit, Trend
from ..core.utils import clamp, safe_div


def _atr(atr_series: Sequence[float | None], index: int) -> float:
    if index < len(atr_series):
        value = atr_series[index]
        if value is not None and value > 0:
            return value
    return 0.0


def _body(candle: Candle) -> float:
    return abs(candle.close - candle.open)


def detect_patterns(
    candles: Sequence[Candle],
    atr_series: Sequence[float | None],
    *,
    lookback: int = 6,
) -> list[PatternHit]:
    """Return patterns on the most recent ``lookback`` closed candles."""

    hits: list[PatternHit] = []
    if len(candles) < 3:
        return hits
    start = max(2, len(candles) - lookback)

    for index in range(start, len(candles)):
        candle = candles[index]
        previous = candles[index - 1]
        atr_value = _atr(atr_series, index)
        if candle.range <= 0:
            continue
        body = _body(candle)
        body_ratio = safe_div(body, candle.range, 0.0)
        strength_base = clamp(body_ratio, 0.1, 1.0)

        # --- Engulfing -------------------------------------------------- #
        if (
            previous.body > 0
            and candle.is_bullish
            and previous.is_bearish
            and candle.close > previous.open
            and candle.open <= previous.close
        ):
            hits.append(
                PatternHit(
                    kind="bullish_engulfing",
                    direction=Trend.BULLISH,
                    index=index,
                    time=candle.open_time,
                    strength=round(clamp(0.45 + 0.5 * body_ratio, 0.0, 1.0), 3),
                    price_low=candle.low,
                    price_high=candle.high,
                    detail="Bullish body fully engulfs the prior bearish body.",
                )
            )
        if (
            previous.body > 0
            and candle.is_bearish
            and previous.is_bullish
            and candle.close < previous.open
            and candle.open >= previous.close
        ):
            hits.append(
                PatternHit(
                    kind="bearish_engulfing",
                    direction=Trend.BEARISH,
                    index=index,
                    time=candle.open_time,
                    strength=round(clamp(0.45 + 0.5 * body_ratio, 0.0, 1.0), 3),
                    price_low=candle.low,
                    price_high=candle.high,
                    detail="Bearish body fully engulfs the prior bullish body.",
                )
            )

        # --- Hammer / shooting star / pin bar ---------------------------- #
        upper = candle.upper_wick
        lower = candle.lower_wick
        if body > 0:
            if lower >= 2 * body and upper <= 0.35 * candle.range and candle.close >= candle.low + 0.6 * candle.range:
                hits.append(
                    PatternHit(
                        kind="hammer",
                        direction=Trend.BULLISH,
                        index=index,
                        time=candle.open_time,
                        strength=round(clamp(safe_div(lower, candle.range, 0.5), 0.0, 1.0), 3),
                        price_low=candle.low,
                        price_high=candle.high,
                        detail="Long lower wick rejected lower prices.",
                    )
                )
            if upper >= 2 * body and lower <= 0.35 * candle.range and candle.close <= candle.low + 0.4 * candle.range:
                hits.append(
                    PatternHit(
                        kind="shooting_star",
                        direction=Trend.BEARISH,
                        index=index,
                        time=candle.open_time,
                        strength=round(clamp(safe_div(upper, candle.range, 0.5), 0.0, 1.0), 3),
                        price_low=candle.low,
                        price_high=candle.high,
                        detail="Long upper wick rejected higher prices.",
                    )
                )
        if body_ratio <= 0.3 and candle.range > 0:
            if lower >= 0.6 * candle.range:
                hits.append(
                    PatternHit(
                        kind="pin_bar",
                        direction=Trend.BULLISH,
                        index=index,
                        time=candle.open_time,
                        strength=round(clamp(lower / candle.range, 0.0, 1.0), 3),
                        price_low=candle.low,
                        price_high=candle.high,
                        detail="Bullish pin bar with dominant lower wick.",
                    )
                )
            elif upper >= 0.6 * candle.range:
                hits.append(
                    PatternHit(
                        kind="pin_bar",
                        direction=Trend.BEARISH,
                        index=index,
                        time=candle.open_time,
                        strength=round(clamp(upper / candle.range, 0.0, 1.0), 3),
                        price_low=candle.low,
                        price_high=candle.high,
                        detail="Bearish pin bar with dominant upper wick.",
                    )
                )

        # --- Doji / inside / outside ------------------------------------ #
        if candle.is_doji:
            hits.append(
                PatternHit(
                    kind="doji",
                    direction=Trend.RANGE,
                    index=index,
                    time=candle.open_time,
                    strength=round(clamp(1.0 - body_ratio * 4, 0.0, 1.0), 3),
                    price_low=candle.low,
                    price_high=candle.high,
                    detail="Indecision candle; context dependent.",
                )
            )
        if candle.high <= previous.high and candle.low >= previous.low:
            hits.append(
                PatternHit(
                    kind="inside_bar",
                    direction=Trend.RANGE,
                    index=index,
                    time=candle.open_time,
                    strength=0.45,
                    price_low=candle.low,
                    price_high=candle.high,
                    detail="Inside bar; compression before expansion.",
                )
            )
        if candle.high > previous.high and candle.low < previous.low:
            hits.append(
                PatternHit(
                    kind="outside_bar",
                    direction=Trend.BULLISH if candle.close > candle.open else Trend.BEARISH,
                    index=index,
                    time=candle.open_time,
                    strength=round(clamp(body_ratio, 0.0, 1.0), 3),
                    price_low=candle.low,
                    price_high=candle.high,
                    detail="Outside bar engulfing the prior range.",
                )
            )

        # --- Morning / evening star ------------------------------------- #
        if index >= 2:
            first, middle = candles[index - 2], previous
            first_body = _body(first)
            if (
                first.is_bearish
                and first_body > 0
                and _body(middle) <= 0.35 * first_body
                and candle.is_bullish
                and candle.close > (first.open + first.close) / 2
            ):
                hits.append(
                    PatternHit(
                        kind="morning_star",
                        direction=Trend.BULLISH,
                        index=index,
                        time=candle.open_time,
                        strength=0.7,
                        price_low=min(first.low, middle.low, candle.low),
                        price_high=max(first.high, middle.high, candle.high),
                        detail="Three-bar bullish reversal structure.",
                    )
                )
            if (
                first.is_bullish
                and first_body > 0
                and _body(middle) <= 0.35 * first_body
                and candle.is_bearish
                and candle.close < (first.open + first.close) / 2
            ):
                hits.append(
                    PatternHit(
                        kind="evening_star",
                        direction=Trend.BEARISH,
                        index=index,
                        time=candle.open_time,
                        strength=0.7,
                        price_low=min(first.low, middle.low, candle.low),
                        price_high=max(first.high, middle.high, candle.high),
                        detail="Three-bar bearish reversal structure.",
                    )
                )

        # --- Tweezers --------------------------------------------------- #
        tolerance = atr_value * 0.1 if atr_value else candle.range * 0.1
        if (
            abs(candle.high - previous.high) <= tolerance
            and previous.is_bullish
            and candle.is_bearish
        ):
            hits.append(
                PatternHit(
                    kind="tweezer_top",
                    direction=Trend.BEARISH,
                    index=index,
                    time=candle.open_time,
                    strength=0.55,
                    price_low=min(candle.low, previous.low),
                    price_high=max(candle.high, previous.high),
                    detail="Repeated highs rejected.",
                )
            )
        if (
            abs(candle.low - previous.low) <= tolerance
            and previous.is_bearish
            and candle.is_bullish
        ):
            hits.append(
                PatternHit(
                    kind="tweezer_bottom",
                    direction=Trend.BULLISH,
                    index=index,
                    time=candle.open_time,
                    strength=0.55,
                    price_low=min(candle.low, previous.low),
                    price_high=max(candle.high, previous.high),
                    detail="Repeated lows absorbed.",
                )
            )

        # --- Displacement / rejection ----------------------------------- #
        if atr_value > 0 and body >= 1.5 * atr_value:
            hits.append(
                PatternHit(
                    kind="displacement_candle",
                    direction=Trend.BULLISH if candle.is_bullish else Trend.BEARISH,
                    index=index,
                    time=candle.open_time,
                    strength=round(clamp(body / atr_value / 3, 0.0, 1.0), 3),
                    price_low=candle.low,
                    price_high=candle.high,
                    detail=f"Body is {body / atr_value:.2f}x ATR.",
                )
            )
        if body > 0 and max(upper, lower) >= 0.6 * candle.range and body <= 0.3 * candle.range:
            direction = Trend.BULLISH if lower > upper else Trend.BEARISH
            hits.append(
                PatternHit(
                    kind="rejection_candle",
                    direction=direction,
                    index=index,
                    time=candle.open_time,
                    strength=round(clamp(max(upper, lower) / candle.range, 0.0, 1.0), 3),
                    price_low=candle.low,
                    price_high=candle.high,
                    detail="Price rejected from the wick extreme.",
                )
            )

    return hits


def best_pattern(patterns: Sequence[PatternHit], direction: Trend) -> PatternHit | None:
    """Strongest recent pattern aligned with ``direction``."""

    aligned = [p for p in patterns if p.direction == direction]
    if not aligned:
        return None
    return max(aligned, key=lambda p: (p.index, p.strength))
