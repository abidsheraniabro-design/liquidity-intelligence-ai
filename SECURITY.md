# Security policy

## Scope

This service reads **public** market data and never places orders. It has no
authentication layer of its own, so it must be run behind a trusted network
boundary (localhost, VPN, or a TLS reverse proxy with access control).

## Reporting a vulnerability

Please do **not** open a public issue for a vulnerability. Contact the
maintainer privately (for example via the GitHub profile linked in the
repository) with:

- a description and impact,
- reproduction steps,
- affected version/commit,
- any suggested fix.

You will get an acknowledgement as soon as reasonably possible. Please allow
time for a fix before disclosure.

## Design guarantees

- **No execution path.** `backend/execution/guard.py` always raises. There is no
  order adapter, no signing code and no withdrawal code.
- **No secrets in responses.** `Settings.public_dict()` masks fields whose names
  contain `secret`, `token`, `passphrase`, `webhook`, `api_key`, `apikey`,
  `private_key` or `credential`. This is tested.
- **No secrets in the browser bundle.** The frontend only calls same-origin JSON
  endpoints; there is no key injection.
- **Read-only by default.** `LIQUIDITY_READ_ONLY=true` is the default.
- **Contained failures.** Exchange errors, database errors and WebSocket errors
  are logged and surfaced; they do not expose stack traces or credentials to
  clients.

## Hardening checklist

- [ ] Bind to `127.0.0.1` or a private interface.
- [ ] Put TLS and authentication in front of any remote deployment.
- [ ] Restrict `LIQUIDITY_CORS_ORIGINS` instead of `*`.
- [ ] Run as an unprivileged user (the Docker image uses uid 10001).
- [ ] Keep dependencies updated; CI builds the image on every push.
- [ ] Do not add trade-enabled exchange keys. They are not needed and increase
      blast radius if the host is compromised.
- [ ] Treat the SQLite file as sensitive: it contains your signal history.
- [ ] Review webhook/Telegram endpoints before enabling alerts.

## Dependencies

Runtime: FastAPI, Starlette, Uvicorn, Pydantic v2, HTTPX, optional WebSockets.
Dev: pytest. The frontend vendors React 18, htm and Lightweight Charts; keep
their versions pinned and review updates.

## Out of scope

- Profitability or trading losses.
- Exchange-side account security.
- Data accuracy of third-party venues.
- Misconfiguration that exposes an unauthenticated instance to the internet.
