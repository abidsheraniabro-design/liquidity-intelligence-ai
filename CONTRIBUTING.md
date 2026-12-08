# Contributing

Thanks for taking the time to help. This project is a research tool, and the
most valuable contributions are the ones that make it **more honest**, not more
exciting.

## Ground rules

1. **No fabricated data.** Never add a fallback that invents a candle, a price,
   a depth level, a CVD value or a win rate. Missing data must stay missing.
2. **Closed candles confirm.** Signal-affecting logic must use
   `closed_candles()`. The forming candle is display-only.
3. **4H stays primary.** Do not add logic that lets another timeframe confirm a
   signal without 4H structure.
4. **Keep the engines framework-free.** `backend/smc`, `backend/patterns`,
   `backend/indicators`, `backend/strategy`, `backend/risk` and
   `backend/backtesting` must not import FastAPI, Starlette, Pydantic, numpy,
   pandas, SQLite or plotting libraries.
5. **No execution.** Do not add an order path. If you need one, fork; it is
   deliberately out of scope here.
6. **Tests are deterministic.** No network in the suite. Add synthetic cases.

## Development setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -q
uvicorn backend.main:app --port 8000
```

The app serves the dashboard at `http://localhost:8000`.

## Before opening a PR

```bash
python -m compileall -q backend
pytest -q
python scripts/backtest.py --symbol BTCUSDT --bars 600      # optional, network
```

- Keep the diff focused; one concern per PR.
- Add a test for every behaviour change, especially in scoring, stops, risk and
  invalidation.
- Update `docs/METHODOLOGY.md` if you change a rule, weight or gate.
- Update `docs/API.md` if you change a payload.
- Do not commit `.env`, databases, logs, vendored caches or secrets.

## Code style

- Python 3.11+, `from __future__ import annotations`, type hints on public
  functions.
- Dataclasses in `backend/core/types.py`; no mutation of shared state without a
  lock.
- Comments explain **why**, not what.
- Frontend: no build step. Keep React UMD + htm + Lightweight Charts. Do not add
  a bundler or a CDN dependency; vendor the asset so the dashboard works
  offline.

## Tests that are especially welcome

- Order-book sequence gaps and resync behaviour.
- Stop/target ordering and partial fills in the backtest.
- Signal invalidation and deduplication.
- Risk-limit boundaries.
- Config secret scrubbing.
- API error mapping (400/404/503).

## Reporting bugs

Include:

- OS, Python version, whether you run Docker or direct,
- `GET /api/health` and `GET /api/version`,
- the exchange/symbol/timeframe,
- the exact command or query,
- relevant logs with secrets redacted.

For security issues, see [`SECURITY.md`](SECURITY.md) instead of opening a
public issue.

## License

By contributing you agree that your work is released under the MIT License.
