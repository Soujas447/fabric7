"""The MCP server: reachable in-process (how Fabric7's own agents call it) and over HTTP at /mcp.

The in-process path is the real MCP protocol over the SDK's in-memory transport: a child process
cannot open the store while the backend holds it (a Relate store has a single writer).
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient

import app  # noqa: F401 - puts the repository root on sys.path for mcp_server
from app.core.config import Settings
from app.core.database import ping
from app.main import app as api

live = pytest.mark.skipif(not ping(), reason="the Relate store could not be opened")

TOOLS = {"trace_severed_blast_radius", "compute_optimal_optical_detour", "audit_secondary_choke_points",
         "execute_spectrum_reallocation", "recall_incident_memory", "find_similar_incidents"}


@live
def test_tools_are_discoverable_and_callable_in_process():
    from mcp_server import connect
    from mcp_server.gemini_agent import _mcp_result

    async def go():
        async with connect() as s:
            names = {t.name for t in (await s.list_tools()).tools}
            res = _mcp_result(await s.call_tool("trace_severed_blast_radius", {"cable_id": "marea"}))
            return names, res

    names, res = asyncio.run(asyncio.wait_for(go(), timeout=120))
    assert names == TOOLS
    assert res["cable_name"] == "MAREA" and res["cypher_trace"]


@live
def test_tools_are_listed_over_streamable_http():
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with TestClient(api, base_url="http://localhost:8010") as c:  # /mcp refuses foreign Host headers
        r = c.post("/mcp/", json=body, headers=headers)
    assert r.status_code == 200, r.text[:300]
    assert {t["name"] for t in r.json()["result"]["tools"]} == TOOLS


@pytest.mark.parametrize("env,provider", [
    ({"ANTHROPIC_API_KEY": "x"}, "anthropic"),
    ({"GEMINI_API_KEY": "x"}, "gemini"),
    ({"GOOGLE_API_KEY": "x"}, "gemini"),
    ({"ANTHROPIC_API_KEY": "x", "FABRIC7_LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "y"}, "gemini"),
])
def test_provider_follows_the_key_the_judge_supplies(monkeypatch, env, provider):
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "FABRIC7_LLM_PROVIDER",
              "FABRIC7_GEMINI_API_KEY", "FABRIC7_ANTHROPIC_API_KEY", "FABRIC7_VERTEX_PROJECT_ID"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    s = Settings(_env_file=None)
    assert s.provider == provider and s.llm_available


def test_no_key_means_no_model(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "FABRIC7_GEMINI_API_KEY",
              "FABRIC7_ANTHROPIC_API_KEY", "FABRIC7_VERTEX_PROJECT_ID", "FABRIC7_LLM_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    assert not Settings(_env_file=None).llm_available
