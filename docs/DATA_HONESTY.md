# Data honesty

This project is built around one rule: **if the data is not there, say so.**

## What is real

- Candles, depth, trades and tickers come from public exchange REST/WebSocket
  endpoints.
- Every analysis records its data quality: closed-candle count, missing bars,
  age, feed status and the risk verdict.
- Order-book depth is synchronised with the venue's sequence rules. A gap is an
  error, not something to paper over.
- Executed-trade flow (delta, CVD) is computed only from public trades.

## What is derived

- Swings, BOS/CHoCH/MSS, order blocks, FVGs, pools, sweeps, premium/discount,
  patterns and scores are **geometric/model outputs**. They describe structure;
  they do not reveal intent.
- Imbalance, walls and spoofing heuristics describe displayed liquidity. A wall
  can disappear without being a spoof, and a spoof can be invisible to this
  heuristic.
- The score is a weighted checklist, **not** a probability. A score of 72 does
  not mean a 72% chance.

## What is never done

| Temptation | Behaviour instead |
|---|---|
| Fill a missing candle | `missing_bars` is reported; analysis refuses below 50 closed bars |
| Interpolate depth | Book stays `syncing` until a valid snapshot |
| Treat displayed size as volume | CVD uses executed trades only; the UI says so |
| Backfill CVD into a backtest | CVD factors are excluded and the limitation is in the report |
| Invent a signal when data is down | `WAIT` with an explicit blocker |
| Widen a stop to fit a trade | Stop is rejected beyond 3 ATR |
| Promise accuracy | Every output carries a research disclaimer |
| Hide a failure | Errors surface in `last_error`, `health`, alerts and API status |

## Multi-timeframe honesty

- 4H is mandatory and fixed as primary.
- Every other timeframe is optional. If a lower timeframe fails to load, its
  view is `available: false`; the 4H signal is unaffected.
- The dashboard shows `N/A` rather than a guessed trend.

## Backtest honesty

- Signals are evaluated on closed bars and can only fill later.
- Stop-first assumption when a bar contains both stop and target.
- Limit entries are not filled unless price trades through the level.
- Fees, slippage and partial exits are modelled.
- Historical order-book depth and trade flow are **not** reconstructed. Any
  score that relies on them is reported as unavailable in the simulation.
- Samples of a few dozen trades are anecdotes. The report states this.

## Network failure behaviour

- REST calls retry with backoff and then raise `ExchangeError`; the service
  returns the last good cache with an `age_ms` stamp if one exists.
- WebSocket reconnects; the book is marked `syncing` between snapshots.
- OKX may be unreachable from some networks. Failures are contained per symbol.
- A dead database is logged and ignored; analysis continues.

## Verifying the claims

```bash
pytest                                    # 69 deterministic tests
python scripts/backtest.py --symbol BTCUSDT --bars 2000
curl -s localhost:8000/api/config | jq    # no secrets in the payload
curl -s localhost:8000/api/health | jq    # feed/db/error status
```

If you find a path that fabricates data, that is a bug. Please open an issue.
