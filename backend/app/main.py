"""FastAPI application entrypoint.

    uvicorn app.main:app --port 8010          (from backend/)

The Relate store opens in this process at start-up; there is no database to connect to. The Fabric7
MCP server is mounted at /mcp (streamable HTTP), so any MCP client can drive the running demo.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import app  # noqa: F401 - puts the repository root on sys.path for mcp_server
from app.api import routes, ws
from app.core.config import get_settings

async def _stream_engine_telemetry() -> None:
    """Push a Relate engine snapshot to every client whenever statements ran, at most 5x per second."""
    from app.api.ws import bus
    from app.core.telemetry import telemetry

    seen = -1
    while True:
        await asyncio.sleep(0.2)
        if telemetry.version != seen:
            seen = telemetry.version
            await bus.publish("engine.stats", telemetry.snapshot())


async def _reset_idle_incidents(minutes: float) -> None:
    """Public demo: return to the start screen when an incident has been left alone for `minutes`."""
    import time

    from app.api.ws import bus
    from app.services.chaos_engine import chaos

    while True:
        await asyncio.sleep(30)
        inc = chaos.snapshot().get("incident")
        if not inc or routes._agent_lock.locked():
            continue
        last = inc.get("resolved_at") or inc.get("agent_started_at") or inc["started_at"]
        if time.time() - last > minutes * 60:
            await bus.publish("reset", await asyncio.to_thread(chaos.reset))


@asynccontextmanager
async def lifespan(_: FastAPI):
    from app.core.database import shutdown
    from app.services.bootstrap import ensure_ready
    from mcp_server.server import mcp

    await asyncio.to_thread(ensure_ready)
    tasks = [asyncio.create_task(_stream_engine_telemetry())]
    if get_settings().idle_reset_minutes > 0:
        tasks.append(asyncio.create_task(_reset_idle_incidents(get_settings().idle_reset_minutes)))
    mcp._session_manager = None  # an MCP session manager runs once; start a fresh one per lifespan
    _mcp_app.current = mcp.streamable_http_app()
    async with mcp.session_manager.run():
        yield
    _mcp_app.current = None
    for task in tasks:
        task.cancel()
    await asyncio.to_thread(shutdown)  # checkpoint and close the store


api = FastAPI(title="Fabric7 control plane", version="1.0.0", lifespan=lifespan)
api.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
api.include_router(routes.router)
api.include_router(ws.router)


class _McpApp:
    """/mcp forwards to the MCP app built for the current lifespan (see lifespan above)."""

    current = None

    async def __call__(self, scope, receive, send) -> None:
        if self.current is None:
            from starlette.responses import PlainTextResponse

            await PlainTextResponse("MCP server is starting", status_code=503)(scope, receive, send)
            return
        await self.current(scope, receive, send)


_mcp_app = _McpApp()
api.mount("/mcp", _mcp_app)

app = api
