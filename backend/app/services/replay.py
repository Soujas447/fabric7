"""Replay a real cable event on the real map: the Red Sea cuts of 24 February 2024.

Three cables were cut on the same day (AAE-1, Seacom and EIG); the most likely cause was the dragged anchor
of a sinking ship, and the last repair finished in July 2024. Fabric7 cuts the same three cables on
TeleGeography's map inside one Relate transaction, measures what changed, and rolls back, so the live store
is never written. Nothing here depends on the modelled GPU cluster: stations, cables, routes and latency
all come from the real map.

What it measures
----------------
* Stranded stations  ANY SHORTEST from every landing point of the three cables back to the network's core;
                     a station with no path left is cut off, and its island is expanded.
* Routes             The lowest-latency path for Asia/Africa -> Europe pairs that rode the three cables,
                     before the cut and after it, with the cables each one now uses.
* Shared strait      Which of the cables the new routes lean on sit in the same Bab-el-Mandeb risk group
                     (a derived shared-risk group, see the README), i.e. what a second anchor there would hit.
"""

from __future__ import annotations

import time
from typing import Any

from app.core.database import engine, run
from app.core.paths import STRANDED, latency_search, reachable_from
from app.core.telemetry import telemetry

CORE = "IAD"
STRAIT = "SRLG-BAB-EL-MANDEB"

RED_SEA_2024 = {
    "id": "red-sea-2024",
    "title": "Red Sea, 24 February 2024",
    "summary": "Three cables cut on the same day; the most likely cause was the dragged anchor of a sinking ship. "
               "The last repair finished in July 2024.",
    "cables": ["asia-africa-europe-1-aae-1", "europe-india-gateway-eig", "seacomtata-tgn-eurasia"],
    # Asia and East Africa to Europe: pairs whose best route used the cut cables.
    "pairs": [("MUM", "MRS"), ("SIH", "MRS"), ("MUM", "BDE")],
    "sources": [
        "https://www.datacenterknowledge.com/outages/houthi-sunk-ship-seen-as-likely-cause-of-severed-red-sea-cables",
        "https://www.datacenterdynamics.com/en/news/subsea-cable-repairs-in-houthi-controlled-waters-in-the-red-sea-completed/",
    ],
}

_last: dict[str, Any] | None = None


def _route(r: dict[str, Any]) -> dict[str, Any] | None:
    if not r.get("path_found"):
        return None
    return {"ms": round(r["total_latency_ms"], 2), "cables": r["cables_used"], "hops": r["hop_sequence"]}


def replay(event: dict[str, Any] = RED_SEA_2024) -> dict[str, Any]:
    """Cut the event's cables in one transaction, measure, roll back. The live store is unchanged."""
    global _last
    cables = event["cables"]
    names = {r["id"]: r["name"] for r in run("MATCH (c:CableSystem) WHERE c.id IN $c RETURN c.id AS id, c.name AS name",
                                              {"c": cables}, read_only=True, track=False).rows}
    missing = [c for c in cables if c not in names]
    if missing:
        raise ValueError(f"not in the cable map: {', '.join(missing)}")
    strait = {r["c"] for r in run("MATCH ()-[r:OPTICAL_SPAN {srlg_id: $s}]->() RETURN DISTINCT r.cable_id AS c",
                                  {"s": STRAIT}, read_only=True, track=False).rows}
    cable_names = {r["id"]: r["name"] for r in run("MATCH (c:CableSystem) RETURN c.id AS id, c.name AS name",
                                                    read_only=True, track=False).rows}

    def what_if(s) -> dict[str, Any]:
        t0 = time.perf_counter()
        searched_ms = 0.0

        def routes() -> dict[str, Any]:
            nonlocal searched_ms
            out = {}
            for a, b in event["pairs"]:
                res = latency_search(s, a, b)
                searched_ms += res.get("engine_ms", 0.0)
                out[f"{a}-{b}"] = _route(res)
            return out

        before = routes()
        core = reachable_from(s, CORE)
        codes = s.run("""MATCH (a:LandingStation)-[r:OPTICAL_SPAN]->() WHERE r.cable_id IN $c
                         RETURN collect(DISTINCT a.code) AS codes""", {"c": cables}, track=False).rows[0]["codes"]
        res = s.run("MATCH ()-[r:OPTICAL_SPAN]->() WHERE r.cable_id IN $c DELETE r RETURN count(r) AS n",
                    {"c": cables}, track=False)
        spans, engine_ms = res.rows[0]["n"], res.engine_ms
        st = s.run(STRANDED, {"codes": codes, "core": CORE}, track=False)
        engine_ms += st.engine_ms
        island: set[str] = set()
        for code in st.rows[0]["stranded"] if st.rows else []:
            island |= reachable_from(s, code)
        after = routes()
        lost = sorted(island & core)  # stations that were connected before and are not now
        rows = s.run("""MATCH (n:LandingStation) WHERE n.id IN $ids
                        RETURN n.code AS code, n.name AS name, n.country_name AS country ORDER BY n.name""",
                     {"ids": lost}, track=False).rows
        return {"spans": spans, "codes": codes, "before": before, "after": after, "stranded": rows,
                "engine_ms": engine_ms + searched_ms, "wall_ms": (time.perf_counter() - t0) * 1000}

    out = engine().transaction(what_if, commit=False)
    telemetry.record(f"replay {event['id']}: cut {len(cables)} cables, measure, ROLLBACK", out["engine_ms"],
                     out["spans"], kind="whatif")

    station_names = {r["code"]: r["name"] for r in run(
        "MATCH (n:LandingStation) WHERE n.code IN $c RETURN n.code AS code, n.name AS name",
        {"c": [c for p in event["pairs"] for c in p]}, read_only=True, track=False).rows}
    routes = []
    for a, b in event["pairs"]:
        key = f"{a}-{b}"
        bef, aft = out["before"][key], out["after"][key]
        routes.append({
            "from": a, "to": b, "from_name": station_names.get(a, a), "to_name": station_names.get(b, b),
            "before": bef, "after": aft,
            "delta_ms": round(aft["ms"] - bef["ms"], 2) if bef and aft else None,
            "used_cut_cables": bool(bef and set(bef["cables"]) & set(cables)),
            "after_in_strait": [c for c in (aft["cables"] if aft else []) if c in strait],
        })
    leaned_on = sorted({c for r in routes for c in r["after_in_strait"]})
    _last = {
        "event": {k: event[k] for k in ("id", "title", "summary", "sources")},
        "cables": [{"id": c, "name": names[c]} for c in cables],
        "spans_cut": out["spans"],
        "landing_points": len(out["codes"]),
        "stranded": out["stranded"],
        "routes": routes,
        "strait": {"risk_group": STRAIT, "cables_in_group": len(strait),
                   "detour_cables_in_group": [{"id": c, "name": cable_names.get(c, c)} for c in leaned_on]},
        "detour_cables": sorted({c for r in routes if r["after"] for c in r["after"]["cables"]}),
        "engine_ms": round(out["engine_ms"], 1),
        "wall_ms": round(out["wall_ms"], 1),
        "written": False,
    }
    return _last


def last() -> dict[str, Any] | None:
    return _last
