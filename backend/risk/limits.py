"""Trading-session risk limits and exposure controls."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..config import RiskConfig
from ..core.utils import now_ms


@dataclass(slots=True)
class RiskDecision:
    allowed: bool
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "reasons": list(self.reasons),
            "warnings": list(self.warnings),
        }


@dataclass(slots=True)
class TradeRecord:
    timestamp: int
    pnl: float
    symbol: str = ""
    direction: str = ""


class RiskGuard:
    """Enforces portfolio-level limits before a signal can become a trade.

    Only *explicitly recorded* results are used. The guard never assumes a trade
    was won and never invents an equity curve.
    """

    def __init__(self, config: RiskConfig) -> None:
        self.config = config
        self._records: list[TradeRecord] = []
        self._lock = threading.RLock()
        self._open_positions = 0

    @property
    def open_positions(self) -> int:
        with self._lock:
            return self._open_positions

    def set_open_positions(self, count: int) -> None:
        with self._lock:
            self._open_positions = max(0, count)

    def record_trade(self, record: TradeRecord, *, closes_position: bool = True) -> None:
        with self._lock:
            self._records.append(record)
            if closes_position:
                self._open_positions = max(0, self._open_positions - 1)
            # Keep 90 days of records.
            cutoff = record.timestamp - 90 * 86_400_000
            self._records = [r for r in self._records if r.timestamp >= cutoff]

    def daily_pnl(self, *, now: int | None = None) -> float:
        current = now or now_ms()
        start = _start_of_utc_day(current)
        with self._lock:
            return sum(r.pnl for r in self._records if r.timestamp >= start)

    def weekly_pnl(self, *, now: int | None = None) -> float:
        current = now or now_ms()
        start = _start_of_utc_day(current) - _weekday(current) * 86_400_000
        with self._lock:
            return sum(r.pnl for r in self._records if r.timestamp >= start)

    def consecutive_losses(self) -> int:
        count = 0
        with self._lock:
            for record in reversed(self._records):
                if record.pnl < 0:
                    count += 1
                else:
                    break
        return count

    def daily_trade_count(self, *, now: int | None = None) -> int:
        start = _start_of_utc_day(now or now_ms())
        with self._lock:
            return sum(1 for r in self._records if r.timestamp >= start)

    def evaluate(
        self,
        *,
        equity: float,
        spread_bps: float | None = None,
        now: int | None = None,
        session_blackout_utc: tuple[int, int] | None = None,
    ) -> RiskDecision:
        """Return whether a new position may be considered.

        A blocked decision is a *risk* answer, not a market view. The dashboard
        still shows the market analysis alongside it.
        """

        current = now or now_ms()
        reasons: list[str] = []
        warnings: list[str] = []

        if self._open_positions >= self.config.max_concurrent_positions:
            reasons.append(
                f"maximum simultaneous positions reached ({self.config.max_concurrent_positions})"
            )

        daily_limit = equity * self.config.daily_loss_limit_pct
        daily = self.daily_pnl(now=current)
        if daily <= -daily_limit:
            reasons.append(
                f"daily loss limit reached ({daily:.2f} vs -{daily_limit:.2f})"
            )

        weekly_limit = equity * self.config.weekly_loss_limit_pct
        weekly = self.weekly_pnl(now=current)
        if weekly <= -weekly_limit:
            reasons.append(f"weekly loss limit reached ({weekly:.2f} vs -{weekly_limit:.2f})")

        if spread_bps is not None and spread_bps > self.config.max_spread_bps:
            reasons.append(
                f"spread {spread_bps:.1f} bps exceeds configured maximum {self.config.max_spread_bps:.1f} bps"
            )

        trades = self.daily_trade_count(now=current)
        if trades >= self.config.max_daily_trades:
            reasons.append(f"daily trade cap reached ({self.config.max_daily_trades})")

        if session_blackout_utc:
            start_hour, end_hour = session_blackout_utc
            hour = datetime.fromtimestamp(current / 1000, tz=timezone.utc).hour
            if start_hour <= end_hour:
                in_blackout = start_hour <= hour < end_hour
            else:
                in_blackout = hour >= start_hour or hour < end_hour
            if in_blackout:
                reasons.append(
                    f"UTC session filter active ({start_hour:02d}:00–{end_hour:02d}:00)"
                )

        losses = self.consecutive_losses()
        if losses >= 3:
            warnings.append(f"{losses} consecutive recorded losses; reduce size or stand aside")

        return RiskDecision(allowed=not reasons, reasons=reasons, warnings=warnings)


def _start_of_utc_day(timestamp_ms: int) -> int:
    return (timestamp_ms // 86_400_000) * 86_400_000


def _weekday(timestamp_ms: int) -> int:
    # Monday = 0
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).weekday()
