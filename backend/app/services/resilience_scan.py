"""Planet-wide N-1 resilience scan: every subsea cable on Earth, cut one at a time, inside Relate.

How Relate is used
------------------
* Store clones     A Relate store is a directory. The live store is checkpointed and copied into
                   WORKERS sandbox stores, each opened by its own engine thread. Relate releases the
                   GIL while a statement runs, so the sandboxes really do work in parallel, and the
                   live store is never touched.
* What-if rollback Each cut runs inside a transaction: the cable's spans are deleted, the damage is
                   measured, and the transaction is rolled back. The sandbox is pristine again for the
                   next cable without a single restore statement.
* GQL reachability `ANY SHORTEST` from each landing station of the cut cable back to the network's
                   core tells which stations were stranded; only those are expanded into islands.
* Latency search   The Ashburn -> Dublin route is re-measured only when the cut cable was on it
                   (deleting spans can never shorten a path, so every other cut leaves it unchanged).
* Cypher traversal CableSystem <- LogicalTunnel <- NCCL_Ring <- TrainingJob prices the GPU impact.
* Capacity         The North America <-> Europe cut capacity: the headroom of every subsea span that
                   lands on both continents, summed per cable in one aggregation.
* Write-back       Risk properties on every :CableSystem and a (:ResilienceScan)-[:RANKED]->(:CableSystem)
                   subgraph, committed to the live store in one transaction, so the scan is queryable.
"""

from __future__ import annotations

import math
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from app.core.config import get_settings
from app.core.database import Engine, engine, run
from app.core.paths import STRANDED, latency_search, reachable_from
from app.core.telemetry import telemetry

WORKERS = 4
SRC, DST = "IAD", "DUB"
CORE = "IAD"

CUT = """
MATCH ()-[r:OPTICAL_SPAN {cable_id: $cable}]->()
DELETE r
RETURN count(r) AS spans
"""
ENDPOINTS = """
MATCH (a:LandingStation)-[r:OPTICAL_SPAN]->()
WHERE r.cable_id <> 'backhaul'
RETURN r.cable_id AS cable, collect(DISTINCT a.code) AS codes
"""
GPU_IMPACT = """
MATCH (cs:CableSystem {id: $cable})<-[:CARRIED_BY]-(t:LogicalTunnel)<-[:USES_TUNNEL]-(:NCCL_Ring)<-[:COORDINATES]-(j:TrainingJob)
WITH collect(DISTINCT t.traffic_class) AS classes,
     collect(DISTINCT CASE WHEN t.traffic_class = 'GRADIENT_SYNC' THEN j END) AS frozen
RETURN classes, reduce(g = 0, j IN frozen | g + j.gpu_count) AS gpus,
       any(c IN classes WHERE c = 'GRADIENT_SYNC') AS stalls
"""
NORTH_AMERICA = ["United States", "Canada"]
EUROPE = ["United Kingdom", "Ireland", "France", "Spain", "Portugal", "Norway", "Denmark", "Netherlands",
          "Belgium", "Germany", "Iceland", "Sweden", "Finland", "Italy"]
# Headroom that crosses between the continents, per cable: each span counted once, from its North
# American end. Cutting a cable removes exactly its share.
TRANSATLANTIC = """
MATCH (a:LandingStation)-[r:OPTICAL_SPAN]->(b:LandingStation)
WHERE r.medium = 'SUBSEA' AND a.country_name IN $na AND b.country_name IN $eu
RETURN r.cable_id AS cable, sum(r.available_capacity_tbps) AS tbps
"""
WRITE_BACK = """
UNWIND $rows AS r
MATCH (c:CableSystem {id: r.id})
SET c.scan_risk = r.risk, c.scan_rank = r.rank, c.scan_isolated_stations = r.isolated,
    c.scan_isolated_countries = r.countries, c.scan_gpus_at_risk = r.gpus,
    c.scan_latency_delta_ms = r.latency_delta, c.scan_capacity_loss_tbps = r.capacity_loss
RETURN count(c) AS n
"""
CLEAR_SCAN = "MATCH (old:ResilienceScan) DETACH DELETE old"
WRITE_SCAN = """
CREATE (s:ResilienceScan {id: $id, finished_at: $finished_at, duration_ms: $duration_ms, scenarios: $scenarios,
                          workers: $workers, graph_engine_ms: $engine_ms, baseline_capacity_tbps: $base_cap,
                          baseline_latency_ms: $base_lat})
WITH s
UNWIND $top AS t
MATCH (c:CableSystem {id: t.id})
CREATE (s)-[:RANKED {rank: t.rank, risk: t.risk}]->(c)
RETURN count(*) AS ranked
"""


class ScanBusy(RuntimeError):
    pass


_lock = threading.Lock()


def _risk(isolated: int, countries: int, gpus: int, latency_delta: float | None, unreachable: bool,
          capacity_loss_tbps: float) -> float:
    """Explainable score: stranded stations and countries, GPUs at risk, gateway latency, lost capacity."""
    score = min(isolated, 60) * 1.0 + countries * 8.0 + (gpus / 65_536) * 60.0
    score += 40.0 if unreachable else max(0.0, latency_delta or 0.0) * 3.0
    score += max(0.0, capacity_loss_tbps) / 4.0
    return round(score, 2)


def _scenario(eng: Engine, cable: dict, ctx: dict[str, Any]) -> dict[str, Any]:
    """Cut one cable in a sandbox, measure, roll back."""
    def what_if(s) -> dict[str, Any]:
        t0 = time.perf_counter()
        engine_ms = s.run(CUT, {"cable": cable["id"]}, track=False).engine_ms
        codes = ctx["endpoints"].get(cable["id"], [])
        island: set[str] = set()
        if codes:
            st = s.run(STRANDED, {"codes": codes, "core": CORE}, track=False)
            engine_ms += st.engine_ms
            for code in st.rows[0]["stranded"] if st.rows else []:
                if ctx["id_of"].get(code) not in island:
                    island |= reachable_from(s, code)
        gp = s.run(GPU_IMPACT, {"cable": cable["id"]}, track=False)
        engine_ms += gp.engine_ms
        latency = ctx["base_latency"]
        if cable["id"] in ctx["base_route_cables"]:
            res = latency_search(s, SRC, DST)
            engine_ms += res["engine_ms"]
            latency = res["total_latency_ms"]
        return {"island": island, "impact": gp.rows[0] if gp.rows else None, "latency": latency,
                "engine_ms": engine_ms, "wall_ms": (time.perf_counter() - t0) * 1000}

    out = eng.transaction(what_if, commit=False)
    newly = sorted(out["island"] - ctx["outside"])
    countries = sorted({ctx["country_of"].get(i, "") for i in newly} - {""})
    unreachable = out["latency"] is None
    delta = None if unreachable else round(out["latency"] - ctx["base_latency"], 4)
    impact = out["impact"] or {"gpus": 0, "classes": [], "stalls": False}
    capacity_loss = round(ctx["capacity"].get(cable["id"], 0.0), 2)
    telemetry.record(f"what-if: cut {cable['id']}, measure, ROLLBACK", out["engine_ms"], len(newly), kind="whatif")
    return {
        "id": cable["id"],
        "name": cable["name"],
        "isolated": len(newly),
        "isolated_ids": newly,
        "countries": countries,
        "gpus": int(impact["gpus"] or 0),
        "classes": impact["classes"] or [],
        "stalls": bool(impact["stalls"]),
        "latency_delta": delta,
        "unreachable": unreachable,
        "capacity_loss": capacity_loss,
        "engine_ms": round(out["engine_ms"], 3),
        "risk": _risk(len(newly), len(countries), int(impact["gpus"] or 0), delta, unreachable, capacity_loss),
    }


def _card(r: dict[str, Any]) -> dict[str, Any]:
    return {k: r[k] for k in ("id", "name", "rank", "risk", "isolated", "countries", "gpus", "stalls",
                              "latency_delta", "unreachable", "capacity_loss", "classes")}


def _context() -> dict[str, Any]:
    """Everything the scenarios share, read once from the live store."""
    live = engine()
    cables = run("MATCH (c:CableSystem) RETURN c.id AS id, c.name AS name ORDER BY c.id", track=False).rows
    stations = run("MATCH (s:LandingStation) RETURN s.id AS id, s.code AS code, s.country_name AS c",
                   track=False).rows
    endpoints = {r["cable"]: r["codes"] for r in run(ENDPOINTS, track=False).rows}
    capacity = {r["cable"]: r["tbps"] for r in run(TRANSATLANTIC, {"na": NORTH_AMERICA, "eu": EUROPE},
                                                   track=False).rows}

    def baseline(s) -> tuple[set[str], dict[str, Any]]:
        core = reachable_from(s, CORE)
        return core, latency_search(s, SRC, DST)

    core, route = live.transaction(baseline, commit=False)
    return {
        "cables": cables,
        "country_of": {r["id"]: r["c"] for r in stations},
        "id_of": {r["code"]: r["id"] for r in stations},
        "outside": {r["id"] for r in stations} - core,
        "endpoints": endpoints,
        "capacity": capacity,
        "base_capacity": sum(capacity.values()),
        "base_latency": route["total_latency_ms"],
        "base_route_cables": set(route["cables_used"]),
    }


def run_scan(progress: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
    if not _lock.acquire(blocking=False):
        raise ScanBusy("a scan is already running")
    scratch = get_settings().scratch_path
    sandboxes: list[Engine] = []
    started = time.perf_counter()
    try:
        ctx = _context()

        # 1. Sandboxes: copies of the live store's directory, each with its own engine thread.
        t0 = time.perf_counter()
        for i in range(WORKERS):
            tc = time.perf_counter()
            path = engine().clone_to(scratch / f"scan-{i}")
            sandboxes.append(Engine(path, name=f"scan-{i}"))
            telemetry.record(f"clone live store -> sandbox scan-{i}", (time.perf_counter() - tc) * 1000, 0,
                             kind="clone")
        copy_ms = (time.perf_counter() - t0) * 1000
        cables = ctx["cables"]
        if progress:
            progress({"phase": "started", "total": len(cables), "workers": WORKERS, "copy_ms": round(copy_ms, 1)})

        # 2. Every cable cut, WORKERS sandboxes in parallel.
        results: list[dict[str, Any]] = []
        done_lock = threading.Lock()
        buckets = [cables[i::WORKERS] for i in range(WORKERS)]

        def worker(i: int) -> None:
            for cable in buckets[i]:
                res = _scenario(sandboxes[i], cable, ctx)
                with done_lock:
                    results.append(res)
                    n = len(results)
                    batch = [{"id": r["id"], "risk": r["risk"]} for r in results[-12:]] if n % 12 == 0 else None
                if progress and (batch is not None or n == len(cables)):
                    progress({"phase": "progress", "done": n, "total": len(cables), "batch": batch or [],
                              "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)})

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            list(pool.map(worker, range(WORKERS)))
        scan_ms = (time.perf_counter() - started) * 1000

        results.sort(key=lambda r: r["risk"], reverse=True)
        for rank, r in enumerate(results, 1):
            r["rank"] = rank
        engine_total = round(sum(r["engine_ms"] for r in results), 1)
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        scan_id = f"scan-{uuid.uuid4().hex[:8]}"

        # 3. Write the scan back into the live store, all in one transaction.
        def write(s) -> None:
            s.run(WRITE_BACK, {"rows": [{k: r[k] for k in ("id", "risk", "rank", "isolated", "countries", "gpus",
                                                             "latency_delta", "capacity_loss")} for r in results]})
            s.run(CLEAR_SCAN)
            s.run(WRITE_SCAN, {
                "id": scan_id, "finished_at": time.time(), "duration_ms": duration_ms, "scenarios": len(results),
                "workers": WORKERS, "engine_ms": engine_total, "base_cap": ctx["base_capacity"],
                "base_lat": ctx["base_latency"],
                "top": [{"id": r["id"], "rank": r["rank"], "risk": r["risk"]} for r in results[:20]],
            })

        engine().transaction(write)

        max_risk = max((r["risk"] for r in results), default=1.0) or 1.0
        summary = {
            "id": scan_id,
            "scenarios": len(results),
            "workers": WORKERS,
            "copy_ms": round(copy_ms, 1),
            "scan_ms": round(scan_ms, 1),
            "duration_ms": duration_ms,
            "graph_engine_ms": engine_total,
            "baseline_transatlantic_tbps": round(ctx["base_capacity"], 1),
            "baseline_latency_ms": round(ctx["base_latency"], 4),
            "cables_that_island_stations": sum(1 for r in results if r["isolated"]),
            "cables_that_stall_training": sum(1 for r in results if r["stalls"]),
            "top": [_card(r) for r in results[:12]],
            "top_cluster": [_card(r) for r in sorted(results, key=lambda r: (r["gpus"], r["capacity_loss"]),
                                                    reverse=True)[:5] if r["gpus"]],
            "top_planet": [_card(r) for r in sorted(results, key=lambda r: (r["isolated"], len(r["countries"])),
                                                   reverse=True)[:5] if r["isolated"]],
            "top_capacity": [_card(r) for r in sorted(results, key=lambda r: r["capacity_loss"],
                                                     reverse=True)[:5] if r["capacity_loss"] > 0],
            "heat": {r["id"]: round(math.sqrt(r["risk"] / max_risk), 3) for r in results},
        }
        if progress:
            progress({"phase": "complete", "summary": summary})
        return summary
    finally:
        for sb in sandboxes:
            sb.close()
        shutil.rmtree(scratch, ignore_errors=True)
        _lock.release()


def summary_from_graph() -> dict[str, Any] | None:
    """Rebuild the scan summary purely from what the scan wrote into the store."""
    scan = run("MATCH (s:ResilienceScan) RETURN s {.*} AS s", track=False).rows
    if not scan:
        return None
    s = scan[0]["s"]
    rows = run("""
        MATCH (c:CableSystem) WHERE c.scan_risk IS NOT NULL
        RETURN c.id AS id, c.name AS name, c.scan_rank AS rank, c.scan_risk AS risk,
               c.scan_isolated_stations AS isolated, c.scan_isolated_countries AS countries,
               c.scan_gpus_at_risk AS gpus, c.scan_latency_delta_ms AS latency_delta,
               c.scan_capacity_loss_tbps AS capacity_loss
        ORDER BY rank
    """, track=False).rows
    for r in rows:
        r.update(stalls=(r["gpus"] or 0) > 0, unreachable=r["latency_delta"] is None, classes=[])
    max_risk = max((r["risk"] for r in rows), default=1.0) or 1.0
    return {
        "id": s["id"],
        "scenarios": s["scenarios"],
        "workers": s["workers"],
        "duration_ms": s["duration_ms"],
        "scan_ms": s["duration_ms"],
        "graph_engine_ms": s["graph_engine_ms"],
        "baseline_transatlantic_tbps": round(s.get("baseline_capacity_tbps") or 0.0, 1),
        "baseline_latency_ms": s.get("baseline_latency_ms"),
        "cables_that_island_stations": sum(1 for r in rows if r["isolated"]),
        "cables_that_stall_training": sum(1 for r in rows if r["stalls"]),
        "top": [_card(r) for r in rows[:12]],
        "top_cluster": [_card(r) for r in sorted(rows, key=lambda r: (r["gpus"], r["capacity_loss"]),
                                                reverse=True)[:5] if r["gpus"]],
        "top_planet": [_card(r) for r in sorted(rows, key=lambda r: (r["isolated"], len(r["countries"])),
                                               reverse=True)[:5] if r["isolated"]],
        "top_capacity": [_card(r) for r in sorted(rows, key=lambda r: r["capacity_loss"],
                                                 reverse=True)[:5] if r["capacity_loss"] > 0],
        "heat": {r["id"]: round(math.sqrt(r["risk"] / max_risk), 3) for r in rows},
    }


def latest_scan() -> dict[str, Any] | None:
    rows = run("""
        MATCH (s:ResilienceScan)
        OPTIONAL MATCH (s)-[k:RANKED]->(c:CableSystem)
        WITH s, k, c ORDER BY k.rank
        RETURN s {.*} AS scan, collect(c {.id, .name, .scan_risk, .scan_isolated_stations, .scan_isolated_countries,
                                          .scan_gpus_at_risk, .scan_latency_delta_ms, .scan_capacity_loss_tbps,
                                          rank: k.rank}) AS top
    """, track=False).rows
    return rows[0] if rows else None
