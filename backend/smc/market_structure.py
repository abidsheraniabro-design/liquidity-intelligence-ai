"""Market-structure engine: HH/HL/LH/LL, BOS, CHoCH and MSS.

Design notes
------------
* Only **closed** candles are analysed. The forming bar is displayed elsewhere
  as provisional.
* A swing is only eligible for a break once the bar that confirms the pivot has
  closed. This is conservative and deliberately avoids look-ahead or repaint.
* Breaks are **close-based**. A wick through a swing is liquidity-taking, not
  structural confirmation.
* ``BOS`` continues the prevailing trend. ``CHoCH`` is the first close against
  it. ``MSS`` is used when the prior state was a range and the break establishes
  a new direction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from ..core.types import (
    Candle,
    StructureEvent,
    StructureKind,
    Swing,
    SwingKind,
    SwingLabel,
    Trend,
)
from .swings import alternating_swings, find_swings


@dataclass(slots=True)
class MarketStructure:
    timeframe: str
    trend: Trend
    swings: list[Swing]
    events: list[StructureEvent]
    last_bos: StructureEvent | None = None
    last_choch: StructureEvent | None = None
    last_swing_high: Swing | None = None
    last_swing_low: Swing | None = None
    range_high: float | None = None
    range_low: float | None = None
    equilibrium: float | None = None
    position: str = "unknown"  # premium / discount / equilibrium
    position_pct: float = 0.5
    bias_reason: str = ""
    labels: list[StructureEvent] = field(default_factory=list)

    def to_dict(self) -> dict:
        from ..core.utils import jsonable

        return jsonable(self)


def label_swings(swings: Sequence[Swing]) -> list[Swing]:
    """Assign HH/HL/LH/LL labels to an alternating swing sequence."""

    labeled: list[Swing] = []
    last_high: float | None = None
    last_low: float | None = None
    for swing in swings:
        if swing.kind == SwingKind.HIGH:
            label = None
            if last_high is not None:
                label = SwingLabel.HH if swing.price > last_high else SwingLabel.LH
            last_high = swing.price
            labeled.append(
                Swing(swing.index, swing.price, swing.time, swing.kind, swing.confirmed_index, label)
            )
        else:
            label = None
            if last_low is not None:
                label = SwingLabel.HL if swing.price > last_low else SwingLabel.LL
            last_low = swing.price
            labeled.append(
                Swing(swing.index, swing.price, swing.time, swing.kind, swing.confirmed_index, label)
            )
    return labeled


def _trend_from_labels(swings: Sequence[Swing]) -> tuple[Trend, str]:
    highs = [s for s in swings if s.kind == SwingKind.HIGH and s.label is not None]
    lows = [s for s in swings if s.kind == SwingKind.LOW and s.label is not None]
    if not highs or not lows:
        return Trend.RANGE, "Not enough labelled swings for a structural trend."
    last_high = highs[-1]
    last_low = lows[-1]
    if last_high.label == SwingLabel.HH and last_low.label == SwingLabel.HL:
        return (
            Trend.BULLISH,
            f"Last swing high is HH ({last_high.price:g}) and last low is HL ({last_low.price:g}).",
        )
    if last_high.label == SwingLabel.LH and last_low.label == SwingLabel.LL:
        return (
            Trend.BEARISH,
            f"Last swing high is LH ({last_high.price:g}) and last low is LL ({last_low.price:g}).",
        )
    return (
        Trend.RANGE,
        f"Mixed labels ({last_high.label.value}/{last_low.label.value}); structure is transitional.",
    )


def analyze_market_structure(
    candles: Sequence[Candle],
    *,
    timeframe: str = "4h",
    left: int = 2,
    right: int = 2,
) -> MarketStructure:
    """Build the complete structural picture for a closed-candle series."""

    if len(candles) < left + right + 3:
        return MarketStructure(
            timeframe=timeframe,
            trend=Trend.RANGE,
            swings=[],
            events=[],
            bias_reason="Insufficient candles for structural analysis.",
        )

    raw = find_swings(candles, left=left, right=right)
    alternating = alternating_swings(raw)
    labeled = label_swings(alternating)
    label_trend, label_reason = _trend_from_labels(labeled)

    events: list[StructureEvent] = []
    for swing in labeled:
        if swing.label is not None:
            events.append(
                StructureEvent(
                    kind=swing.label.value,
                    direction=Trend.BULLISH if swing.kind == SwingKind.LOW else Trend.BEARISH,
                    index=swing.index,
                    time=swing.time,
                    price=swing.price,
                    confirmed_index=swing.confirmed_index,
                    detail=f"{swing.label.value} swing {'high' if swing.kind == SwingKind.HIGH else 'low'}",
                )
            )

    # --- Chronological break detection (close-based) ------------------ #
    by_confirm: dict[int, list[Swing]] = {}
    for swing in labeled:
        by_confirm.setdefault(swing.confirmed_index, []).append(swing)

    pending_high: Swing | None = None
    pending_low: Swing | None = None
    state = Trend.RANGE
    breaks: list[StructureEvent] = []

    for index, candle in enumerate(candles):
        for swing in by_confirm.get(index, []):
            if swing.kind == SwingKind.HIGH:
                if pending_high is None or swing.index >= pending_high.index:
                    pending_high = swing
            else:
                if pending_low is None or swing.index >= pending_low.index:
                    pending_low = swing
            if not breaks:
                # Before the first break, derive the state only from swings that
                # are already confirmed at this bar (no future labels used).
                confirmed = [s for s in labeled if s.confirmed_index <= index]
                state_from_labels, _ = _trend_from_labels(confirmed)
                if state_from_labels != Trend.RANGE:
                    state = state_from_labels

        if pending_high is not None and candle.close > pending_high.price:
            if state == Trend.BEARISH:
                kind = StructureKind.CHOCH
            elif state == Trend.RANGE:
                kind = StructureKind.MSS
            else:
                kind = StructureKind.BOS
            breaks.append(
                StructureEvent(
                    kind=kind.value,
                    direction=Trend.BULLISH,
                    index=index,
                    time=candle.open_time,
                    price=candle.close,
                    confirmed_index=index,
                    detail=(
                        f"Close {candle.close:g} above swing high {pending_high.price:g} "
                        f"({kind.value}, prior state {state.value})."
                    ),
                )
            )
            state = Trend.BULLISH
            pending_high = None

        if pending_low is not None and candle.close < pending_low.price:
            if state == Trend.BULLISH:
                kind = StructureKind.CHOCH
            elif state == Trend.RANGE:
                kind = StructureKind.MSS
            else:
                kind = StructureKind.BOS
            breaks.append(
                StructureEvent(
                    kind=kind.value,
                    direction=Trend.BEARISH,
                    index=index,
                    time=candle.open_time,
                    price=candle.close,
                    confirmed_index=index,
                    detail=(
                        f"Close {candle.close:g} below swing low {pending_low.price:g} "
                        f"({kind.value}, prior state {state.value})."
                    ),
                )
            )
            state = Trend.BEARISH
            pending_low = None

    last_bos = next((e for e in reversed(breaks) if e.kind == StructureKind.BOS.value), None)
    last_choch = next(
        (e for e in reversed(breaks) if e.kind in (StructureKind.CHOCH.value, StructureKind.MSS.value)),
        None,
    )

    # The latest break is the most authoritative statement about direction.
    trend = breaks[-1].direction if breaks else label_trend
    reason = label_reason
    if breaks:
        latest = breaks[-1]
        reason = latest.detail

    highs = [s for s in labeled if s.kind == SwingKind.HIGH]
    lows = [s for s in labeled if s.kind == SwingKind.LOW]
    last_high = highs[-1] if highs else None
    last_low = lows[-1] if lows else None

    # Dealing range: use the most recent confirmed external swing pair.
    range_high = last_high.price if last_high else None
    range_low = last_low.price if last_low else None
    equilibrium = (range_high + range_low) / 2 if range_high is not None and range_low is not None else None
    close = candles[-1].close
    position = "unknown"
    position_pct = 0.5
    if range_high is not None and range_low is not None and range_high > range_low:
        position_pct = max(0.0, min(1.0, (close - range_low) / (range_high - range_low)))
        if position_pct > 0.55:
            position = "premium"
        elif position_pct < 0.45:
            position = "discount"
        else:
            position = "equilibrium"

    return MarketStructure(
        timeframe=timeframe,
        trend=trend,
        swings=labeled,
        events=sorted(events + breaks, key=lambda e: (e.index, e.confirmed_index)),
        last_bos=last_bos,
        last_choch=last_choch,
        last_swing_high=last_high,
        last_swing_low=last_low,
        range_high=range_high,
        range_low=range_low,
        equilibrium=equilibrium,
        position=position,
        position_pct=position_pct,
        bias_reason=reason,
        labels=[e for e in events if e.kind in {"HH", "HL", "LH", "LL"}],
    )
