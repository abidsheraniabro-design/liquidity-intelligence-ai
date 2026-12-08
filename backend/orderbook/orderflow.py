"""Executed-trade order flow: aggressive volume, delta, CVD and absorption.

Displayed depth is not executed volume. This module uses the exchange trade
stream (or historical trades) exclusively. If no trade feed is connected every
metric is reported as unavailable rather than guessed.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from typing import Deque

from ..core.utils import clamp, now_ms, safe_div


@dataclass(slots=True)
class Trade:
    timestamp: int
    price: float
    quantity: float
    aggressive_side: str  # "buy" or "sell"


@dataclass(slots=True)
class OrderFlowSnapshot:
    available: bool
    window_ms: int = 0
    trades: int = 0
    buy_volume: float = 0.0
    sell_volume: float = 0.0
    delta: float = 0.0
    cvd: float = 0.0
    cvd_change: float = 0.0
    buy_ratio: float = 0.5
    pressure: str = "balanced"
    price_change_pct: float = 0.0
    absorption: str = "none"
    divergence: str = "none"
    last_trade_time: int | None = None
    detail: str = "no trade feed connected"

    def to_dict(self) -> dict:
        from ..core.utils import jsonable

        return jsonable(self)


@dataclass(slots=True)
class _Sample:
    timestamp: int
    price: float
    cvd: float


class OrderFlowTracker:
    """Rolling window of executed trades with a session CVD.

    ``window_ms`` controls the short-term metrics. ``cvd`` is cumulative since
    the tracker started (or was reset) and therefore is a session measure.
    """

    def __init__(self, window_ms: int = 900_000, max_trades: int = 20_000) -> None:
        self.window_ms = window_ms
        self.max_trades = max_trades
        self._trades: Deque[Trade] = deque(maxlen=max_trades)
        self._samples: Deque[_Sample] = deque(maxlen=3_600)
        self._lock = threading.RLock()
        self._cvd_total = 0.0
        self._last_sample_ms = 0
        self._last_trade_time: int | None = None

    def add_trade(self, trade: Trade) -> None:
        if trade.quantity <= 0 or trade.price <= 0:
            return
        if trade.aggressive_side not in {"buy", "sell"}:
            trade.aggressive_side = "buy" if trade.aggressive_side.lower() in {"b", "bid", "buyer"} else "sell"
        with self._lock:
            self._trades.append(trade)
            signed = trade.quantity if trade.aggressive_side == "buy" else -trade.quantity
            self._cvd_total += signed
            self._last_trade_time = trade.timestamp
            if trade.timestamp - self._last_sample_ms >= 1_000:
                self._samples.append(_Sample(trade.timestamp, trade.price, self._cvd_total))
                self._last_sample_ms = trade.timestamp
            cutoff = trade.timestamp - self.window_ms
            while self._trades and self._trades[0].timestamp < cutoff:
                self._trades.popleft()

    def cvd(self) -> float:
        with self._lock:
            return self._cvd_total

    def snapshot(self, *, now: int | None = None) -> OrderFlowSnapshot:
        with self._lock:
            if not self._trades:
                return OrderFlowSnapshot(available=False)
            timestamp = now or self._trades[-1].timestamp
            cutoff = timestamp - self.window_ms
            trades = [t for t in self._trades if t.timestamp >= cutoff]
            if not trades:
                return OrderFlowSnapshot(available=False)
            buy_volume = sum(t.quantity for t in trades if t.aggressive_side == "buy")
            sell_volume = sum(t.quantity for t in trades if t.aggressive_side == "sell")
            total = buy_volume + sell_volume
            delta = buy_volume - sell_volume
            buy_ratio = safe_div(buy_volume, total, 0.5)
            first, last = trades[0], trades[-1]
            price_change = safe_div(last.price - first.price, first.price, 0.0)
            if buy_ratio > 0.58:
                pressure = "buyers"
            elif buy_ratio < 0.42:
                pressure = "sellers"
            else:
                pressure = "balanced"

            cvd_change = self._cvd_series_change(cutoff)
            absorption = self._absorption(trades, buy_ratio, price_change, timestamp)
            divergence = self._divergence(last.price, self._cvd_total, timestamp)

            return OrderFlowSnapshot(
                available=True,
                window_ms=self.window_ms,
                trades=len(trades),
                buy_volume=round(buy_volume, 8),
                sell_volume=round(sell_volume, 8),
                delta=round(delta, 8),
                cvd=round(self._cvd_total, 8),
                cvd_change=round(cvd_change, 8),
                buy_ratio=round(buy_ratio, 4),
                pressure=pressure,
                price_change_pct=round(price_change, 6),
                absorption=absorption,
                divergence=divergence,
                last_trade_time=self._last_trade_time,
                detail=f"{len(trades)} trades in the last {self.window_ms // 60_000} minutes",
            )

    def _cvd_series_change(self, cutoff: int) -> float:
        baseline = None
        for sample in self._samples:
            if sample.timestamp >= cutoff:
                baseline = sample.cvd
                break
        if baseline is None:
            return 0.0
        return self._cvd_total - baseline

    def _absorption(
        self,
        trades: list[Trade],
        buy_ratio: float,
        price_change: float,
        timestamp: int,
    ) -> str:
        short = [t for t in trades if t.timestamp >= timestamp - 60_000]
        if len(short) < 5:
            return "none"
        recent_buy = sum(t.quantity for t in short if t.aggressive_side == "buy")
        recent_sell = sum(t.quantity for t in short if t.aggressive_side == "sell")
        total = recent_buy + recent_sell
        if total <= 0:
            return "none"
        dominance = abs(recent_buy - recent_sell) / total
        if dominance < 0.25:
            return "none"
        # Aggressive buyers, price flat/down: passive sellers are absorbing.
        if recent_buy > recent_sell and price_change <= 0.0005:
            return "buy_absorption"
        if recent_sell > recent_buy and price_change >= -0.0005:
            return "sell_absorption"
        return "none"

    def _divergence(self, price: float, cvd: float, timestamp: int) -> str:
        lookback = timestamp - 300_000
        old = None
        for sample in self._samples:
            if sample.timestamp >= lookback:
                old = sample
                break
        if old is None or old.timestamp == timestamp:
            return "none"
        price_delta = price - old.price
        cvd_delta = cvd - old.cvd
        if price_delta > 0 and cvd_delta < 0:
            return "bearish_divergence"
        if price_delta < 0 and cvd_delta > 0:
            return "bullish_divergence"
        return "none"

    def reset(self) -> None:
        with self._lock:
            self._trades.clear()
            self._samples.clear()
            self._cvd_total = 0.0
            self._last_sample_ms = 0
            self._last_trade_time = None

    def to_dict(self) -> dict:
        return self.snapshot().to_dict()
