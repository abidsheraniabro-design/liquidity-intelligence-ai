"""ASGI application factory.

Production target is FastAPI with Pydantic v2. Some minimal environments (for
example a phone without a Rust toolchain) cannot build ``pydantic-core``; in that
case the exact same Starlette routes are served instead. Both paths expose the
same JSON API and WebSocket protocol.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from ..config import Settings
from ..live import LiveEngine
from .handlers import ROUTES

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    engine: LiveEngine | None = None,
    start_engine: bool = True,
) -> Any:
    settings = settings or (engine.settings if engine else Settings.load())
    engine = engine or LiveEngine(settings)

    @asynccontextmanager
    async def lifespan(_app):
        if start_engine:
            await engine.start()
        try:
            yield
        finally:
            if start_engine:
                await engine.stop()

    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        symbol = (websocket.query_params.get("symbol") or engine.settings.symbol).upper()
        # Send the initial state before joining the broadcast fan-out so the
        # client always receives a snapshot first (events published while the
        # snapshot is being assembled cannot overtake it).
        try:
            await websocket.send_json(await engine.snapshot(symbol))
        except WebSocketDisconnect:
            return
        token = await engine.bus.subscribe(websocket.send_json)
        try:
            while True:
                message = await websocket.receive_text()
                if message == "ping":
                    await websocket.send_json({"type": "pong"})
                elif message.startswith("{\"type\":\"ping\""):
                    await websocket.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # client gone / serialisation issue
            logger.debug("websocket closed: %s", exc)
        finally:
            await engine.bus.unsubscribe(token)

    framework = "starlette"
    try:
        from fastapi import FastAPI

        app = FastAPI(
            title="Liquidity Intelligence AI",
            version="0.1.0",
            description=(
                "Smart Money Concepts, liquidity and order-flow intelligence. "
                "Rule-based research output, not financial advice."
            ),
            lifespan=lifespan,
        )
        framework = "fastapi"
        for path, handler, methods in ROUTES:
            app.add_api_route(path, handler, methods=methods, include_in_schema=True)
        app.add_api_websocket_route("/ws", websocket_endpoint)
    except Exception as exc:  # pragma: no cover - environment dependent
        logger.warning("FastAPI unavailable (%s); serving Starlette fallback", exc)
        from starlette.applications import Starlette
        from starlette.routing import Route, WebSocketRoute

        routes = [Route(path, handler, methods=methods) for path, handler, methods in ROUTES]
        routes.append(WebSocketRoute("/ws", websocket_endpoint))
        app = Starlette(routes=routes, lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    app.state.engine = engine
    app.state.framework = framework
    app.state.settings = settings

    frontend_dir = Path(__file__).resolve().parents[2] / "frontend"
    if frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app
