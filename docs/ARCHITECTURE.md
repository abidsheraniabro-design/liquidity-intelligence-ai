# Architecture

## Goals

1. **Explainable** — every number in a signal can be traced to a rule.
2. **Honest** — absent data is reported as absent, never synthesised.
3. **Portable** — quant logic has no framework, database or plotting dependency.
4. **Safe** — analysis only; no order path exists in this repository.
5. **Testable** — deterministic inputs and outputs; the suite needs no network.

## Layers

```
        exchange REST + WebSocket
                  │
   ┌──────────────▼──────────────┐
   │ backend/exchanges           │  Binance · Bybit · OKX
   │  base.py / binance.py ...   │  REST pages, WS subscribe/parse,
   └──────────────┬──────────────┘  retry with backoff, sequence checks
                  │
   ┌──────────────▼──────────────┐
   │ backend/market_data         │  candle cache, freshness, closed vs
   │  service.py                 │  forming split, multi-timeframe views
   └───────┬──────────────┬──────┘
           │              │
   ┌───────▼──────┐  ┌────▼─────────────┐
   │ backend/     │  │ backend/orderbook│  L2 book, imbalance, walls,
   │ indicators   │  │  book/engine/    │  spoof heuristics, depth metrics
   │ candle series│  │  order_flow      │
   └───────┬──────┘  └────┬─────────────┘
           │              │
   ┌───────▼──────────────▼──────┐
   │ backend/smc                 │  swings → structure → OBs/FVGs →
   │ backend/patterns            │  liquidity → premium/discount
   └──────────────┬──────────────┘
                  │
   ┌──────────────▼──────────────┐
   │ backend/strategy            │  context → scoring → trade plan →
   │  pipeline.py                │  decision gate
   └───┬──────────┬──────────┬───┘
       │          │          │
  ┌────▼───┐ ┌────▼────┐ ┌───▼─────────┐
  │signals │ │ alerts  │ │ database    │  lifecycle, dispatch, audit log
  └────┬───┘ └────┬────┘ └───┬─────────┘
       └──────────┴──────────┘
                  │
   ┌──────────────▼──────────────┐
   │ backend/websocket  EventBus │  in-process pub/sub fan-out
   │ backend/live.py             │  polling + stream loops, health
   │ backend/api                 │  JSON routes + /ws
   └──────────────┬──────────────┘
                  │
   ┌──────────────▼──────────────┐
   │ frontend/                   │  vendored React 18 + htm +
   │  index.html / src/app.js    │  Lightweight Charts, no build step
   └─────────────────────────────┘
```

## Module responsibilities

| Package | Responsibility |
|---|---|
| `backend/core` | Dataclasses (`Candle`, `Signal`, `TradePlan`, …), config, timeframes, math, errors, logging |
| `backend/indicators` | ATR, EMA/SMA, relative volume, realised volatility, volatility percentile |
| `backend/candle_series` | Rolling candle series and closed/forming helpers |
| `backend/smc` | Swings, market structure (BOS/CHoCH/MSS), order blocks, FVGs, liquidity pools/sweeps, premium/discount |
| `backend/patterns` | Candlestick geometry and pattern hits |
| `backend/orderbook` | Book synchronisation, depth metrics, walls, spoofing heuristics, trade flow/CVD |
| `backend/exchanges` | Venue adapters (public endpoints only) |
| `backend/market_data` | Caching, context assembly, multi-timeframe analysis, quotes |
| `backend/strategy` | Context, 11-factor scoring, trade-plan construction, decision gate |
| `backend/signals` | Lifecycle, deduplication, invalidation |
| `backend/risk` | Position sizing and limit checks |
| `backend/backtesting` | Bar-by-bar simulation, metrics, history paging |
| `backend/alerts` | Console, webhook, Telegram dispatch with cooldowns |
| `backend/database` | SQLite audit log; failure never stops analysis |
| `backend/websocket` | Event bus and subscriber fan-out |
| `backend/live.py` | Orchestration loops and health |
| `backend/api` | Route handlers, app factory, WS endpoint |
| `backend/execution` | Guard that always refuses execution |

## Key invariants

1. **Closed candles only confirm.** `closed_candles()` drops any candle whose
   close time is in the future; structure, scoring and plans are computed on that
   list. The forming candle is displayed separately as provisional.
2. **4H is the decision timeframe.** `TimeframeConfig.validate()` normalises the
   list, forces `4h` to be present and rejects a different primary. Lower
   timeframes are context only.
3. **Analysis never blocks on the audit log.** If SQLite cannot open, the store
   reports `available: false` and all writes become no-ops.
4. **Order-book gaps force a resync.** Applying an update with a missing
   sequence raises `SequenceGapError`; the book is marked `syncing` and depth
   factors are excluded until a fresh snapshot is applied.
5. **Execution is unreachable.** `backend/execution/guard.py` raises
   `ConfigurationError` unconditionally. `/api/execution` reports
   `execution_enabled: false` even if `LIQUIDITY_AUTO_EXECUTION=true`.
6. **Secrets stay server-side.** `Settings.public_dict()` masks any key whose
   name contains `secret`, `token`, `passphrase`, `webhook`, `api_key`, `apikey`,
   `private_key` or `credential`.
7. **No fabricated market data.** REST/WS failures surface as `unavailable`
   statuses and error messages; the engine does not interpolate candles or depth.

## Runtime model

`LiveEngine` owns:

- one market-data service (candle + book + trade caches),
- the signal service (latest/active per symbol),
- the alert dispatcher,
- the SQLite store,
- the `EventBus`,
- background tasks: a poll loop and, when `websockets` is installed, a stream
  loop per watched symbol.

On startup it seeds candles and recent trades, then publishes a `snapshot` to
each new WebSocket subscriber before any live event. On shutdown it cancels and
awaits all tasks and closes exchange clients.

## Framework fallback

The production target is FastAPI + Pydantic v2. On environments where
`pydantic-core` cannot be built (for example a phone without a Rust toolchain),
`create_app()` logs a warning and installs the identical handlers on a plain
Starlette app. The wire format does not change. Tests exercise the fallback and
accept either framework.

## Frontend

- `index.html` loads vendored UMD builds of React, ReactDOM, htm and
  Lightweight Charts from `/assets`.
- `src/app.js` is a single React tree: signal hero, 4H chart with structure
  markers and plan lines, trade plan, confluence checklist, L2 ladder, executed
  flow, multi-timeframe context, event feed and backtest runner.
- Data arrives over `/ws`; if the socket is unavailable the app polls
  `/api/snapshot` every 30 s.
- No secrets, no build step, no external CDN at runtime.
