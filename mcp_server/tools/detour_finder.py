"""Tool 2: compute_optimal_optical_detour - trench-isolated, capacity- and latency-bounded routing.

How Relate answers it
---------------------
The search is app.core.paths.latency_search: rounds of plain Cypher that relax the spans leaving a
frontier, inside a transaction that is rolled back, so its working state never reaches the store.

The constraints are part of the search, not a filter on its output. A span in the excluded trench
(the Shared Risk Link Group the cut cable shares), a span without the required headroom, and every
span already severed (retyped to :SEVERED_SPAN, so the :OPTICAL_SPAN pattern no longer matches it)
are never relaxed. Whatever the search returns is therefore clean by construction, and the best
route is provably the lowest-latency one that satisfies every constraint.

Fallback candidates come from the same search with one more cable of the winning route banned at a
time: the operator sees what is left if the detour itself fails next.
"""

from __future__ import annotations

from typing import Any

from app.core.config import get_settings
from app.core.database import engine
from app.core.paths import latency_search, search_trace

EXCLUDED = """
OPTIONAL MATCH ()-[x:OPTICAL_SPAN {srlg_id: $excluded_srlg}]->()
WITH count(x) AS srlg
OPTIONAL MATCH ()-[c:OPTICAL_SPAN]->() WHERE c.available_capacity_tbps < $required_tbps
RETURN srlg, count(c) AS capacity
"""


def _candidate(res: dict[str, Any], excluded_srlg_id: str, required_tbps: float, ceiling: float) -> dict[str, Any]:
    hops = res["hops"]
    return {
        "hop_sequence": res["hop_sequence"],
        "cables_used": res["cables_used"],
        "total_latency_ms": res["total_latency_ms"],
        "within_ceiling": res["path_found"] and res["total_latency_ms"] <= ceiling,
        # Defensive re-check of what the search guaranteed, from the returned spans themselves.
        "srlg_isolation_verified": res["path_found"] and all(h["srlg_id"] != excluded_srlg_id for h in hops),
        "capacity_verified": res["path_found"] and all(h["available_capacity_tbps"] >= required_tbps for h in hops),
        "hops": hops,
    }


def compute_optimal_optical_detour(
    src_station_code: str,
    dst_station_code: str,
    required_bandwidth_tbps: float,
    max_latency_ceiling_ms: float,
    excluded_srlg_id: str,
    candidate_paths: int | None = None,
) -> dict[str, Any]:
    k = candidate_paths or get_settings().candidate_paths
    constraints = {
        "src_station_code": src_station_code,
        "dst_station_code": dst_station_code,
        "required_bandwidth_tbps": required_bandwidth_tbps,
        "max_latency_ceiling_ms": max_latency_ceiling_ms,
        "excluded_srlg_id": excluded_srlg_id,
    }

    def work(s) -> tuple[dict, list[dict], dict, list[dict]]:
        excluded = s.run(EXCLUDED, {"excluded_srlg": excluded_srlg_id, "required_tbps": required_bandwidth_tbps})
        args = dict(excluded_srlg=excluded_srlg_id, required_tbps=required_bandwidth_tbps,
                    ceiling_ms=max_latency_ceiling_ms)
        best = latency_search(s, src_station_code, dst_station_code, **args,
                              label=f"detour {src_station_code} -> {dst_station_code} avoiding {excluded_srlg_id}")
        traces = [excluded.trace("excluded_spans"),
                  search_trace(best, "latency_search_best", {**constraints})]
        fallbacks: list[dict] = []
        for cable in best["cables_used"]:
            if len(fallbacks) >= k - 1:
                break
            alt = latency_search(s, src_station_code, dst_station_code, **args, banned_cables=[cable],
                                 label=f"fallback detour without {cable}")
            traces.append(search_trace(alt, f"latency_search_without_{cable}", {**constraints, "banned": cable}))
            if alt["path_found"]:
                alt["if_failed"] = cable
                fallbacks.append(alt)
        if not best["path_found"]:
            # Nothing fits the budget: find the best route without the ceiling, so the operator sees
            # by how much the network misses it (the trench and headroom rules still hold).
            over = latency_search(s, src_station_code, dst_station_code, excluded_srlg=excluded_srlg_id,
                                  required_tbps=required_bandwidth_tbps,
                                  label="best route ignoring the latency ceiling (diagnosis)")
            traces.append(search_trace(over, "latency_search_without_ceiling", {**constraints, "ceiling": None}))
            if over["path_found"]:
                over["over_ceiling"] = True
                fallbacks.append(over)
        return best, fallbacks, excluded.rows[0], traces

    best, fallbacks, excluded, traces = engine().exclusive(work)

    candidates = [_candidate(best, excluded_srlg_id, required_bandwidth_tbps, max_latency_ceiling_ms)] if best["path_found"] else []
    seen = {tuple(best["hop_sequence"])}
    for alt in sorted(fallbacks, key=lambda a: a["total_latency_ms"]):
        if tuple(alt["hop_sequence"]) in seen:
            continue
        seen.add(tuple(alt["hop_sequence"]))
        extra = {"if_failed": alt["if_failed"]} if "if_failed" in alt else {"over_ceiling_by_ms": round(
            alt["total_latency_ms"] - max_latency_ceiling_ms, 4)}
        candidates.append({**_candidate(alt, excluded_srlg_id, required_bandwidth_tbps, max_latency_ceiling_ms), **extra})

    why = None
    if not best["path_found"]:
        why = (f"best route {candidates[0]['total_latency_ms']} ms exceeds the {max_latency_ceiling_ms} ms ceiling"
               if candidates else "no route avoids the excluded trench with the required headroom")
    valid = [c for c in candidates if c["within_ceiling"] and c["srlg_isolation_verified"] and c["capacity_verified"]]
    chosen = valid[0] if valid else None
    engine_ms = round(sum(t["engine_ms"] for t in traces), 4)
    wall_ms = round(sum(t["wall_ms"] for t in traces), 4)
    return {
        "path_found": chosen is not None,
        "hop_sequence": chosen["hop_sequence"] if chosen else [],
        "cables_used": chosen["cables_used"] if chosen else [],
        "total_latency_ms": chosen["total_latency_ms"] if chosen else None,
        "hops": chosen["hops"] if chosen else [],
        "candidates": candidates,
        "reason": why,
        "constraints": constraints,
        "masked_spans": {"srlg": excluded["srlg"], "capacity": excluded["capacity"]},
        "search_rounds": best["rounds"],
        "method": "Cypher relaxation rounds in a rolled-back Relate transaction; constraints applied during the search",
        "pathfinding_engine_ms": best["engine_ms"],
        "pathfinding_wall_ms": best["wall_ms"],
        "cypher_trace": traces,
        "engine_ms": engine_ms,
        "wall_ms": wall_ms,
    }
