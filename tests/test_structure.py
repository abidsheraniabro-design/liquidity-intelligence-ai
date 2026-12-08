"""Swing confirmation and market-structure events."""

from __future__ import annotations

from backend.smc.market_structure import analyze_market_structure
from backend.smc.swings import alternating_swings, find_swings
from conftest import path_candles


def test_swings_are_confirmed_only_after_right_bars():
    candles = path_candles([100, 110, 105, 120, 112, 130, 125], bars_per_leg=4)
    swings = find_swings(candles, left=2, right=2)
    assert swings, "expected confirmed pivots"
    for swing in swings:
        assert swing.confirmed_index == min(swing.index + 2, len(candles) - 1)
        # A pivot is never emitted for the last two bars.
        assert swing.index <= len(candles) - 3


def test_swing_requires_strict_break_on_the_left():
    # A monotonic ramp has no internal pivot.
    candles = path_candles([100, 120, 140, 160, 180], bars_per_leg=5)
    assert find_swings(candles, left=2, right=2) == []


def test_alternating_swings_collapse_same_kind():
    candles = path_candles([100, 110, 108, 115, 112, 120, 118], bars_per_leg=3)
    raw = find_swings(candles, left=2, right=2)
    alternating = alternating_swings(raw)
    kinds = [s.kind for s in alternating]
    assert all(a != b for a, b in zip(kinds, kinds[1:]))


def test_bullish_structure_and_bos():
    candles = path_candles(
        [100, 110, 105, 120, 112, 132, 124, 140], bars_per_leg=5
    )
    structure = analyze_market_structure(candles)
    assert structure.trend.value == "bullish"
    assert structure.events, "expected structure events"
    bull_breaks = [
        e
        for e in structure.events
        if e.kind in {"BOS", "CHoCH", "MSS"} and e.direction.value == "bullish"
    ]
    assert bull_breaks, "expected an upside break"
    for event in structure.events:
        assert 0 <= event.index < len(candles)
        assert event.confirmed_index >= event.index


def test_choch_after_reversal():
    candles = path_candles(
        [100, 110, 105, 120, 112, 132, 124, 140, 130, 118, 122, 105, 110, 96],
        bars_per_leg=5,
    )
    structure = analyze_market_structure(candles)
    assert structure.trend.value == "bearish"
    bear_choch = [
        e for e in structure.events if e.kind == "CHoCH" and e.direction.value == "bearish"
    ]
    assert bear_choch, "a downside CHoCH should be recorded after the reversal"


def test_structure_is_range_on_insufficient_data():
    structure = analyze_market_structure(path_candles([100, 101], bars_per_leg=1))
    assert structure.trend.value == "range"
    assert structure.events == []
