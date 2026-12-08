"""Typed errors used across the platform.

Keeping errors explicit makes the API and the logging layer able to tell the
difference between "the exchange is down", "the data is stale" and "the user
misconfigured something" without string matching.
"""

from __future__ import annotations


class LiquidityIntelligenceError(Exception):
    """Base class for every error raised intentionally by this project."""


class ConfigurationError(LiquidityIntelligenceError):
    """Raised when configuration is missing or internally inconsistent."""


class ExchangeError(LiquidityIntelligenceError):
    """Raised when an exchange rejects a request or returns an invalid payload."""

    def __init__(self, exchange: str, message: str, *, status_code: int | None = None) -> None:
        self.exchange = exchange
        self.status_code = status_code
        super().__init__(f"[{exchange}] {message}")


class DataUnavailableError(LiquidityIntelligenceError):
    """Raised when there is not enough data to compute an answer honestly.

    The platform must never invent candles, depth or trades. When this error is
    raised the callers are expected to surface a "data unavailable" state rather
    than a signal.
    """


class StaleDataError(LiquidityIntelligenceError):
    """Raised when a feed has not updated within its freshness budget."""


class SequenceGapError(LiquidityIntelligenceError):
    """Raised when an order-book diff cannot be applied without a resync."""


class RiskLimitError(LiquidityIntelligenceError):
    """Raised when a requested trade would violate a hard risk control."""
