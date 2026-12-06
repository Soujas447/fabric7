"""Public demo: a model run that fails or stops early is finished by the Playbook (Relate store).

The model itself is replaced by stand-ins here, so these tests need no model and spend nothing.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import ping, run
from app.main import app

pytestmark = pytest.mark.skipif(not ping(), reason="the Relate store could not be opened")


@pytest.fixture()
def demo(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "llm_enabled", True)
    monkeypatch.setattr(s, "llm_provider", "gemini")
    monkeypatch.setattr(s, "gemini_api_key", "test-key-not-used")
    monkeypatch.setattr(s, "llm_fail_fast", True)
    monkeypatch.setattr(s, "auto_proof", False)
    with TestClient(app) as c:
        c.post("/api/reset")
        yield c
        c.post("/api/reset")


def _gemini(behaviour):
    async def fake_run_llm(cable_id, emit):
        if behaviour == "quota":
            raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
        await emit("agent.complete", {"restored": False, "mode": "llm", "reason": "the model did not complete a reallocation"})
        return {"restored": False, "mode": "llm", "reason": "the model did not complete a reallocation", "steps": []}
    return fake_run_llm


def _tunnels_on(cable: str) -> int:
    return run("MATCH (t:LogicalTunnel)-[:CARRIED_BY]->(:CableSystem {id: $c}) RETURN count(t) AS n",
               {"c": cable}, read_only=True, track=False).rows[0]["n"]


@pytest.mark.parametrize("behaviour", ["quota", "stopped-early"])
def test_playbook_finishes_when_gemini_cannot(demo, monkeypatch, behaviour):
    import mcp_server.agent_runner as runner

    monkeypatch.setattr(runner, "run_llm", _gemini(behaviour))
    assert demo.post("/api/chaos/anchor-drag", json={"cable_id": "dunant"}).status_code == 200
    assert demo.post("/api/agent/run", json={"mode": "llm"}).status_code == 200
    agent = demo.get("/api/state").json()["incident"]["agent"]
    assert agent["restored"] and agent["mode"] == "playbook"
    assert agent["restored_gpus"] == 65536 and agent["detour_latency_ms"] == pytest.approx(30.4075)
    assert _tunnels_on("dunant") == 0


def test_without_fail_fast_a_gemini_failure_is_reported(demo, monkeypatch):
    """Locally (no fail-fast) a failed Gemini run is shown as failed, never quietly replaced."""
    import mcp_server.agent_runner as runner

    monkeypatch.setattr(get_settings(), "llm_fail_fast", False)
    monkeypatch.setattr(runner, "run_llm", _gemini("quota"))
    demo.post("/api/chaos/anchor-drag", json={"cable_id": "dunant"})
    with pytest.raises(RuntimeError):
        demo.post("/api/agent/run", json={"mode": "llm"})
    assert _tunnels_on("dunant") > 0


def test_gemini_agent_completes_a_real_mcp_tool_call(monkeypatch):
    """The Gemini loop end to end with a scripted model: it calls a real tool over MCP, gets the result
    back, and finishes. Guards the tool-call path itself, which the fallback tests above stub out."""
    import asyncio
    from types import SimpleNamespace

    from google.genai import types

    from mcp_server import gemini_agent as ga

    call = types.FunctionCall(name="trace_severed_blast_radius", args={"cable_id": "dunant"})

    def turn(parts, calls):
        return SimpleNamespace(candidates=[SimpleNamespace(content=types.Content(role="model", parts=parts))],
                               function_calls=calls)

    turns = [turn([types.Part(function_call=call)], [call]), turn([types.Part.from_text(text="Done.")], [])]

    class Models:
        async def generate_content(self, **_kw):
            return turns.pop(0)

    monkeypatch.setattr(ga, "_client", lambda: SimpleNamespace(aio=SimpleNamespace(models=Models())))
    events = []

    async def emit(kind, payload):
        events.append(kind)

    result = asyncio.run(ga.run_gemini("dunant", emit, "system"))
    assert [s["tool"] for s in result["steps"]] == ["trace_severed_blast_radius"]
    assert "error" not in result["steps"][0]["result"], result["steps"][0]["result"].get("error")
    assert "agent.tool_result" in events and not turns
