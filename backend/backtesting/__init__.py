"""Backtesting package."""

from .engine import simulate
from .metrics import TradeResult, build_report, compute_metrics

__all__ = ["simulate", "TradeResult", "build_report", "compute_metrics"]
