# Deployment

## Requirements

- Python **3.11–3.13** (recommended and tested in CI)
- Optional: Docker 24+
- Optional: outbound HTTPS/WSS access to the chosen exchange

No API keys are required. The service uses public endpoints only.

## Docker (recommended)

```bash
cp .env.example .env
# edit .env if you want a different symbol/exchange
docker compose up --build -d
docker compose logs -f
# open http://127.0.0.1:8000
```

The container:

- runs as an unprivileged user (uid 10001),
- persists SQLite under the `liquidity-data` volume at `/data`,
- binds to `127.0.0.1` by default in `docker-compose.yml`,
- has a healthcheck against `/api/health`,
- drops new privileges.

To expose it on a LAN, change the port mapping to `"8000:8000"`. Put a TLS
reverse proxy (Caddy, nginx, Traefik) in front of it and restrict CORS. There is
no authentication built in; do **not** expose it directly to the internet.

## Local

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

The app serves both the JSON API and the dashboard from the same origin, so no
proxy or build step is needed.

## Environment

See `.env.example` for the full list. The most useful:

| Variable | Default | Notes |
|---|---|---|
| `LIQUIDITY_EXCHANGE` | `binance` | `binance`, `bybit`, `okx` |
| `LIQUIDITY_SYMBOL` | `BTCUSDT` | Focus symbol |
| `LIQUIDITY_WATCHLIST` | `BTCUSDT,ETHUSDT,SOLUSDT` | Comma-separated |
| `LIQUIDITY_TIMEFRAMES` | `4H,1H,15M,5M,1D` | `4h` is forced primary |
| `LIQUIDITY_WS_ENABLED` | `true` | Falls back to REST if unavailable |
| `LIQUIDITY_DATABASE_PATH` | `data/liquidity.db` | Set to `/data/…` in Docker |
| `LIQUIDITY_CORS_ORIGINS` | `*` | Restrict in production |
| `LIQUIDITY_AUTO_EXECUTION` | `false` | Ignored: execution is not implemented |
| `LIQUIDITY_LOG_JSON` | `true` | Structured logs |
| `BINANCE_API_KEY` | empty | Not needed; never sent to the browser |

Bybit uses its unified v5 spot endpoints; OKX uses its public v5 endpoints.
Override REST/WS bases only when using a reviewed proxy or mirror.

## Reverse proxy sketch (Caddy)

```caddy
liq.example.com {
    encode gzip
    reverse_proxy 127.0.0.1:8000 {
        flush_interval -1   # keep WebSocket frames streaming
    }
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options nosniff
        Referrer-Policy no-referrer
    }
}
```

## systemd

```ini
[Unit]
Description=Liquidity Intelligence AI
After=network-online.target

[Service]
User=liq
WorkingDirectory=/opt/liquidity-intelligence-ai
EnvironmentFile=/opt/liquidity-intelligence-ai/.env
ExecStart=/opt/liquidity-intelligence-ai/.venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8000
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/opt/liquidity-intelligence-ai/data

[Install]
WantedBy=multi-user.target
```

## Operations

- **Health** — `GET /api/health`. Check `last_error`, `ws_connected` and
  `database.available`.
- **Logs** — JSON by default; each line has a logger, level and message.
- **Audit data** — SQLite at `LIQUIDITY_DATABASE_PATH`. Delete the file while
  the service is stopped to reset. It is not required for analysis.
- **Backups** — the database is an audit log, not a source of truth. Back it up
  only if you care about signal history.
- **Upgrades** — rebuild the image, or pull and restart the service. There are
  no migrations.

## Scaling notes

- One process handles a small watchlist comfortably. The engine is async but
  the analysis is CPU-synchronous; use a process manager per symbol group if
  you scale far beyond a handful of symbols.
- Do not run multiple workers against the same SQLite file for write-heavy use.
- Order books are memory-bound; keep `LIQUIDITY_OB_LEVELS` and the watchlist
  reasonable on small devices.

## Troubleshooting

| Symptom | Check |
|---|---|
| `framework: starlette` in health | Pydantic v2 could not install; the API is identical |
| `orderbook.status: syncing` | Exchange WS blocked; REST polling resumes it |
| `data_quality.ok: false` | Exchange unreachable or thin history |
| `okx` timeouts | Network egress; switch to Binance/Bybit |
| No chart | `/assets/*` must be served; check the container has `frontend/` |
| Signals always `WAIT` | That is expected in ranging markets; inspect blocking conditions |

## CI

`.github/workflows/ci.yml` runs the test suite on Python 3.11–3.13 with WebSockets
disabled, then builds the Docker image. No secrets are required.
