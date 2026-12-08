# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and the project uses semantic
versioning.

## [0.1.0] — 2026-12-08

First public release.

### Added

- 4H-first analysis pipeline: swings, HH/HL/LH/LL, BOS, CHoCH, MSS.
- Order blocks, FVGs, inverse FVGs, breakers, mitigation blocks and
  mitigation/invalidation tracking.
- Liquidity pools, equal highs/lows, previous day/week extremes, sweeps, failed
  breakouts, premium/discount and OTE.
- Candlestick patterns: engulfing, hammer, shooting star, pin bar, rejection,
  inside/outside bar, doji and marubozu.
- Live L2 order book for Binance, Bybit and OKX with sequence validation,
  imbalance, depth concentration, persistent walls and spoofing heuristics.
- Executed-trade flow: delta, session CVD, buy ratio, absorption and divergence.
- Transparent 11-factor weighted score with coverage and confirmation gates.
- Structural trade plans with ATR-bounded stops, liquidity targets, position
  sizing, fees and slippage.
- Risk engine: 0.5% default risk, 1% hard cap, 1:2 minimum R:R, daily/weekly
  loss limits, spread and trade-count limits.
- Signal lifecycle with deduplication and `INVALIDATED` events.
- Bar-by-bar backtester with conservative fills, stop-first assumption, partial
  exits, fees, slippage and metrics.
- Alert dispatcher: console, webhook and Telegram with cooldowns.
- SQLite audit log that never gates analysis.
- Read-only JSON API + WebSocket snapshot/event protocol.
- No-build dashboard: vendored React 18 + htm + Lightweight Charts, signal hero,
  chart with structure markers and plan lines, trade plan, checklist, L2 ladder,
  flow, multi-timeframe context, event feed and backtest panel.
- Dockerfile, Compose stack, Makefile, CI workflow, 70 deterministic tests.
- Live HTTP/WebSocket smoke test (`scripts/smoke_test.py`) covering every
  endpoint, static assets and the snapshot-first protocol.
- Docs: architecture, methodology, API, risk, data honesty, deployment.

### Security

- Execution guard always refuses; no order path exists.
- Secret-like config fields are masked in API responses.
- Read-only operation by default.

### Known limitations

- Historical L2 depth and CVD are not reconstructed in backtests.
- OKX may be unreachable from some networks; failures are contained.
- Single-symbol backtest samples are small and prove nothing.
