# API

Base URL: `http://localhost:8000`. All responses are JSON. The API is
**read-only**.

Errors use the platform's standard shape and never include secrets:

```json
{ "detail": "human readable message", "error": "DataUnavailableError" }
```

Typical status codes:

| Code | Meaning |
|---|---|
| 400 | Invalid parameter (bad limit, timeframe, warmup ≥ bars) |
| 404 | Unknown route or symbol not in the watchlist |
| 409 | Data not ready yet (for example a backtest during warmup) |
| 502 | Venue/network failure |
| 503 | Data unavailable and no cached value |

## GET /api/health

```json
{
  "status": "ok",
  "uptime_s": 42.3,
  "exchange": "binance",
  "symbol": "BTCUSDT",
  "watchlist": ["BTCUSDT", "ETHUSDT"],
  "ws_enabled": true,
  "ws_connected": { "BTCUSDT": true },
  "analyses": 12,
  "subscribers": 1,
  "last_error": "",
  "database": { "available": true, "path": "data/liquidity.db", "signals": 4, "alerts": 9 },
  "execution_enabled": false,
  "version": "0.1.0",
  "framework": "starlette",
  "server_time": 1765000000000
}
```

## GET /api/config

Sanitised settings plus the execution contract. Secret-like fields are replaced
with `"***"`.

```json
{
  "settings": {
    "exchange": "binance",
    "symbol": "BTCUSDT",
    "watchlist": ["BTCUSDT"],
    "timeframes": { "enabled": ["4h", "1h", "15m", "5m", "1d"], "primary": "4h" },
    "risk": { "risk_per_trade_pct": 0.005, "max_risk_per_trade_pct": 0.01, "min_risk_reward": 2.0 },
    "scoring": { "min_score": 65.0, "min_coverage": 0.55, "min_confirmations": 2 },
    "exchanges": { "binance_api_key": "***", "binance_api_secret": "***" }
  },
  "execution": { "execution_enabled": false, "auto_execution_configured": false },
  "disclaimer": "Research tool. … Nothing here is financial advice."
}
```

## GET /api/market/candles

Query: `symbol`, `timeframe` (default `4h`), `limit` (50–1000), `force`.

```json
{
  "symbol": "BTCUSDT",
  "exchange": "binance",
  "timeframe": "4h",
  "candles": [
    { "open_time": 1764800000000, "close_time": 1764814400000,
      "open": 46000.0, "high": 46800.0, "low": 45800.0, "close": 46650.0,
      "volume": 1234.5, "closed": true }
  ],
  "forming": { "open_time": 1764814400000, "…": "…", "closed": false },
  "quality": { "ok": true, "closed_count": 500, "missing_bars": 0, "age_ms": 900000 }
}
```

## GET /api/market/watchlist

```json
{ "quotes": [ { "symbol": "BTCUSDT", "last": 46650.0, "change_pct_24h": 1.8,
  "high_24h": 47000.0, "low_24h": 45500.0, "volume_24h": 987654.0 } ],
  "timestamp": 1765000000000 }
```

## GET /api/analysis

Query: `symbol`. Cached for 5 seconds.

```json
{
  "analysis": {
    "symbol": "BTCUSDT", "exchange": "binance", "timeframe": "4h",
    "price": 46650.0, "timestamp": 1765000000000,
    "structure": { "trend": "bullish", "bias_reason": "…", "equilibrium": 46000.0,
      "range_high": 48000.0, "range_low": 44000.0, "position": "discount",
      "events": [ { "kind": "BOS", "direction": "bullish", "time": 1764900000000 } ] },
    "order_blocks": [ { "kind": "order_block", "direction": "bullish", "top": 46200.0, "bottom": 45900.0, "invalidated": false } ],
    "fvgs": [ { "kind": "fvg", "direction": "bullish", "top": 46400.0, "bottom": 46250.0 } ],
    "ifvgs": [], "breakers": [], "mitigation_blocks": [],
    "pools": [ { "kind": "equal_highs", "side": "buy_side", "price": 47300.0, "swept": false } ],
    "sweeps": [], "failed_breakouts": [], "patterns": [],
    "dealing_range": { "high": 48000.0, "low": 44000.0, "position": "discount", "position_pct": 0.34 },
    "indicators": { "atr": 950.0, "relative_volume": 1.12, "volatility_percentile": 0.62 },
    "multi_timeframe": [ { "timeframe": "1h", "trend": "bullish", "available": true, "detail": "…" } ],
    "orderbook": { "status": "live", "imbalance": 0.18, "pressure": "buyers", "spread_bps": 1.2 },
    "orderflow": { "available": true, "delta": 12.4, "cvd": 88.1, "buy_ratio": 0.57 },
    "data_quality": { "ok": true, "candle_count": 500, "closed_count": 499,
      "missing_bars": 0, "duplicates": 0, "out_of_order": 0,
      "age_ms": 900000, "issues": [] },
    "notes": []
  },
  "signal": { "…": "see below" },
  "cached": false
}
```

## GET /api/snapshot

The dashboard bootstrap payload, identical to the first WebSocket frame.

```json
{
  "type": "snapshot", "timestamp": 1765000000000, "symbol": "BTCUSDT",
  "analysis": { "…": "…" }, "signal": { "…": "…" },
  "orderbook": { "…": "…" }, "orderflow": { "…": "…" },
  "signals": {
    "latest": { "BTCUSDT": { "…": "…" } },
    "active": {},
    "history": []
  },
  "quotes": [ … ], "health": { "…": "…" }
}
```

## GET /api/orderbook

Query: `symbol`, `depth` (5–500).

```json
{
  "book": { "exchange": "binance", "symbol": "BTCUSDT", "status": "live",
    "best_bid": 46649.9, "best_ask": 46650.1, "mid": 46650.0, "spread": 0.2,
    "stale": false },
  "metrics": { "status": "live", "imbalance": 0.18, "pressure": "buyers",
    "spread_bps": 0.04, "sequence_ok": true, "bid_notional": 1234567.0, "ask_notional": 987654.0 },
  "bids": [ { "price": 46649.9, "quantity": 1.2 } ],
  "asks": [ { "price": 46650.1, "quantity": 0.8 } ],
  "walls": [ { "side": "bid", "price": 46400.0, "quantity": 25.0, "notional": 1160000.0, "persistent": true } ]
}
```

## GET /api/orderflow

```json
{
  "symbol": "BTCUSDT",
  "orderflow": { "available": true, "trades": 500, "delta": 12.4, "cvd": 88.1,
    "buy_ratio": 0.57, "pressure": "buyers", "absorption": "none", "divergence": "none",
    "window_ms": 300000 },
  "note": "Executed-trade flow only. Displayed depth is not counted as volume."
}
```

## GET /api/signals/latest

```json
{
  "symbol": "BTCUSDT",
  "latest": {
    "id": "sig-…", "symbol": "BTCUSDT", "exchange": "binance", "timeframe": "4h",
    "direction": "WAIT", "score": 55.2, "grade": "C",
    "timestamp": 1765000000000, "bias": "range", "bias_reason": "…",
    "setup_type": "none", "plan": null,
    "factors": [ { "key": "htf_structure", "label": "4H market structure", "weight": 22.0,
      "score": 0.0, "passed": false, "detail": "…", "available": true, "required": true } ],
    "coverage": 0.82,
    "data_quality": { "score_coverage": 0.82, "blockers": ["…"], "risk": null },
    "passed_conditions": [], "failed_conditions": ["blocker: 4H structure is ranging/transitional"],
    "explanation": "No trade: …"
  },
  "active": null
}
```

`direction` is one of `LONG`, `SHORT`, `WAIT`, `INVALIDATED`.

## GET /api/signals/history

Query: `limit` (1–500), optional `symbol`.

```json
{ "signals": [ { "id": "…", "symbol": "BTCUSDT", "direction": "LONG", "score": 71.5, "created_at": "…" } ], "count": 1 }
```

## GET /api/alerts

Query: `limit` (1–500).

```json
{ "alerts": [ { "kind": "signal_long", "severity": "info", "symbol": "BTCUSDT",
  "message": "Long setup …", "timestamp": 1765000000000 } ] }
```

## GET /api/backtest

Query: `symbol`, `timeframe` (default `4h`), `bars` (200–3000, default 1200),
`warmup` (100–500, default 200, must be < bars).

```json
{
  "symbol": "BTCUSDT", "timeframe": "4h", "bars": 1200, "loaded_candles": 1200,
  "warmup": 200,
  "metrics": { "trades": 5, "win_rate": 0.4, "profit_factor": 3.79,
    "net_pnl": 309.0, "total_return": 0.0309, "max_drawdown": 0.0058,
    "average_r": 0.62, "max_consecutive_losses": 2 },
  "counts": { "signals_generated": 9, "orders_filled": 5, "orders_expired": 3, "orders_cancelled": 1 },
  "trades": [ { "direction": "LONG", "entry": 46000.0, "exit": 47800.0,
    "exit_time": 1764900000000, "r_multiple": 2.0, "pnl": 120.0, "exit_reason": "take_profit" } ],
  "assumptions": {
    "entry": "limit at the structural zone, filled only on a later bar",
    "fills": "stop-first when a bar contains both stop and target",
    "fees": "maker on entry, taker on exits",
    "slippage_bps": 3.0,
    "partials": "TP1 moves the stop to breakeven"
  },
  "notes": ["Historical L2 depth and CVD are unavailable and excluded."],
  "disclaimer": "Hypothetical simulation. Not indicative of future results."
}
```

## GET /api/execution

Always reports disabled:

```json
{ "execution_enabled": false, "auto_execution_configured": false,
  "reason": "Order execution is not implemented in this build." }
```

## GET /api/version

```json
{ "name": "liquidity-intelligence-ai", "version": "0.1.0", "api": "v1" }
```

## WebSocket /ws

Connect to `/ws?symbol=BTCUSDT`. The **first frame is always `snapshot`**.
Send the text `ping` to receive `{ "type": "pong", "timestamp": … }`.

Event frames:

```json
{ "type": "signal", "timestamp": 1765000000000, "signal": { "…": "…" } }
{ "type": "analysis", "timestamp": 1765000000000, "analysis": { "…": "…" } }
{ "type": "candle", "timestamp": 1765000000000, "candle": { "…": "…" } }
{ "type": "orderbook", "symbol": "BTCUSDT", "orderbook": { "…": "…" } }
{ "type": "orderflow", "symbol": "BTCUSDT", "orderflow": { "…": "…" } }
{ "type": "alert", "alert": { "kind": "…", "severity": "…", "message": "…" } }
{ "type": "quotes", "quotes": [ … ] }
{ "type": "health", "health": { "…": "…" } }
```

The server closes the socket on disconnect and removes the subscriber; clients
should reconnect with backoff (the bundled dashboard retries every 2.5 s).
