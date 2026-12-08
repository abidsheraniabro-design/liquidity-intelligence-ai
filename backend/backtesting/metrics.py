"""Backtest performance metrics.

All metrics are computed from the simulated trade list and equity curve. No
metric is estimated or annualised from too few samples.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from ..core.utils import jsonable, mean, safe_div


@dataclass(slots=True)
class TradeResult:
    direction: str
    entry_time: int
    exit_time: int
    entry: float
    initial_stop: float
    size: float
    pnl: float
    fees: float
    r_multiple: float
    exit_reason: str
    regime: str
    partials: int = 0
    bars_held: int = 0

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


def max_drawdown(equity: Sequence[float]) -> float:
    peak = equity[0] if equity else 0.0
    worst = 0.0
    for value in equity:
        peak = max(peak, value)
        if peak > 0:
            worst = max(worst, (peak - value) / peak)
    return worst


def consecutive_losses(trades: Sequence[TradeResult]) -> int:
    longest = 0
    current = 0
    for trade in trades:
        if trade.pnl < 0:
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    return longest


def compute_metrics(
    trades: Sequence[TradeResult],
    equity_curve: Sequence[float],
    *,
    initial_equity: float,
) -> dict[str, Any]:
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl <= 0]
    gross_profit = sum(t.pnl for t in wins)
    gross_loss = abs(sum(t.pnl for t in losses))
    final_equity = equity_curve[-1] if equity_curve else initial_equity
    return {
        "trades": len(trades),
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "win_rate": round(safe_div(len(wins), len(trades), 0.0), 4),
        "profit_factor": (
            round(gross_profit / gross_loss, 3) if gross_loss > 0 else (None if gross_profit == 0 else 999.0)
        ),
        "gross_profit": round(gross_profit, 2),
        "gross_loss": round(gross_loss, 2),
        "net_pnl": round(final_equity - initial_equity, 2),
        "total_return": round(safe_div(final_equity - initial_equity, initial_equity, 0.0), 4),
        "final_equity": round(final_equity, 2),
        "max_drawdown": round(max_drawdown(equity_curve), 4),
        "average_pnl": round(mean([t.pnl for t in trades]), 4),
        "expectancy": round(mean([t.pnl for t in trades]), 4),
        "average_r": round(mean([t.r_multiple for t in trades]), 4),
        "average_win": round(mean([t.pnl for t in wins]), 4),
        "average_loss": round(mean([t.pnl for t in losses]), 4),
        "max_consecutive_losses": consecutive_losses(trades),
        "average_bars_held": round(mean([t.bars_held for t in trades]), 1),
    }


def by_regime(trades: Sequence[TradeResult]) -> dict[str, Any]:
    groups: dict[str, list[TradeResult]] = {}
    for trade in trades:
        groups.setdefault(trade.regime, []).append(trade)
    result: dict[str, Any] = {}
    for regime, subset in groups.items():
        wins = sum(1 for t in subset if t.pnl > 0)
        result[regime] = {
            "trades": len(subset),
            "win_rate": round(safe_div(wins, len(subset), 0.0), 4),
            "pnl": round(sum(t.pnl for t in subset), 2),
            "average_r": round(mean([t.r_multiple for t in subset]), 4),
        }
    return result


def build_report(
    trades: Sequence[TradeResult],
    equity_curve: Sequence[float],
    *,
    initial_equity: float,
) -> dict[str, Any]:
    return {
        "metrics": compute_metrics(trades, equity_curve, initial_equity=initial_equity),
        "by_regime": by_regime(trades),
        "equity_curve": [round(v, 2) for v in equity_curve],
        "trades": [t.to_dict() for t in trades],
    }
