"""HTTP handlers shared by the FastAPI and Starlette application factories.

Handlers only depend on Starlette's request/response primitives, which FastAPI
re-exports. That keeps the exact same routes working in production (FastAPI +
Pydantic v2) and in minimal environments where Pydantic cannot be installed.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from .. import __version__
from ..core.errors import (
    ConfigurationError,
    DataUnavailableError,
    ExchangeError,
    RiskLimitError,
)
from ..core.timeframes import normalize_timeframe
from ..core.utils import now_ms
from ..execution.guard import execution_status

logger = logging.getLogger(__name__)


def engine_from(request: Request):
    return request.scope["app"].state.engine


def error_response(exc: Exception) -> JSONResponse:
    if isinstance(exc, DataUnavailableError):
        status = 503
        code = "data_unavailable"
    elif isinstance(exc, ExchangeError):
        status = 502
        code = "exchange_error"
    elif isinstance(exc, (ConfigurationError, RiskLimitError, ValueError)):
        status = 400
        code = "invalid_request"
    else:
        logger.exception("unhandled API error")
        status = 500
        code = "internal_error"
    return JSONResponse({"detail": str(exc), "code": code}, status_code=status)


def _int_param(request: Request, name: str, default: int, low: int, high: int) -> int:
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    value = int(raw)
    if value < low or value > high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


# ---------------------------------------------------------------------- #
# Handlers
# ---------------------------------------------------------------------- #
async def health(request: Request) -> Response:
    app = request.scope["app"]
    engine = app.state.engine
    payload = engine.health()
    payload.update(
        {
            "version": __version__,
            "framework": getattr(app.state, "framework", "unknown"),
            "server_time": now_ms(),
        }
    )
    return JSONResponse(payload)


async def config(request: Request) -> Response:
    engine = engine_from(request)
    return JSONResponse(
        {
            "settings": engine.settings.public_dict(),
            "execution": execution_status(engine.settings),
            "disclaimer": (
                "Research tool. Weighted scores are rule-based checklists, not probabilities. "
                "Nothing here is financial advice."
            ),
        }
    )


async def candles(request: Request) -> Response:
    engine = engine_from(request)
    symbol = (request.query_params.get("symbol") or engine.settings.symbol).upper()
    try:
        timeframe = normalize_timeframe(request.query_params.get("timeframe") or "4h")
        limit = _int_param(request, "limit", engine.settings.candle_limit, 50, 1000)
        force = request.query_params.get("force", "false").lower() in {"1", "true", "yes"}
        series = await engine.service.refresh_candles(symbol, timeframe, limit=limit, force=force)
        quality = series.quality()
        return JSONResponse(
            {
                "symbol": symbol,
                "exchange": engine.settings.exchange,
                "timeframe": timeframe,
                "candles": [c.to_dict() for c in series.all[-limit:]],
                "forming": series.forming.to_dict() if series.forming else None,
                "quality": quality.to_dict(),
            }
        )
    except Exception as exc:
        return error_response(exc)


async def snapshot(request: Request) -> Response:
    engine = engine_from(request)
    symbol = (request.query_params.get("symbol") or engine.settings.symbol).upper()
    try:
        return JSONResponse(await engine.snapshot(symbol))
    except Exception as exc:
        return error_response(exc)


async def analysis(request: Request) -> Response:
    engine = engine_from(request)
    symbol = (request.query_params.get("symbol") or engine.settings.symbol).upper()
    try:
        cached = engine.last_context.get(symbol)
        if cached is not None and now_ms() - cached.timestamp < 5_000:
            signal = engine.last_signal.get(symbol)
            return JSONResponse(
                {
                    "analysis": cached.to_dict(),
                    "signal": signal.to_dict() if signal else None,
                    "cached": True,
                }
            )
        result = await engine.analyze(symbol, broadcast=False, reason="api")
        if result is None:
            raise DataUnavailableError(f"analysis unavailable for {symbol}")
        ctx, signal = result
        return JSONResponse(
            {"analysis": ctx.to_dict(), "signal": signal.to_dict(), "cached": False}
        )
    except Exception as exc:
        return error_response(exc)


async def orderbook(request: Request) -> Response:
    engine = engine_from(request)
    symbol = (request.query_params.get("symbol") or engine.settings.symbol).upper()
    try:
        depth = _int_param(request, "depth", 50, 5, 500)
        book = engine.service.book_for(symbol)
        if not book.ready:
            book = await engine.service.refresh_orderbook(symbol)
        return JSONResponse(engine.service.depth_engine.payload(book, depth=depth))
    except Exception as exc:
        return error_response(exc)


async def orderflow(request: Request) -> Response:
    engine = engine_from(request)
    symbol = (request.query_params.get("symbol") or engine.settings.symbol).upper()
    return JSONResponse(
        {
            "symbol": symbol,
            "orderflow": engine.service.flow_for(symbol).snapshot().to_dict(),
            "note": "Executed-trade flow only. Displayed depth is not counted as volume.",
        }
    )


async def watchlist(request: Request) -> Response:
    engine = engine_from(request)
    try:
        quotes = await engine.service.watchlist_quotes()
        return JSONResponse({"quotes": quotes, "timestamp": now_ms()})
    except Exception as exc:
        return error_response(exc)


async def signals_latest(request: Request) -> Response:
    engine = engine_from(request)
    symbol = (request.query_params.get("symbol") or engine.settings.symbol).upper()
    with engine.signals._lock:  # snapshot() takes the same re-entrant lock
        latest = engine.signals.latest.get(symbol)
        active = engine.signals.active.get(symbol)
    return JSONResponse(
        {
            "symbol": symbol,
            "latest": latest.to_dict() if latest else None,
            "active": active.to_dict() if active else None,
            "all_active": {s: sig.direction.value for s, sig in engine.signals.active.items()},
        }
    )


async def signals_history(request: Request) -> Response:
    engine = engine_from(request)
    try:
        limit = _int_param(request, "limit", 50, 1, 500)
    except (TypeError, ValueError) as exc:
        return error_response(exc)
    symbol = request.query_params.get("symbol")
    rows = engine.db.recent_signals(limit=limit, symbol=symbol.upper() if symbol else None)
    return JSONResponse({"signals": rows, "count": len(rows)})


async def alerts(request: Request) -> Response:
    engine = engine_from(request)
    try:
        limit = _int_param(request, "limit", 50, 1, 500)
    except (TypeError, ValueError) as exc:
        return error_response(exc)
    return JSONResponse({"alerts": engine.db.recent_alerts(limit=limit)})


async def backtest(request: Request) -> Response:
    from ..backtesting.service import run_backtest_request

    engine = engine_from(request)
    symbol = (request.query_params.get("symbol") or engine.settings.symbol).upper()
    try:
        timeframe = normalize_timeframe(request.query_params.get("timeframe") or "4h")
        bars = _int_param(request, "bars", 1200, 200, 3000)
        warmup = _int_param(request, "warmup", 200, 100, 500)
        if warmup >= bars:
            raise ValueError("warmup must be smaller than bars")
        result = await run_backtest_request(
            engine.settings,
            engine.service.exchange,
            symbol=symbol,
            timeframe=timeframe,
            bars=bars,
            warmup=warmup,
        )
        return JSONResponse(result)
    except Exception as exc:
        return error_response(exc)


async def execution(request: Request) -> Response:
    engine = engine_from(request)
    return JSONResponse(execution_status(engine.settings))


async def version(request: Request) -> Response:
    return JSONResponse({"version": __version__, "name": "liquidity-intelligence-ai"})


ROUTES: list[tuple[str, Callable, list[str]]] = [
    ("/api/health", health, ["GET"]),
    ("/api/version", version, ["GET"]),
    ("/api/config", config, ["GET"]),
    ("/api/market/candles", candles, ["GET"]),
    ("/api/market/watchlist", watchlist, ["GET"]),
    ("/api/analysis", analysis, ["GET"]),
    ("/api/snapshot", snapshot, ["GET"]),
    ("/api/orderbook", orderbook, ["GET"]),
    ("/api/orderflow", orderflow, ["GET"]),
    ("/api/signals/latest", signals_latest, ["GET"]),
    ("/api/signals/history", signals_history, ["GET"]),
    ("/api/alerts", alerts, ["GET"]),
    ("/api/backtest", backtest, ["GET"]),
    ("/api/execution", execution, ["GET"]),
]
