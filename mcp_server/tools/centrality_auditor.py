"""Tool 3: audit_secondary_choke_points - can the detour survive losing one more station?

A detour that runs through a single station with no way around it has only moved the risk. For
every intermediate station on the chosen route, this tool asks Relate one question: if that station
also went dark, what is the best route left, under the same trench, headroom and latency rules?

Each answer is a latency search (app.core.paths) with the station banned, run inside a rolled-back
transaction on the live surviving graph, so cuts already made are respected. A station is graded

    CRITICAL  no route survives its loss within the latency ceiling (a single point of failure)
    ELEVATED  a route survives, with less than ELEVATED_MARGIN_MS of the jitter budget left
    NOMINAL   a route survives with room to spare

and the number of subsea cables landing at it (its LANDS relationships) is reported for context.
"""

from __future__ import annotations

from typing import Any

from app.core.database import engine
from app.core.paths import latency_search, search_trace

ELEVATED_MARGIN_MS = 2.0

LANDINGS = """
UNWIND $codes AS code
MATCH (s:LandingStation {code: code})
OPTIONAL MATCH (s)-[:LANDS]->(c:CableSystem)
RETURN s.code AS code, s.name AS name, count(c) AS cables_landing
"""


def audit_secondary_choke_points(
    station_codes: list[str],
    src_station_code: str = "IAD",
    dst_station_code: str = "DUB",
    max_latency_ceiling_ms: float = 1e9,
    excluded_srlg_id: str = "",
    required_bandwidth_tbps: float = 0.0,
) -> dict[str, Any]:
    codes = [c for c in dict.fromkeys(station_codes) if c not in (src_station_code, dst_station_code)]

    def work(s) -> tuple[list[dict], list[dict]]:
        info = s.run(LANDINGS, {"codes": codes})
        traces = [info.trace("cables_landing")]
        by_code = {r["code"]: r for r in info.rows}
        out = []
        for code in codes:
            res = latency_search(s, src_station_code, dst_station_code, excluded_srlg=excluded_srlg_id,
                                 required_tbps=required_bandwidth_tbps, ceiling_ms=max_latency_ceiling_ms,
                                 banned_stations=[code], label=f"choke-point audit: route without {code}")
            traces.append(search_trace(res, f"route_without_{code}", {"banned_station": code}))
            if not res["path_found"]:
                risk, margin = "CRITICAL", None
            else:
                margin = round(max_latency_ceiling_ms - res["total_latency_ms"], 4)
                risk = "ELEVATED" if margin < ELEVATED_MARGIN_MS else "NOMINAL"
            row = by_code.get(code, {})
            out.append({
                "station": code,
                "name": row.get("name"),
                "cables_landing": row.get("cables_landing", 0),
                "backup_found": res["path_found"],
                "backup_latency_ms": res["total_latency_ms"],
                "backup_route": res["hop_sequence"],
                "budget_left_ms": margin,
                "risk": risk,
            })
        return out, traces

    stations, traces = engine().exclusive(work)
    order = {"CRITICAL": 0, "ELEVATED": 1, "NOMINAL": 2}
    ranked = sorted(stations, key=lambda r: (order[r["risk"]], r["budget_left_ms"] if r["budget_left_ms"] is not None else -1))
    top = ranked[0] if ranked else None
    return {
        "choke_point_detected": bool(top and top["risk"] != "NOMINAL"),
        "highest_risk_station": top["station"] if top else None,
        "risk_assessment": top["risk"] if top else "NOMINAL",
        "stations": ranked,
        "method": (f"N-1 station audit: one Relate latency search per station with that station removed; "
                   f"ELEVATED under {ELEVATED_MARGIN_MS} ms of budget left"),
        "cypher_trace": traces,
        "engine_ms": round(sum(t["engine_ms"] for t in traces), 4),
        "wall_ms": round(sum(t["wall_ms"] for t in traces), 4),
    }
