"""Gemini as the Fabric7 agent's reasoning model, choosing tools over MCP.

The agent does not import the tools. It opens an MCP session to the Fabric7 FastMCP server
(mcp_server.connect), discovers the tools with MCP `list_tools`, hands their schemas to Gemini,
and executes whatever Gemini selects with MCP `call_tool`. Every call streams to the UI as it
happens.

Credentials: GEMINI_API_KEY (Google AI Studio), or, when FABRIC7_VERTEX_PROJECT_ID is set,
Vertex AI with Application Default Credentials.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.core.config import get_settings

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]
MAX_TURNS = 12
# Vertex latency is long-tailed (most turns take seconds, a few never return), so a stuck turn is
# abandoned and retried; only when every attempt hangs does the run fail, loudly.
TURN_TIMEOUT_S = 45.0
TURN_ATTEMPTS = 3
QUOTA_BACKOFF_S = (5, 15, 30)  # waits after a 429, per attempt
REPO_ROOT = Path(__file__).resolve().parents[1]


def _client():
    from google import genai

    s = get_settings()
    if s.gemini_api_key and not s.vertex_project_id:
        return genai.Client(api_key=s.gemini_api_key)
    if not s.vertex_project_id:
        raise RuntimeError("set GEMINI_API_KEY (or FABRIC7_VERTEX_PROJECT_ID for Vertex AI)")
    import google.auth

    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"],
                                   quota_project_id=s.vertex_project_id)
    return genai.Client(vertexai=True, project=s.vertex_project_id, location=s.vertex_region, credentials=creds)


def _slim(result: dict[str, Any]) -> dict[str, Any]:
    """What the model needs to reason; the full traces still go to the UI."""
    drop = {"cypher_trace", "roadm_configuration_payload"}
    return json.loads(json.dumps({k: v for k, v in result.items() if k not in drop}, default=str))


def _mcp_result(res: Any) -> dict[str, Any]:
    """Decode an MCP CallToolResult into the tool's dict."""
    text = "".join(getattr(c, "text", "") for c in (res.content or []))
    if getattr(res, "isError", False):
        return {"error": text or "tool error"}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {"error": f"non-JSON tool result: {text[:200]}"}
    return data.get("result", data) if isinstance(data, dict) and set(data) == {"result"} else data


async def run_gemini(cable_id: str, emit: Emit, system_prompt: str) -> dict[str, Any]:
    from google.genai import types

    from mcp_server import connect

    s = get_settings()
    started = time.perf_counter()
    steps: list[dict[str, Any]] = []
    # Announce first: credential discovery and server start-up must not leave the UI waiting.
    await emit("agent.start", {"mode": "llm", "cable_id": cable_id, "model": s.gemini_model, "provider": "gemini",
                               "transport": "mcp"})
    client = await asyncio.to_thread(_client)

    summary = ""
    async with connect() as session:
        listed = (await session.list_tools()).tools
        await emit("agent.mcp", {"server": "fabric7", "tools": [t.name for t in listed]})

        tool = types.Tool(function_declarations=[
            types.FunctionDeclaration(name=t.name, description=t.description or "",
                                      parameters_json_schema=t.inputSchema)
            for t in listed
        ])
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=[tool],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            # The procedure is short and explicit; deep thinking only adds latency on every turn.
            thinking_config=types.ThinkingConfig(thinking_level="low"),
        )
        contents: list[Any] = [types.Content(role="user", parts=[types.Part.from_text(
            text=f"ALERT: anchor drag reported on cable '{cable_id}'. Gradient sync between US-East-Ashburn "
                 "and EU-West-Dublin has stalled. Restore it.")])]

        # A public demo gives up on a busy model quickly; the API then lets the Playbook finish the fix.
        attempts, turn_timeout, backoff = ((2, 25.0, (5,)) if s.llm_fail_fast
                                           else (TURN_ATTEMPTS, TURN_TIMEOUT_S, QUOTA_BACKOFF_S))
        for _ in range(MAX_TURNS):
            for attempt in range(1, attempts + 1):
                try:
                    response = await asyncio.wait_for(
                        client.aio.models.generate_content(model=s.gemini_model, contents=contents, config=config),
                        timeout=turn_timeout)
                    break
                except asyncio.TimeoutError:
                    if attempt == attempts:
                        raise RuntimeError(f"{s.gemini_model} did not answer in {attempts} tries of "
                                           f"{turn_timeout:.0f} s each") from None
                    await emit("agent.thought", {"text": f"{s.gemini_model} is slow to answer; asking again."})
                except Exception as exc:
                    # 429: the quota is momentarily used up. 503: the model is busy. Both usually clear in seconds.
                    limited, busy = "RESOURCE_EXHAUSTED" in str(exc), "UNAVAILABLE" in str(exc)
                    if not (limited or busy) or attempt == attempts:
                        raise
                    await emit("agent.thought", {"text": "Gemini is rate-limiting; waiting, then asking again." if limited
                                                 else "Gemini is busy right now; waiting, then asking again."})
                    await asyncio.sleep(backoff[attempt - 1])
            candidate = response.candidates[0] if response.candidates else None
            if candidate is None or candidate.content is None:
                summary = "Model returned no content."
                break
            contents.append(candidate.content)  # keep thought signatures intact for the next turn
            text = "".join(p.text for p in candidate.content.parts or []
                           if getattr(p, "text", None) and not p.thought)
            if text.strip():
                await emit("agent.thought", {"text": text.strip()})
            calls = response.function_calls or []
            if not calls:
                summary = text.strip()
                break
            replies = []
            for call in calls:
                args = dict(call.args or {})
                n = len(steps) + 1
                await emit("agent.tool_call", {"step": n, "tool": call.name, "arguments": args, "via": "mcp"})
                t0 = time.perf_counter()
                try:
                    result = _mcp_result(await session.call_tool(call.name, args))
                except Exception as exc:  # report bad arguments back to the model instead of failing the run
                    result = {"error": f"{type(exc).__name__}: {exc}"}
                await emit("agent.tool_result", {"step": n, "tool": call.name, "result": result, "via": "mcp",
                                                 "tool_wall_ms": round((time.perf_counter() - t0) * 1000, 3)})
                steps.append({"tool": call.name, "result": result})
                replies.append(types.Part.from_function_response(name=call.name, response=_slim(result)))
            contents.append(types.Content(role="user", parts=replies))  # function responses go back as the user turn

    detour = next((x["result"] for x in reversed(steps) if x["tool"] == "compute_optimal_optical_detour"), None)
    realloc = next((x["result"] for x in reversed(steps) if x["tool"] == "execute_spectrum_reallocation"), None)
    blast = next((x["result"] for x in steps if x["tool"] == "trace_severed_blast_radius"), {}) or {}
    restored = bool(realloc and str(realloc.get("status", "")).startswith("APPLIED"))
    chosen = None
    if restored and detour:
        applied = [u["span_id"] for u in realloc["updated_spans"]]
        chosen = next((c for c in detour["candidates"] if [h["span_id"] for h in c["hops"]] == applied), None)
    tunnels = blast.get("affected_tunnels", [])
    base = tunnels[0]["baseline_latency_ms"] if tunnels else None
    rebound = {r["tunnel_id"] for r in (realloc or {}).get("rebound_tunnels", [])}
    moved = [t for t in tunnels if t["tunnel_id"] in rebound]
    riders = {j for t in moved for j in t.get("jobs", [])}
    route_ms = (realloc or {}).get("route_latency_ms")
    from mcp_server.agent_runner import _still_down

    result = {
        "restored": restored,
        "mode": "llm",
        "transport": "mcp",
        "model": s.gemini_model,
        "reason": None if restored else "the model did not complete a reallocation",
        "summary": summary,
        "traffic_class": moved[0]["traffic_class"] if moved else None,
        "detour": chosen,
        "rerouted_tunnels": [t["tunnel_id"] for t in moved],
        "still_down": _still_down(blast, {t["tunnel_id"] for t in moved}),
        "restored_rings": sorted({r for t in moved for r in t.get("rings", [])}),
        "restored_gpus": sum(j["gpu_count"] for j in blast.get("affected_jobs", []) if j["job_id"] in riders),
        "spectrum_tbps": (realloc or {}).get("roadm_configuration_payload", {}).get("slice_tbps"),
        "baseline_latency_ms": base,
        "detour_latency_ms": route_ms,
        "latency_delta_ms": round(route_ms - base, 4) if route_ms is not None and base else None,
        "ceiling_ms": (detour or {}).get("constraints", {}).get("max_latency_ceiling_ms"),
        "jitter_budget_ms": min((j["max_jitter_ms"] for j in blast.get("affected_jobs", [])), default=None),
        "advisories": [],
        "graph_engine_ms": round(sum(x["result"].get("engine_ms", 0.0) for x in steps), 4),
        "graph_wall_ms": round(sum(x["result"].get("wall_ms", 0.0) for x in steps), 4),
        "agent_wall_ms": round((time.perf_counter() - started) * 1000, 3),
        "steps": steps,
    }
    await emit("agent.complete", result)
    return result
