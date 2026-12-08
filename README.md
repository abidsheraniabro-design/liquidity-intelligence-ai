# Liquidity Intelligence AI

**Read-only Smart Money Concepts (SMC/ICT), liquidity and Level-2 order-flow research for crypto markets.**
The **4H timeframe is the decision timeframe**; lower timeframes only provide context. Every output is rule-based,
explainable and conservative: the engine prefers **NO TRADE** over a weak setup.

> This project does **not** place orders. It is a research and education tool, not financial advice.
> A weighted score is a checklist result, **not** a probability of winning.

---

## What it does

- **Market structure** — confirmed swing pivots, HH/HL/LH/LL labels, BOS, CHoCH and MSS, with the confirming bar recorded.
- **SMC zones** — order blocks (displacement-confirmed), fair value gaps, inverse FVGs, breaker blocks, mitigation blocks, mitigation/invalidation tracking.
- **Liquidity** — equal highs/lows, recent swing levels, previous day/week extremes, buy-side vs sell-side pools, sweep detection, failed breakouts, premium/discount and OTE.
- **Candlestick patterns** — engulfing, hammer/shooting star, pin bar, rejection, inside/outside bars, doji and more, scored by body/wick geometry.
- **Live L2 order book** — snapshot + diff synchronisation with sequence validation, imbalance, depth concentration, persistent liquidity walls, spoofing heuristics, spread quality.
- **Order flow** — executed-trade delta, session CVD, buy ratio, absorption and divergence. Displayed depth is never counted as volume.
- **Signal** — `LONG` / `SHORT` / `WAIT` / `INVALIDATED`, a transparent 11-factor weighted score, coverage reporting and a checklist of blocking conditions.
- **Trade plan** — structural entry zone, structural stop (ATR-bounded), liquidity-based targets with measured-extension fallback, position size from risk, fee/slippage estimates.
- **Risk** — 0.5% per trade (hard cap 1%), max 1 concurrent position by default, daily/weekly loss limits, spread and trade-count limits.
- **Backtesting** — closed candles only, no look-ahead, limit fills on later bars, stop-first when SL/TP share a bar, fees and slippage on every exit, partial exits.
- **Dashboard** — no-build React + Lightweight Charts, live WebSocket feed, fall back to REST polling, order-book ladder, flow, MTF, alerts, backtest panel.
- **Alerts** — console, webhook and Telegram, with per-event cooldowns. Secrets stay server-side.

## What it is not

- Not an execution bot. `backend/execution/guard.py` refuses order execution by design.
- Not a prediction engine. Scores are transparent weighted checklists; the score is deliberately not called a probability.
- Not a source of invented data. Missing candles, depth or trades are reported as **unavailable**; gaps raise errors instead of corrupting the book.
- Not a guarantee. Backtests are hypothetical, small samples prove nothing, and crypto markets can gap through stops.

---

## Architecture

```
 exchange REST / WebSocket
        │
        ▼
 backend/exchanges/            Binance · Bybit · OKX adapters (REST + WS parsing)
        │
        ▼
 backend/market_data/          candle cache, freshness, closed/forming split
 backend/orderbook/            L2 book, imbalance, walls, spoof heuristics, CVD
        │
        ▼
 backend/smc/                  swings → structure → OBs/FVGs → liquidity → premium/discount
 backend/patterns/             candlestick geometry
 backend/indicators/           ATR, EMA, relative volume, volatility percentile
        │
        ▼
 backend/strategy/             context → scoring → trade plan → decision gate
        │
        ├── backend/signals/   lifecycle: active, invalidated, deduplicated alerts
        ├── backend/alerts/    console / webhook / Telegram
        ├── backend/database/  SQLite audit log (optional, never gates analysis)
        └── backend/websocket/ in-process pub/sub fan-out
        │
        ▼
 backend/api/                  Starlette/FastAPI JSON API + /ws
 frontend/                     vendored React 18 + htm + Lightweight Charts (no build)
```

Design rules:

1. **Framework-independent engines.** All quant logic uses plain dataclasses in `backend/core/types.py`; no numpy, pandas, pydantic or ORM inside them. This keeps the math testable and portable.
2. **Closed candles confirm.** The forming bar is displayed as provisional but never used to confirm structure or a signal.
3. **Sequence safety.** Binance `lastUpdateId`, Bybit `seq`, OKX `prevSeq` and optional CRC checks are enforced. A gap raises `SequenceGapError`, marks the book `syncing` and forces a resync.
4. **No silent degradation.** Missing data becomes an explicit `available: false` factor or a `data unavailable` API response.
5. **Read-only by construction.** No execution adapter is bundled; the API exposes an `execution_enabled: false` contract.

## Quick start

### Docker (recommended)

```bash
git clone https://github.com/<you>/liquidity-intelligence-ai.git
cd liquidity-intelligence-ai
cp .env.example .env
docker compose up --build
# open http://localhost:8000
```

### Local Python (3.11–3.13)

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

`websockets` is required for live exchange streams; without it the app still runs using REST polling.

### Tests

```bash
pytest            # 70 tests, no network required
```

For a live end-to-end check against the exchange (network required; starts a
temporary server and exercises every endpoint plus the WebSocket):

```bash
python scripts/smoke_test.py
# or against a server that is already running:
python scripts/smoke_test.py --base-url http://127.0.0.1:8000
```

## Configuration

All variables live in `.env.example`; the `LIQUIDITY_` prefix is used for engine settings.
Secrets (`BINANCE_API_KEY`, `TELEGRAM_BOT_TOKEN`, …) are read server-side only and are scrubbed from `/api/config`.

Key defaults:

| Setting | Default | Meaning |
|---|---|---|
| `LIQUIDITY_EXCHANGE` | `binance` | `binance`, `bybit` or `okx` |
| `LIQUIDITY_SYMBOL` | `BTCUSDT` | Focus symbol |
| `LIQUIDITY_TIMEFRAMES` | `4H,1H,15M,5M,1D` | 4H is injected and fixed as primary |
| `LIQUIDITY_RISK_PER_TRADE` | `0.005` | 0.5% of equity |
| `LIQUIDITY_MAX_RISK_PER_TRADE` | `0.01` | Hard 1% ceiling |
| `LIQUIDITY_MIN_RISK_REWARD` | `2.0` | Minimum 1:2 |
| `LIQUIDITY_MIN_SCORE` | `65` | Score gate |
| `LIQUIDITY_MIN_COVERAGE` | `0.55` | Required weighted data coverage |
| `LIQUIDITY_MAX_SPREAD` | `20` bps | Refuses entries in thin books |
| `LIQUIDITY_AUTO_EXECUTION` | `false` | Execution is not implemented |

## API

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | Uptime, streams, DB, errors, execution flag |
| GET | `/api/config` | Sanitised settings + execution contract |
| GET | `/api/market/candles?symbol=&timeframe=&limit=` | Closed + forming candles, quality report |
| GET | `/api/market/watchlist` | 24h quotes for the watchlist |
| GET | `/api/analysis?symbol=` | Full context + signal (cached ≤5 s) |
| GET | `/api/snapshot?symbol=` | Dashboard bootstrap payload |
| GET | `/api/orderbook?symbol=&depth=` | Depth ladder + metrics + walls |
| GET | `/api/orderflow?symbol=` | Executed-trade flow |
| GET | `/api/signals/latest?symbol=` | Latest and active signal |
| GET | `/api/signals/history?limit=` | Persisted signals |
| GET | `/api/alerts?limit=` | Persisted alerts |
| GET | `/api/backtest?symbol=&bars=&warmup=` | Historical simulation |
| GET | `/api/execution` | Always reports execution disabled |
| WS | `/ws?symbol=` | Snapshot first, then live events |

WebSocket message types: `snapshot`, `signal`, `analysis`, `candle`, `orderbook`, `orderflow`, `alert`, `quotes`, `health`, `pong`.
See [`docs/API.md`](docs/API.md) for payload examples and status codes.

## Signal semantics

| Direction | Meaning |
|---|---|
| `LONG` / `SHORT` | Structure, confluence, risk/reward and risk limits all pass **now** |
| `WAIT` | A valid bias may exist, but the setup is unconfirmed, low-scoring, low-coverage or blocked by risk |
| `INVALIDATED` | An earlier active setup hit its structural stop or an opposing CHoCH |

The score is the weighted average of available factors only, scaled to 100. Missing factors are reported as
unavailable and lower **coverage**; when coverage is below the configured minimum the engine refuses to act.
See [`docs/METHODOLOGY.md`](docs/METHODOLOGY.md) for every rule and weight.

## Backtesting

```bash
python scripts/backtest.py --symbol BTCUSDT --bars 2000 --warmup 220
```

The simulator uses closed candles only, evaluates a signal at bar *i* and can only fill on later bars,
assumes stop-first when a bar contains both the stop and a target, and charges maker fees on entry and taker
fees plus slippage on every exit. Targets are only filled when price trades through them.

**It does not simulate historical order-book depth or CVD** because that data is not reliably reconstructible.
Those factors are excluded from backtest scoring and the report says so.

## Repository layout

```
backend/            Python engine + API (63 modules)
frontend/           no-build dashboard (vendored assets)
tests/              pytest suite, deterministic synthetic data only
docs/               architecture, methodology, API, risk
scripts/            CLI backtest and launcher
Dockerfile, docker-compose.yml
.github/workflows/  CI
```

## Security & privacy

- Public market data only by default; no API keys are required to run.
- The browser receives only sanitised configuration; secret-like fields are masked.
- CORS is configurable; the default `*` is convenient locally but should be restricted in production.
- Alerts can leave the machine only if you explicitly configure a webhook or Telegram bot.
- There is no order execution path.

## Limitations

- 4H confirmation means signals lag the forming candle by design.
- Order-book analysis is only as good as the venue's public depth; spoofing heuristics are descriptive, not verdicts.
- Liquidity pools are geometric observations, not evidence of intent.
- OKX is optional and may be unreachable from some networks; failures are contained.
- Backtest samples for a single symbol/timeframe are small. Do not extrapolate.

## Contributing

Bug reports and focused PRs are welcome. Please keep the invariants intact: closed-candle confirmation,
explicit unavailable data, sequence validation, read-only execution, and no fabricated numbers.
See [`CONTRIBUTING.md`](CONTRIBUTING.md).

## License

MIT — see [`LICENSE`](LICENSE).

---

**Disclaimer.** This software is provided for research and education. It is not financial advice, it does not
execute trades, and it cannot guarantee accuracy or profitability. Crypto derivatives are risky; you can lose
more than you expect. Always validate any idea independently and use stops.
