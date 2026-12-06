"""Fabric7 MCP server package.

The tools run in the process that owns the embedded Relate store, so the backend directory is placed
on sys.path here and the tools share the backend's engine and settings.
"""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@asynccontextmanager
async def connect():
    """An MCP client session to the Fabric7 server over the SDK's in-memory transport.

    The agents speak real MCP (initialize, list_tools, call_tool) to the same FastMCP server that
    /mcp serves over HTTP, without starting a second process: a Relate store has one writer, and the
    tools must run where the store is open.
    """
    from mcp.shared.memory import create_connected_server_and_client_session

    from mcp_server.server import mcp

    async with create_connected_server_and_client_session(mcp) as session:
        yield session
