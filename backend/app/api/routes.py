"""REST endpoints for simulation, agent control, telemetry, the planet scan, the proof and the store."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel

from app.api.ws import bus
from app.core.config import get_settings
from app.core.database import ping, run
from app.core.limits import HourlyCap, visitor_of
from app.services.chaos_engine import chaos

router = APIRouter(prefix="/api")


class AnchorDragRequest(BaseModel):
    cable_id: str = "dunant"


class AgentRunRequest(BaseModel):
    mode: Literal["playbook", "llm"] = "llm"


class AskRequest(BaseModel):
    question: str


log = logging.getLogger("fabric7")
_agent_lock = asyncio.Lock()
_tasks: set[asyncio.Task] = set()


def _root_cause(exc: BaseException) -> str:
    """The MCP client wraps failures in task groups; show the operator the error underneath."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    text = str(exc)
    if "NOT_FOUND" in text and "models/" in text:
        model = text.split("models/", 1)[1].split("`")[0].split("'")[0]
        return f"model '{model}' is not available with this key"
    if "RESOURCE_EXHAUSTED" in text or "rate_limit" in text.lower():
        return "the model's quota is used up for now; wait a minute, or pick Playbook"
    if "PERMISSION_DENIED" in text or "API_KEY_INVALID" in text or "authentication" in text.lower():
        return "the model rejected the API key; check GEMINI_API_KEY or ANTHROPIC_API_KEY in backend/.env"
    first = text.split("\n")[0]
    return (first if len(first) <= 200 else first[:200].rsplit(" ", 1)[0] + "...") or type(exc).__name__


def _background(coro) -> None:
    """Run a coroutine in the background. The loop only holds tasks weakly, so keep a reference until it ends."""
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


_agent_cap = HourlyCap(get_settings().agent_hourly_limit, get_settings().agent_visitor_hourly_limit)
_ask_cap = HourlyCap(get_settings().ask_hourly_limit, get_settings().ask_visitor_hourly_limit)


@router.get("/health")
def health() -> dict[str, Any]:
    ok = ping()
    counts: dict[str, Any] = {}
    if ok:
        # Separate counts: a combined MATCH chain returns no row at all while a reset re-seeds the jobs.
        for key, q in (("stations", "MATCH (n:LandingStation) RETURN count(n) AS n"),
                       ("active_spans", "MATCH ()-[r:OPTICAL_SPAN]->() RETURN count(r) AS n"),
                       ("jobs", "MATCH (j:TrainingJob) RETURN count(j) AS n")):
            try:
                counts[key] = run(q, read_only=True, track=False).rows[0]["n"]
            except Exception:
                counts[key] = None
        try:  # the most critical job, for the start screen's headline
            rows = run("""MATCH (j:TrainingJob) RETURN j.name AS name, j.gpu_count AS gpus,
                          j.sync_interval_ms AS sync_ms, j.max_jitter_ms AS jitter_ms ORDER BY j.priority LIMIT 1""",
                       read_only=True, track=False).rows
            counts["flagship"] = rows[0] if rows else None
        except Exception:
            counts["flagship"] = None
    s = get_settings()
    return {"store": "open" if ok else "unavailable", "engine": "relate", "llm_provider": s.provider,
            "llm_model": s.model_name, "llm_available": s.llm_available, **counts}


@router.get("/store")
def store() -> dict[str, Any]:
    """What the embedded Relate store holds: version, size on disk, counts, labels, types and indexes."""
    from pathlib import Path

    from app.core.database import engine as live

    path = Path(get_settings().store_path)
    size = sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else 0
    version = run("CALL dbms.components() YIELD name, versions RETURN name, versions", track=False).rows
    labels = run("""
        MATCH (n) UNWIND labels(n) AS label
        RETURN label, count(*) AS n ORDER BY n DESC
    """, track=False).rows
    types = run("MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS n ORDER BY n DESC", track=False).rows
    indexes = run("SHOW INDEXES YIELD name, type, entityType, labelsOrTypes, properties "
                  "RETURN name, type, entityType, labelsOrTypes, properties ORDER BY name", track=False).rows
    return {
        "engine": "relate",
        "version": next((r["versions"][0] for r in version if r["name"] == "Relate"), None),
        "path": str(path.relative_to(get_settings().data_dir.parent)) if path.is_relative_to(get_settings().data_dir.parent) else str(path),
        "layout": "directory store",
        "bytes_on_disk": size,
        **live().counts(),
        "labels": labels,
        "relationship_types": types,
        "indexes": indexes,
    }


@router.get("/memory")
def memory(q: str = "") -> dict[str, Any]:
    """Incident memory: full-text recall over every outage the agent resolved, with time-to-restore statistics
    (Relate DURATIONs aggregated with percentileCont)."""
    from mcp_server.tools import recall_incident_memory
    from mcp_server.tools.memory import restore_stats

    if not q.strip():
        rows = run("""
            MATCH (i:Incident)-[:SEVERED]->(c:CableSystem)
            OPTIONAL MATCH (i)-[:REROUTED_VIA]->(v:CableSystem)
            WITH i, c, collect(v.name) AS via ORDER BY i.resolved_at DESC
            RETURN i.id AS incident, i.summary AS summary, c.name AS cable, via AS rerouted_via,
                   i.agent_mode AS agent, i.gpus_restored AS gpus_restored, i.resolved_at AS resolved_at,
                   toString(i.fixed_at) AS fixed_at, i.time_to_restore.milliseconds AS restore_ms
            LIMIT 20
        """, track=False).rows
        return {"query": "", "incidents": rows, "stats": restore_stats()}
    return {**recall_incident_memory(q.strip()[:200], 10), "stats": restore_stats()}


@router.get("/engine")
def engine() -> dict[str, Any]:
    from app.core.telemetry import telemetry

    return telemetry.snapshot()


@router.get("/state")
def state() -> dict[str, Any]:
    return chaos.snapshot()


@router.get("/tunnels")
def tunnels() -> list[dict[str, Any]]:
    return run("""
        MATCH (t:LogicalTunnel)
        OPTIONAL MATCH (t)-[:CARRIED_BY]->(cs:CableSystem)
        RETURN t.id AS id, t.traffic_class AS traffic_class, t.state AS state,
               t.required_bandwidth_gbps AS required_bandwidth_gbps,
               t.baseline_latency_ms AS baseline_latency_ms, t.current_latency_ms AS current_latency_ms,
               t.route_codes AS route_codes, t.route_span_ids AS route_span_ids, collect(cs.id) AS carried_by
        ORDER BY id
    """, read_only=True, track=False).rows


@router.get("/cables")
def cables() -> list[dict[str, Any]]:
    """Subsea cables that carry at least one logical tunnel - the meaningful fault-injection targets."""
    return run("""
        MATCH (cs:CableSystem)<-[:CARRIED_BY]-(t:LogicalTunnel)
        RETURN cs.id AS id, cs.name AS name, collect(t.id) AS tunnels,
               collect(DISTINCT t.traffic_class) AS traffic_classes
        ORDER BY size(tunnels) DESC, name
    """, read_only=True, track=False).rows


@router.get("/cables/catalog")
def cable_catalog() -> list[dict[str, Any]]:
    """Every subsea cable in the graph with its metadata, landing stations, traffic and scan findings."""
    props = run("""
        MATCH (c:CableSystem)
        RETURN c.id AS id, c.name AS name, c.length_km AS length_km, c.design_capacity_tbps AS capacity_tbps,
               c.capacity_model AS capacity_model, c.ready_for_service AS rfs, c.owners AS owners,
               c.scan_risk AS risk, c.scan_rank AS risk_rank, c.scan_isolated_countries AS isolates,
               c.scan_capacity_loss_tbps AS atlantic_loss_tbps, c.scan_gpus_at_risk AS gpus_at_risk
    """, read_only=True, track=False).rows
    landings = {r["cid"]: r for r in run("""
        MATCH (a:LandingStation)-[r:OPTICAL_SPAN|SEVERED_SPAN]->()
        WHERE r.medium = 'SUBSEA'
        WITH r.cable_id AS cid, collect(DISTINCT a.name) AS stations, collect(DISTINCT a.country_name) AS countries
        RETURN cid, stations, countries
    """, read_only=True, track=False).rows}
    traffic = {r["cid"]: r["classes"] for r in run("""
        MATCH (t:LogicalTunnel)-[:CARRIED_BY]->(c:CableSystem)
        RETURN c.id AS cid, collect(DISTINCT t.traffic_class) AS classes
    """, read_only=True, track=False).rows}
    out = []
    for p in props:
        land = landings.get(p["id"], {})
        out.append({
            **p,
            "length_km": p["length_km"] if (p["length_km"] or -1) > 0 else None,
            "rfs": p["rfs"] if (p["rfs"] or -1) > 0 else None,
            "stations": sorted(land.get("stations", [])),
            "countries": sorted(c for c in land.get("countries", []) if c),
            "traffic": traffic.get(p["id"], []),
            "isolates": p["isolates"] or [],
        })
    # Cables our workloads depend on first, then the most dangerous by scan risk, then by name.
    out.sort(key=lambda c: (not c["traffic"], -(c["risk"] or 0), c["name"]))
    return out


@router.post("/chaos/anchor-drag")
async def anchor_drag(req: AnchorDragRequest) -> dict[str, Any]:
    try:
        snap = await asyncio.to_thread(chaos.anchor_drag, req.cable_id)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await bus.publish("chaos.severed", snap)
    return snap


@router.post("/agent/run")
async def agent_run(req: AgentRunRequest, request: Request, background: BackgroundTasks) -> dict[str, Any]:
    from mcp_server.agent_runner import run_llm, run_playbook

    snap = chaos.snapshot()
    if not snap["incident"]:
        raise HTTPException(status_code=409, detail="no active incident; simulate a fault first")
    if snap["incident"]["resolved_at"]:
        raise HTTPException(status_code=409, detail="incident already resolved; reset to run again")
    if _agent_lock.locked():
        raise HTTPException(status_code=409, detail="agent already running")
    if req.mode == "llm" and not get_settings().llm_available:
        raise HTTPException(status_code=503, detail="no model key is set on this server; choose Playbook under Agent")
    mode, notice = req.mode, None
    if mode == "llm" and (hit := _agent_cap.take(visitor_of(request))):
        # Over the demo's model budget: run the same tools with the Playbook instead of failing.
        mode = "playbook"
        notice = ("The model has reached this demo's hourly limit, so the Playbook ran the same tools."
                  if hit == "site" else
                  "You have used this demo's model runs for the hour, so the Playbook ran the same tools.")
    cable_id = snap["incident"]["cable_id"]

    async def execute() -> dict[str, Any]:
        async with _agent_lock:
            await bus.publish("state", chaos.mark_agent_started())
            held: list[dict[str, Any]] = []

            async def emit(kind: str, payload: dict[str, Any]) -> None:
                # Hold back the model's "not restored" ending while the Playbook may still finish the fix, so the
                # screen does not flash a failure first.
                if (kind == "agent.complete" and mode == "llm" and not payload.get("restored")
                        and get_settings().llm_fail_fast):
                    held.append(payload)
                    return
                await bus.publish(kind, payload)

            try:
                try:
                    result = await (run_llm if mode == "llm" else run_playbook)(cable_id, emit)
                except Exception as exc:
                    if not _playbook_can_finish(mode, cable_id):
                        raise
                    log.warning("the model failed for %s (%s); the Playbook finishes the fix", cable_id, _root_cause(exc))
                    result = await _finish_with_playbook(cable_id, f"The model was unavailable ({_root_cause(exc)})")
                else:
                    if not result.get("restored") and _playbook_can_finish(mode, cable_id):
                        result = await _finish_with_playbook(cable_id, "The model stopped before moving the traffic")
                    elif held:
                        await bus.publish("agent.complete", held[-1])
            except Exception as exc:  # surface the failure to the UI instead of hanging it
                log.exception("agent run failed for %s", cable_id)
                await bus.publish("state", chaos.mark_agent_failed())
                await bus.publish("agent.error", {"error": _root_cause(exc)})
                raise
            final = chaos.resolve(result)
            await bus.publish("state", final)
            if get_settings().auto_proof:
                _launch_proof(cable_id)  # check this very cut against the reference engines, in the background
            return final

    if mode == "llm":
        background.add_task(execute)
        return {"accepted": True, "mode": "llm"}
    final = await execute()
    return {**final, "notice": notice} if notice else final


def _playbook_can_finish(mode: str, cable_id: str) -> bool:
    """On a public demo, a model run that failed or stopped early is finished by the Playbook, but only while
    traffic is still on the cut cable, so a reroute the model already applied is never applied twice."""
    if mode != "llm" or not get_settings().llm_fail_fast:
        return False
    left = run("MATCH (t:LogicalTunnel)-[:CARRIED_BY]->(:CableSystem {id: $c}) RETURN count(t) AS n",
               {"c": cable_id}, read_only=True, track=False).rows[0]["n"]
    return left > 0


async def _finish_with_playbook(cable_id: str, why: str) -> dict[str, Any]:
    from mcp_server.agent_runner import run_playbook

    await bus.publish("agent.notice", {"text": f"{why}, so the Playbook finished the fix with the same tools."})
    return await run_playbook(cable_id, bus.publish)


class ProofRequest(BaseModel):
    cable_id: str | None = None


_proof_stage: dict[str, Any] = {"stage": None}


def _launch_proof(cable_id: str) -> bool:
    from app.services import live_proof

    if live_proof.state()["running"]:
        return False
    loop = asyncio.get_running_loop()

    def progress(stage: str) -> None:
        _proof_stage["stage"] = stage
        asyncio.run_coroutine_threadsafe(bus.publish("proof.progress", {"cable_id": cable_id, "stage": stage}), loop)

    async def execute() -> None:
        await bus.publish("proof.started", {"cable_id": cable_id})
        try:
            report = await asyncio.to_thread(live_proof.start, cable_id, progress)
            await bus.publish("proof.complete", {"report": report})
        except Exception as exc:
            log.exception("live proof failed for %s", cable_id)
            await bus.publish("proof.error", {"cable_id": cable_id, "error": str(exc)})
        finally:
            _proof_stage["stage"] = None

    _background(execute())
    return True


@router.get("/proof/live")
def proof_live() -> dict[str, Any]:
    from app.services import live_proof

    st = live_proof.state()
    return {"running": st["running"], "cable_id": st["cable_id"], "stage": _proof_stage["stage"],
            "error": st["error"], "report": live_proof.latest()}


@router.post("/proof/live")
async def proof_live_run(req: ProofRequest) -> dict[str, Any]:
    """Cut any cable in a cloned Relate store, answer the agent's questions, and check them in SQLite."""
    snap = chaos.snapshot()
    cable_id = req.cable_id or (snap["incident"] or {}).get("cable_id")
    if not cable_id:
        raise HTTPException(status_code=400, detail="pick a cable")
    if not run("MATCH (c:CableSystem {id: $id}) RETURN count(c) AS n", {"id": cable_id}, read_only=True, track=False).rows[0]["n"]:
        raise HTTPException(status_code=404, detail=f"no cable with id '{cable_id}'")
    if not _launch_proof(cable_id):
        raise HTTPException(status_code=409, detail="a proof is already running")
    return {"accepted": True, "cable_id": cable_id}


_stress_stage: dict[str, Any] = {"stage": None}


@router.get("/stress")
def stress_latest() -> dict[str, Any]:
    from app.services import stress_test

    st = stress_test.state()
    return {"running": st["running"], "stage": _stress_stage["stage"], "error": st["error"],
            "report": stress_test.latest()}


@router.post("/stress")
async def stress_run() -> dict[str, Any]:
    """Concurrent cuts, stale plans, a crash mid-change and a cascade, on a cloned store; then check the books."""
    from app.services import stress_test

    if stress_test.state()["running"]:
        raise HTTPException(status_code=409, detail="a stress test is already running")
    loop = asyncio.get_running_loop()

    def progress(stage: str) -> None:
        _stress_stage["stage"] = stage
        asyncio.run_coroutine_threadsafe(bus.publish("stress.progress", {"stage": stage}), loop)

    async def execute() -> None:
        await bus.publish("stress.started", {})
        try:
            report = await asyncio.to_thread(stress_test.start, progress)
            await bus.publish("stress.complete", {"report": report})
        except Exception as exc:
            log.exception("stress test failed")
            await bus.publish("stress.error", {"error": str(exc)})
        finally:
            _stress_stage["stage"] = None

    _background(execute())
    return {"accepted": True}


@router.post("/reset")
async def reset() -> dict[str, Any]:
    if _agent_lock.locked():
        # Resetting under a running agent lets it write its reroute into a graph that was just restored.
        raise HTTPException(status_code=409, detail="the agent is still working; reset when it finishes")
    snap = await asyncio.to_thread(chaos.reset)
    await bus.publish("reset", snap)
    return snap


@router.post("/scan/run")
async def scan_run() -> dict[str, Any]:
    """Cut every subsea cable on Earth, one at a time, in parallel Relate sandbox stores."""
    from app.services.resilience_scan import ScanBusy, run_scan

    loop = asyncio.get_running_loop()

    def progress(event: dict[str, Any]) -> None:
        asyncio.run_coroutine_threadsafe(bus.publish(f"scan.{event['phase']}", event), loop)

    async def execute() -> None:
        try:
            await asyncio.to_thread(run_scan, progress)
        except ScanBusy:
            pass
        except Exception as exc:
            log.exception("planet scan failed")
            await bus.publish("scan.error", {"error": str(exc)})

    _background(execute())
    return {"accepted": True}


@router.post("/ask")
async def ask_graph(req: AskRequest, request: Request) -> dict[str, Any]:
    """Plain-English question -> grounded Cypher (Gemini or Claude) -> EXPLAIN-checked read on Relate."""
    from app.services.ask_graph import ask

    if not req.question.strip():
        raise HTTPException(status_code=400, detail="empty question")
    if not get_settings().llm_available:
        from app.services.ask_graph import reference_cypher

        if ref := reference_cypher(req.question):  # no key: the examples run their hand-written Cypher
            return await asyncio.to_thread(ask, req.question.strip(), reference=ref)
        raise HTTPException(status_code=503, detail=(
            "Your own questions need a model key (GEMINI_API_KEY or ANTHROPIC_API_KEY in backend/.env); "
            "without one, pick an example"))
    if hit := _ask_cap.take(visitor_of(request)):
        raise HTTPException(status_code=429, detail=(
            "Ask the graph has reached this demo's hourly limit; try again later" if hit == "site" else
            "You have used this demo's questions for the hour; try again later"))
    try:
        return await asyncio.to_thread(ask, req.question.strip()[:400])
    except Exception as exc:
        if "RESOURCE_EXHAUSTED" in str(exc) or "429" in str(exc):
            raise HTTPException(status_code=503, detail="the model is busy right now; try again in a minute") from exc
        raise HTTPException(status_code=502, detail=f"model call failed: {exc}") from exc


@router.get("/queries/{tab}")
def tab_queries(tab: str) -> dict[str, Any]:
    """The exact queries behind the planet scan or the proof, read from the code that runs them."""
    import textwrap

    def q(name: str, does: str, text: str, language: str = "cypher") -> dict[str, str]:
        return {"name": name, "does": does, "language": language, "text": textwrap.dedent(text).strip()}

    if tab == "scan":
        from app.core import paths
        from app.services import resilience_scan as rs
        return {"tab": "scan", "queries": [
            q("Clone", "Checkpoint the live store and copy its directory into 4 sandbox stores, each on its own thread",
              "copy data/store/fabric7 -> data/store/scratch/scan-0 .. scan-3", "command"),
            q("Cut (rolled back)", "Fail one cable inside a transaction; ROLLBACK makes the sandbox pristine again",
              rs.CUT),
            q("Stranded stations", "GQL ANY SHORTEST from each landing of the cut cable back to the core", paths.STRANDED),
            q("Island", "Mark everything still reachable from a stranded station, round by round", paths.MARK_CORE),
            q("GPU impact", "Which training jobs ride this cable", rs.GPU_IMPACT),
            q("Latency search", "Re-measure Ashburn to Dublin when the cut cable was on the route", paths.RELAX),
            q("Transatlantic capacity", "Headroom crossing between the continents, per cable", rs.TRANSATLANTIC),
        ]}
    if tab == "proof":
        from app.core.paths import RELAX
        from app.services import live_proof as lp
        from mcp_server.tools.blast_radius import IMPACT, PATH
        return {"tab": "proof", "queries": [
            q("Clone", "Snapshot the live store so every engine answers the same cut",
              "copy data/store/fabric7 -> data/store/scratch/proof-<id>", "command"),
            q("Who is hurt: Relate", "The 11-hop path from the seabed to the training job", PATH),
            q("Who is hurt: Relate sweep", "Every GPU behind the cut, located to server, rack and hall", IMPACT),
            q("Safest detour: Relate", "One relaxation round of the latency search, run until nothing improves", RELAX),
            q("Who is hurt: SQL", "The same question as joins in SQLite", lp.SQL_IMPACT, "sql"),
            q("Safest detour: SQL", "A recursive CTE: it has to be told how deep to search", lp.SQL_DETOUR, "sql"),
        ]}
    if tab == "stress":
        from app.services import stress_test as stt
        from mcp_server.tools import spectrum_allocator as sa
        return {"tab": "stress", "queries": [
            q("Clone", "Copy the live store; scenarios run on the copy and reset it between them",
              "copy data/store/fabric7 -> data/store/scratch/stress-<id>", "command"),
            q("Stale-plan guard", "Inside the reallocation transaction: is each tunnel still on severed glass?",
              sa.STILL_BROKEN),
            q("Give back the old detour", "A tunnel moving again returns what it held, in the same transaction",
              sa.RELEASE_PREVIOUS),
            q("Reserve, all or nothing", "Matches only if every hop exists and has headroom", sa.RESERVE),
            q("Audit: oversubscription", "No span may go below zero headroom", stt.NEGATIVE),
            q("Audit: ledger, taken", "Capacity taken from each span", stt.TAKEN),
            q("Audit: ledger, owed", "Bandwidth of the tunnels routed over each span", stt.OWED),
            q("Audit: hidden outages", "Tunnels still crossing severed glass", stt.ON_DEAD_GLASS),
            q("Audit: latency budget", "Moved tunnels against baseline + strictest jitter", stt.LATENCY),
        ]}
    raise HTTPException(status_code=404, detail="queries are listed for 'scan', 'proof' and 'stress'")


@router.get("/scan/latest")
def scan_latest() -> dict[str, Any]:
    from app.services.resilience_scan import summary_from_graph

    return {"summary": summary_from_graph()}


@router.post("/replay/red-sea")
async def replay_red_sea() -> dict[str, Any]:
    """Replay the Red Sea cuts of 24 Feb 2024 on the real cable map, in a rolled-back transaction."""
    from app.services.replay import replay

    return await asyncio.to_thread(replay)


@router.get("/replay/red-sea")
def replay_red_sea_last() -> dict[str, Any]:
    from app.services.replay import last

    return {"replay": last()}
