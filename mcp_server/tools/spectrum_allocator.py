"""Tool 4: execute_spectrum_reallocation - reserve spectrum on a detour and emit ROADM config.

The whole change is one Relate transaction: reserve spectrum on every hop, demote background
traffic, and move the tunnels onto the new route. The reservation statement only matches when every
requested hop exists and has headroom; if it does not, or any later step fails, the transaction is
rolled back and the store is exactly as it was. Readers never see a half-applied reroute.

Two more guards make it safe under concurrent failures and stale plans: a tunnel that already holds a
detour gives that reservation back before it takes a new one (no capacity leaks when a detour fails in
turn), and tunnels that no longer cross severed glass are refused as a stale plan (two operators, or
a duplicate alarm, never book the same restoration twice).
The ROADM payload is a simulation (no hardware is driven); its shape follows the
ITU-T G.694.1 flexible grid (6.25 GHz centre granularity, 12.5 GHz slot width).
"""

from __future__ import annotations

import time
from contextvars import ContextVar
from typing import Any, Callable

from app.core.database import engine

RESERVE = """
UNWIND $allocated_hops AS hop
MATCH (a:LandingStation {code: hop.from})-[r:OPTICAL_SPAN {cable_id: hop.cable}]->(b:LandingStation {code: hop.to})
WITH collect({r: r, a: a.code, b: b.code}) AS matched
WHERE size(matched) = size($allocated_hops)
  AND all(m IN matched WHERE m.r.available_capacity_tbps >= $allocated_tbps)
UNWIND matched AS m
WITH m.r AS r, m.a AS a, m.b AS b
SET r.available_capacity_tbps = r.available_capacity_tbps - $allocated_tbps
RETURN r.span_id AS updated_span, a AS from_code, b AS to_code, r.cable_id AS cable, r.medium AS medium,
       r.length_km AS length_km, r.latency_ms AS latency_ms, r.available_capacity_tbps AS remaining_headroom
"""

# A tunnel that was already rerouted holds a reservation on its detour. When that detour fails too and
# the tunnel moves again, the bandwidth it held on the surviving spans of the old detour is given back,
# in the same transaction, so capacity never leaks across repeated failures.
HELD = """
MATCH (t:LogicalTunnel) WHERE t.id IN $tunnel_ids AND t.route_span_ids <> t.baseline_route_span_ids
UNWIND t.route_span_ids AS sid
RETURN sid AS span_id, sum(t.required_bandwidth_gbps) / 1000.0 AS tbps
"""
# `span_id IN $list` rather than UNWIND + property match: Relate answers it in one pass over the spans.
RELEASE_PREVIOUS = """
MATCH ()-[r:OPTICAL_SPAN]->() WHERE r.span_id IN $span_ids
SET r.available_capacity_tbps = r.available_capacity_tbps + $held[r.span_id]
RETURN r.span_id AS span_id, $held[r.span_id] AS released_tbps
"""

# Stale-plan guard: a tunnel is only moved if its current route still crosses severed glass. If another
# operator (or a duplicate alarm) already restored it, the plan is stale and nothing is booked twice.
STILL_BROKEN = """
MATCH (t:LogicalTunnel) WHERE t.id IN $tunnel_ids
OPTIONAL MATCH ()-[x:SEVERED_SPAN]->() WHERE x.span_id IN t.route_span_ids
RETURN t.id AS tunnel_id, t.state AS state, count(x) AS severed_spans
"""

DEMOTE_BACKGROUND = """
MATCH (t:LogicalTunnel {traffic_class: 'BULK_BACKUP'})-[:CARRIED_BY]->(cs:CableSystem)
WHERE cs.id IN $cables AND t.state <> 'DEMOTED_SCAVENGER' AND NOT t.id IN $exclude
SET t.state = 'DEMOTED_SCAVENGER'
RETURN DISTINCT t.id AS demoted_tunnel
"""

REBIND_TUNNELS = """
MATCH (t:LogicalTunnel) WHERE t.id IN $tunnel_ids
OPTIONAL MATCH (t)-[c:CARRIED_BY]->(:CableSystem)
DELETE c
WITH DISTINCT t
SET t.state = 'REROUTED', t.route_codes = $route_codes, t.route_span_ids = $route_span_ids,
    t.current_latency_ms = $latency_ms
WITH t
UNWIND $cables AS cid
MATCH (cs:CableSystem {id: cid})
CREATE (t)-[:CARRIED_BY]->(cs)
RETURN t.id AS tunnel_id, collect(cs.id) AS carried_by
"""

GRID_ANCHOR_THZ = 193.1


def _roadm_payload(rows: list[dict], slice_tbps: float, traffic_class: str) -> dict[str, Any]:
    """Simulated flex-grid configuration: one media channel per hop, carriers sized by reach."""
    nodes = []
    for i, r in enumerate(rows):
        long_haul = r["length_km"] > 3000
        carrier_gbps = 400 if long_haul else 800
        modulation = "PCS-16QAM" if long_haul else "PCS-64QAM"
        slot_ghz = 87.5 if long_haul else 112.5
        carriers = max(1, int(-(-slice_tbps * 1000 // carrier_gbps)))
        width_ghz = carriers * slot_ghz
        centre_thz = round(GRID_ANCHOR_THZ + (i % 8) * 0.0125 * 16, 5)
        nodes.append({
            "roadm": f"ROADM-{r['from_code']}",
            "degree_out": f"{r['cable']}/{r['to_code']}",
            "action": "ADD" if i == 0 else "EXPRESS",
            "span_id": r["updated_span"],
            "media_channel": {
                "centre_frequency_thz": centre_thz,
                "slot_width_ghz": width_ghz,
                "n": round((centre_thz - GRID_ANCHOR_THZ) / 0.00625),
                "m": int(width_ghz / 12.5),
            },
            "carriers": carriers,
            "carrier_rate_gbps": carrier_gbps,
            "modulation": modulation,
            "launch_power_dbm_per_carrier": 1.0 if long_haul else 0.0,
        })
    if rows:
        nodes.append({"roadm": f"ROADM-{rows[-1]['to_code']}", "action": "DROP", "span_id": rows[-1]["updated_span"]})
    return {
        "simulated": True,
        "grid": "ITU-T G.694.1 flexgrid",
        "traffic_class": traffic_class,
        "priority_queue": "EF" if traffic_class == "GRADIENT_SYNC" else "AF31",
        "slice_tbps": slice_tbps,
        "nodes": nodes,
    }


class _Rejected(Exception):
    def __init__(self, traces: list[dict], status: str = "REJECTED_INSUFFICIENT_HEADROOM", detail: str = "") -> None:
        super().__init__(status)
        self.traces = traces
        self.status = status
        self.detail = detail


# Test hook for the stress harness: called inside the transaction at each stage ("released", "reserved",
# "rebound"). Raising from it simulates a crash part-way through a reroute. A context variable, so it only
# ever affects the harness's own calls, never a live restoration running at the same time.
FAULT_INJECTION: ContextVar[Callable[[str], None] | None] = ContextVar("fault_injection", default=None)




def execute_spectrum_reallocation(
    hop_sequence: list[dict],
    spectrum_slice_tbps: float,
    traffic_class: str,
    tunnel_ids: list[str] | None = None,
) -> dict[str, Any]:
    from mcp_server.tools import summarize_timing

    hops = [{"from": h["from"], "to": h["to"], "cable": h["cable"]} for h in hop_sequence]
    t0 = time.perf_counter()
    fault = FAULT_INJECTION.get()  # read here: the transaction body runs on the engine thread

    def checkpoint(stage: str) -> None:
        if fault is not None:
            fault(stage)

    def apply(s) -> dict[str, Any]:
        traces: list[dict] = []
        broken: list[dict] = []
        if tunnel_ids:
            check = s.run(STILL_BROKEN, {"tunnel_ids": tunnel_ids})
            traces.append(check.trace("stale_plan_guard"))
            broken = check.rows
            held = s.run(HELD, {"tunnel_ids": tunnel_ids})
            traces.append(held.trace("reservations_held"))
            if held.rows:  # moving a tunnel that already sits on a detour: give that detour back first
                release = s.run(RELEASE_PREVIOUS, {"span_ids": [r["span_id"] for r in held.rows],
                                                   "held": {r["span_id"]: r["tbps"] for r in held.rows}})
                traces.append(release.trace("release_previous_reservation"))
            checkpoint("released")
        reserve = s.run(RESERVE, {"allocated_hops": hops, "allocated_tbps": spectrum_slice_tbps})
        traces.append(reserve.trace("reserve_spectrum"))
        if len(reserve.rows) != len(hops):
            raise _Rejected(traces)
        if tunnel_ids:
            healthy = sorted({r["tunnel_id"] for r in broken if r["severed_spans"] == 0}
                             | (set(tunnel_ids) - {r["tunnel_id"] for r in broken}))
            if healthy:
                raise _Rejected(traces, "REJECTED_STALE_PLAN",
                                f"{', '.join(healthy)} no longer crosses a severed span; another change already restored it")
        checkpoint("reserved")
        ordered = []
        for h in hops:
            ordered.append(next(r for r in reserve.rows
                                if r["from_code"] == h["from"] and r["to_code"] == h["to"] and r["cable"] == h["cable"]))
        cables = list(dict.fromkeys(r["cable"] for r in ordered if r["medium"] == "SUBSEA"))
        # Never demote the tunnels this reallocation exists to move.
        demote = s.run(DEMOTE_BACKGROUND, {"cables": cables, "exclude": tunnel_ids or []})
        traces.append(demote.trace("demote_background_traffic"))
        latency = round(sum(r["latency_ms"] for r in ordered), 4)
        rebound: list[dict] = []
        if tunnel_ids:
            rebind = s.run(REBIND_TUNNELS, {
                "tunnel_ids": tunnel_ids,
                "route_codes": [hops[0]["from"]] + [h["to"] for h in hops],
                "route_span_ids": [r["updated_span"] for r in ordered],
                "latency_ms": latency,
                "cables": cables,
            })
            traces.append(rebind.trace("rebind_logical_tunnels"))
            rebound = rebind.rows
            checkpoint("rebound")
        return {"ordered": ordered, "demoted": [r["demoted_tunnel"] for r in demote.rows], "latency": latency,
                "rebound": rebound, "traces": traces}

    try:
        done = engine().transaction(apply)
    except _Rejected as rej:
        return {
            "status": rej.status,
            "detail": rej.detail or "a hop is missing (severed or unknown) or lacks the headroom",
            "transaction": "rolled back",
            "execution_time_ms": round((time.perf_counter() - t0) * 1000, 4),
            "updated_spans": [],
            "cypher_trace": rej.traces,
            **summarize_timing(rej.traces),
        }

    execution_ms = (time.perf_counter() - t0) * 1000
    timing = summarize_timing(done["traces"])
    return {
        "status": "APPLIED",
        "transaction": "committed",
        "execution_time_ms": round(execution_ms, 4),
        "route_latency_ms": done["latency"],
        "updated_spans": [{"span_id": r["updated_span"], "remaining_headroom_tbps": round(r["remaining_headroom"], 3)}
                          for r in done["ordered"]],
        "demoted_tunnels": done["demoted"],
        "rebound_tunnels": done["rebound"],
        "roadm_configuration_payload": _roadm_payload(done["ordered"], spectrum_slice_tbps, traffic_class),
        "cypher_trace": done["traces"],
        **timing,
    }
