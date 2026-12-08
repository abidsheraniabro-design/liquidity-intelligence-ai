"""Application entry point.

Run with ``uvicorn backend.main:app`` or ``python -m backend.main``.
The 4H options engine is the primary analysis path; no order is ever placed.
"""

from __future__ import annotations

import logging
import sys

from .config import Settings
from .logging_config import configure_logging

logger = logging.getLogger(__name__)


def _build():
    settings = Settings.load()
    configure_logging(settings.log_level, json_logs=settings.log_json)
    from .api.app import create_app

    return create_app(settings), settings


app, settings = _build()


def main() -> None:
    import uvicorn

    logger.info(
        "Liquidity Intelligence AI starting on %s:%s (%s %s, primary 4H)",
        settings.host,
        settings.port,
        settings.exchange,
        settings.symbol,
    )
    uvicorn.run(
        "backend.main:app",
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        reload=False,
    )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
