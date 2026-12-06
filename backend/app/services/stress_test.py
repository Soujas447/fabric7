"""Stress test: does restoration stay correct when operations get messy?

A single clean cut is the easy case. Real networks fail in bunches, plans go stale between the moment
they are computed and the moment they are applied, two systems react to the same alarm, and processes
crash half-way through a change. This harness puts the agent's real tools through those conditions and
checks, after every scenario, that the books still balance.

Where it runs
-------------
On a clone of the live store (a Relate store is a directory), reset to baseline, so the live demo is
never touched. Scenarios run one after another on the clone and the clone is reset between them; the
reset itself is checked (the store must hash back to exactly the baseline).

Who restores
------------
"Operators" run the playbook's own sequence with the agent's MCP tool functions: blast radius ->
SRLG-isolated, capacity- and latency-bounded detour -> one-transaction spectrum reallocation. Unlike
the demo playbook, an operator restores every traffic class the cut hit, and replans (up to
MAX_ATTEMPTS) when a reallocation is rejected because the world moved underneath its plan. Operators
can run on separate threads at once; Relate's single engine thread serializes their statements, and
each reallocation is one transaction.

Invariants (checked against the graph, not against what the operators say)
---------------------------------------------------------------------------
* No oversubscription: no span has negative headroom.
* The ledger balances: on every span, the capacity taken equals the bandwidth of the tunnels routed
  over it (plus any competing reservation the scenario made on purpose). Nothing is double-booked,
  nothing leaks.
* No hidden outage: the tunnels that still cross severed glass are exactly the ones the operators
  reported as still down, and none they reported restored.
* Latency budget: every moved tunnel is within its baseline latency plus its strictest job's jitter.
* Trench isolation: every detour avoids the risk group (SRLG) of the cut it answers.
* Wiring: each tunnel's CARRIED_BY links match the subsea cables of the route it is on.
* Clean recovery: reset returns the store to exactly the baseline fingerprint.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import shutil
import threading
import time
import uuid
from typing import Any, Callable

from app.core.config import get_settings
from app.core.database import Engine, engine, run, use_store

MAX_ATTEMPTS = 3
CASCADE_ROUNDS = 12
EPS = 1e-6
CLASS_PRIORITY = ["GRADIENT_SYNC", "CHECKPOINT_BURST", "BULK_BACKUP"]
PRI = "tun_iad_dub_pri"

# --------------------------------------------------------------------------- what the graph says

FP_SPANS = "MATCH ()-[r:OPTICAL_SPAN]->() RETURN r.span_id AS s, r.available_capacity_tbps AS a, r.status AS st"
FP_SEVERED = "MATCH ()-[x:SEVERED_SPAN]->() RETURN x.span_id AS s"
FP_TUNNELS = """
MATCH (t:LogicalTunnel)
OPTIONAL MATCH (t)-[:CARRIED_BY]->(c:CableSystem)
WITH t, collect(c.id) AS carried
RETURN t.id AS id, t.state AS state, t.route_span_ids AS route, t.current_latency_ms AS latency, carried
"""

NEGATIVE = """
MATCH ()-[r:OPTICAL_SPAN]->() WHERE r.available_capacity_tbps < -1e-9
RETURN count(r) AS n, min(r.available_capacity_tbps) AS worst
"""
TAKEN = """
MATCH ()-[r:OPTICAL_SPAN]->() WHERE abs(r.baseline_available_tbps - r.available_capacity_tbps) > 1e-9
RETURN r.span_id AS span_id, r.baseline_available_tbps - r.available_capacity_tbps AS taken
"""
# A tunnel off its baseline route holds a reservation on every live span of the route it is on.
OWED = """
MATCH (t:LogicalTunnel) WHERE t.route_span_ids <> t.baseline_route_span_ids
UNWIND t.route_span_ids AS sid
RETURN sid AS span_id, sum(t.required_bandwidth_gbps) / 1000.0 AS owed
"""
LIVE_SPANS = "MATCH ()-[r:OPTICAL_SPAN]->() WHERE r.span_id IN $ids RETURN r.span_id AS span_id"
ON_DEAD_GLASS = """
MATCH (t:LogicalTunnel)
OPTIONAL MATCH ()-[x:SEVERED_SPAN]->() WHERE x.span_id IN t.route_span_ids
WITH t, count(x) AS dead WHERE dead > 0
RETURN collect(t.id) AS ids
"""
LATENCY = """
MATCH (j:TrainingJob)-[:COORDINATES]->(:NCCL_Ring)-[:USES_TUNNEL]->(t:LogicalTunnel)
WHERE t.route_span_ids <> t.baseline_route_span_ids
WITH t, min(j.max_jitter_ms) AS jitter
RETURN t.id AS id, t.current_latency_ms AS latency, t.baseline_latency_ms + jitter AS ceiling
"""
WIRING = """
MATCH (t:LogicalTunnel)
OPTIONAL MATCH (t)-[:CARRIED_BY]->(c:CableSystem)
RETURN t.id AS id, collect(DISTINCT c.id) AS carried, t.route_span_ids AS route
"""
# One lookup per relationship type; `IN $ids` is a single pass over the spans.
SPAN_CABLES = """
MATCH ()-[r:OPTICAL_SPAN]->() WHERE r.span_id IN $ids
RETURN r.span_id AS span_id, r.cable_id AS cable
"""
SEVERED_CABLES = """
MATCH ()-[x:SEVERED_SPAN]->() WHERE x.span_id IN $ids
RETURN x.span_id AS span_id, x.cable_id AS cable
"""
CARRIER_OF = """
MATCH (t:LogicalTunnel {id: $tunnel})-[:CARRIED_BY]->(c:CableSystem)
MATCH ()-[r:OPTICAL_SPAN {cable_id: c.id}]->()
RETURN DISTINCT c.id AS id, c.name AS name ORDER BY id
"""
CABLE_NAMES = "MATCH (c:CableSystem) WHERE c.id IN $ids RETURN c.id AS id, c.name AS name"
DRAIN = """
MATCH (a:LandingStation {code: $from})-[r:OPTICAL_SPAN {cable_id: $cable}]->(b:LandingStation {code: $to})
SET r.available_capacity_tbps = r.available_capacity_tbps - $take
RETURN r.span_id AS span_id, r.available_capacity_tbps AS left
"""


def _fingerprint() -> str:
    spans = sorted((r["s"], round(r["a"], 6), r["st"]) for r in run(FP_SPANS, track=False).rows)
    severed = sorted(r["s"] for r in run(FP_SEVERED, track=False).rows)
    tunnels = sorted((r["id"], r["state"], list(r["route"]), round(r["latency"], 6), sorted(r["carried"]))
                     for r in run(FP_TUNNELS, track=False).rows)
    blob = json.dumps([spans, severed, tunnels], separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def _reset() -> None:
    from app.ingestion.seed_l7_clusters import RESTORE_TUNNELS
    from app.services.chaos_engine import RESTORE_CAPACITY, RESTORE_SEVERED

    def undo(s) -> None:
        s.run(RESTORE_SEVERED)
        s.run(RESTORE_CAPACITY)
        s.run(RESTORE_TUNNELS)

    engine().transaction(undo)


def _sever(cable_id: str) -> int:
    from app.services.chaos_engine import SEVER

    return len(run(SEVER, {"cable_id": cable_id}).rows)


def _names(ids: list[str]) -> dict[str, str]:
    return {r["id"]: r["name"] for r in run(CABLE_NAMES, {"ids": ids}, track=False).rows}


def _check(name: str, ok: bool, detail: str) -> dict[str, Any]:
    return {"name": name, "ok": bool(ok), "detail": detail}


def _parallel(*fns: Callable[[], Any]) -> list[Any]:
    """Run each fn on its own thread, each with its own copy of this context (so it sees the clone)."""
    results: list[Any] = [None] * len(fns)
    errors: list[BaseException] = []

    def go(i: int, ctx: contextvars.Context, fn: Callable[[], Any]) -> None:
        try:
            results[i] = ctx.run(fn)
        except BaseException as exc:  # surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(i, contextvars.copy_context(), fn)) for i, fn in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if errors:
        raise errors[0]
    return results


# --------------------------------------------------------------------------- operators


def _plan(cable_id: str) -> list[dict[str, Any]]:
    """What an operator decides from the graph right now: one detour per traffic class the cut hit."""
    from mcp_server.tools.blast_radius import trace_severed_blast_radius
    from mcp_server.tools.detour_finder import compute_optimal_optical_detour

    blast = trace_severed_blast_radius(cable_id)
    affected = blast.get("affected_tunnels", [])
    plans = []
    for cls in CLASS_PRIORITY:
        group = [t for t in affected if t["traffic_class"] == cls]
        if not group:
            continue
        riders = {j for t in group for j in t["jobs"]}
        job = min((j for j in blast["affected_jobs"] if j["job_id"] in riders),
                  key=lambda j: (j["priority"], j["max_jitter_ms"]))
        required = sum(t["required_bandwidth_gbps"] for t in group) / 1000.0
        ceiling = round(group[0]["baseline_latency_ms"] + job["max_jitter_ms"], 4)
        detour = compute_optimal_optical_detour(group[0]["src_gateway"], group[0]["dst_gateway"], required, ceiling,
                                                blast["srlg_violation_id"], candidate_paths=1)
        valid = [c for c in detour["candidates"]
                 if c["within_ceiling"] and c["srlg_isolation_verified"] and c["capacity_verified"]]
        plans.append({"cable": cable_id, "traffic_class": cls, "tunnels": [t["tunnel_id"] for t in group],
                      "required_tbps": required, "ceiling_ms": ceiling, "excluded_srlg": blast["srlg_violation_id"],
                      "route": valid[0] if valid else None,
                      "reason": None if valid else (detour["reason"] or "no candidate meets every constraint")})
    return plans


def _execute(plan: dict[str, Any]) -> dict[str, Any]:
    from mcp_server.tools.spectrum_allocator import execute_spectrum_reallocation

    hops = [{"from": h["from"], "to": h["to"], "cable": h["cable"]} for h in plan["route"]["hops"]]
    return execute_spectrum_reallocation(hops, plan["required_tbps"], plan["traffic_class"], plan["tunnels"])


class _Book:
    """What one scenario did, and what its operators claim."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.actions: list[dict[str, Any]] = []
        self.claims: dict[str, str] = {}  # tunnel -> "restored" | "down", latest word wins
        self.external: dict[str, float] = {}  # span -> Tbps taken on purpose by a competing tenant

    def record(self, operator: str, attempt: int, plan: dict[str, Any], status: str, detail: str | None = None,
               ms: float | None = None, final: bool = False) -> None:
        route = plan.get("route") or {}
        hops = route.get("hops", [])
        action = {
            "operator": operator, "attempt": attempt, "cut": plan["cable"], "traffic_class": plan["traffic_class"],
            "tunnels": plan["tunnels"], "status": status, "detail": detail,
            "via": route.get("cables_used", []), "latency_ms": route.get("total_latency_ms"),
            "ceiling_ms": plan["ceiling_ms"], "required_tbps": plan["required_tbps"],
            "excluded_srlg": plan["excluded_srlg"],
            "srlg_clean": all(h.get("srlg_id") != plan["excluded_srlg"] for h in hops) if hops else None,
            "ms": ms,
        }
        with self.lock:
            self.actions.append(action)
            if status == "APPLIED":
                self.claims.update({t: "restored" for t in plan["tunnels"]})
            elif status == "REFUSED" or (final and status == "REJECTED_INSUFFICIENT_HEADROOM"):
                self.claims.update({t: "down" for t in plan["tunnels"]})

    def heal(self, cable_id: str, operator: str, barrier: threading.Barrier | None = None) -> None:
        """Restore everything the cut on cable_id broke, replanning when the world moved under the plan."""
        for attempt in range(1, MAX_ATTEMPTS + 1):
            plans = _plan(cable_id)
            if barrier is not None and attempt == 1:
                barrier.wait()  # every operator has planned on the same view before anyone applies
            retry = False
            for p in plans:
                if p["route"] is None:
                    self.record(operator, attempt, p, "REFUSED", p["reason"])
                    continue
                t0 = time.perf_counter()
                res = _execute(p)
                self.record(operator, attempt, p, res["status"], res.get("detail"),
                            round((time.perf_counter() - t0) * 1000, 2), final=attempt == MAX_ATTEMPTS)
                retry |= res["status"].startswith("REJECTED")
            if not retry:
                return


# --------------------------------------------------------------------------- invariants


def _invariants(book: _Book) -> list[dict[str, Any]]:
    checks = []

    neg = run(NEGATIVE, track=False).rows[0]
    checks.append(_check("No oversubscription", neg["n"] == 0,
                         "every span has headroom >= 0" if neg["n"] == 0
                         else f"{neg['n']} spans over-reserved (worst {neg['worst']:.3f} Tbps)"))

    taken = {r["span_id"]: r["taken"] for r in run(TAKEN, track=False).rows}
    owed_rows = run(OWED, track=False).rows
    live = {r["span_id"] for r in run(LIVE_SPANS, {"ids": [r["span_id"] for r in owed_rows]}, track=False).rows}
    owed = {r["span_id"]: r["owed"] for r in owed_rows if r["span_id"] in live}  # severed spans hold nothing
    for sid, tbps in book.external.items():
        owed[sid] = owed.get(sid, 0.0) + tbps
    off = [s for s in set(taken) | set(owed) if abs(taken.get(s, 0.0) - owed.get(s, 0.0)) > EPS]
    checks.append(_check("Capacity ledger balances", not off,
                         f"{len(taken)} spans carry reservations; each equals the tunnels routed over it"
                         if not off else f"{len(off)} spans off, e.g. {off[0]}: taken "
                         f"{taken.get(off[0], 0):.3f} vs owed {owed.get(off[0], 0):.3f} Tbps"))

    dead = set(run(ON_DEAD_GLASS, track=False).rows[0]["ids"])
    down = {t for t, c in book.claims.items() if c == "down"}
    lied = {t for t, c in book.claims.items() if c == "restored"} & dead
    honest = dead == down and not lied
    checks.append(_check("No hidden outage", honest,
                         (f"{len(dead)} tunnel(s) still on severed glass, all reported down" if dead
                          else "no tunnel crosses severed glass") if honest
                         else f"on dead glass {sorted(dead)}, reported down {sorted(down)}"))

    lat = run(LATENCY, track=False).rows
    over = [r for r in lat if r["latency"] > r["ceiling"] + EPS]
    checks.append(_check("Latency within budget", not over,
                         f"{len(lat)} moved tunnel(s) within baseline + jitter budget" if not over
                         else f"{over[0]['id']} at {over[0]['latency']} ms > {over[0]['ceiling']} ms"))

    applied = [a for a in book.actions if a["status"] == "APPLIED"]
    dirty = [a for a in applied if not a["srlg_clean"]]
    checks.append(_check("Trench isolation", not dirty,
                         f"{len(applied)} detour(s), none in the failed cable's risk group" if not dirty
                         else f"detour for {dirty[0]['cut']} crosses {dirty[0]['excluded_srlg']}"))

    wiring = run(WIRING, track=False).rows
    ids = sorted({sid for r in wiring for sid in r["route"]})
    cable_of = {r["span_id"]: r["cable"] for q in (SPAN_CABLES, SEVERED_CABLES)
                for r in run(q, {"ids": ids}, track=False).rows}
    bad = [r["id"] for r in wiring
           if set(r["carried"]) != {cable_of.get(sid) for sid in r["route"]} - {"backhaul", None}]
    checks.append(_check("Tunnel wiring matches route", not bad,
                         f"{len(wiring)} tunnels: CARRIED_BY = the subsea cables of the route" if not bad
                         else f"{bad} carried by cables off their route"))
    return checks


# --------------------------------------------------------------------------- scenarios


CORRIDOR = ["dunant", "marea", "amitie", "havfrueaec-2"]  # the cables all four tunnels ride at baseline


def _concurrent(book: _Book) -> dict[str, Any]:
    names = _names(CORRIDOR)
    _parallel(*[(lambda c=c: _sever(c)) for c in CORRIDOR])
    barrier = threading.Barrier(len(CORRIDOR), timeout=180)
    _parallel(*[(lambda c=c, i=i: book.heal(c, f"Operator {'ABCD'[i]}", barrier)) for i, c in enumerate(CORRIDOR)])
    rejected = [a for a in book.actions if a["status"].startswith("REJECTED")]
    applied = [a for a in book.actions if a["status"] == "APPLIED"]
    return {"story": [
        f"{', '.join(names[c] for c in CORRIDOR)}: all four cables the cluster uses are cut at the same instant, "
        "from four threads.",
        "Four operators plan on the same view of the network, then apply at once.",
        (f"{len(rejected)} plan(s) lost the race for capacity and replanned on fresh state; " if rejected
         else "No plan lost a race for capacity; ") + f"{len(applied)} detour(s) applied.",
    ], "checks": []}


def _duplicate(book: _Book) -> dict[str, Any]:
    _sever("dunant")
    barrier = threading.Barrier(2, timeout=120)
    _parallel(lambda: book.heal("dunant", "Operator A", barrier), lambda: book.heal("dunant", "Operator B", barrier))
    applied = [a for a in book.actions if a["status"] == "APPLIED" and PRI in a["tunnels"]]
    stale = [a for a in book.actions if a["status"] == "REJECTED_STALE_PLAN"]
    return {"story": [
        "Dunant cut. The same alarm reaches two operators, who both plan the same fix.",
        "Both apply. The second finds the tunnels already restored and is refused as a stale plan.",
    ], "checks": [_check("Restored exactly once", len(applied) == 1 and len(stale) >= 1,
                         f"{len(applied)} applied, {len(stale)} refused as stale: capacity booked once")]}


def _stale_capacity(book: _Book) -> dict[str, Any]:
    _sever("dunant")
    plan = next(p for p in _plan("dunant") if p["route"])
    hop = min((h for h in plan["route"]["hops"] if h["medium"] == "SUBSEA"), key=lambda h: h["available_capacity_tbps"])
    take = round(hop["available_capacity_tbps"] - plan["required_tbps"] / 2, 6)
    drained = run(DRAIN, {"from": hop["from"], "to": hop["to"], "cable": hop["cable"], "take": take}).rows[0]
    book.external[drained["span_id"]] = take
    before = _fingerprint()
    res = _execute(plan)
    book.record("Operator A", 1, plan, res["status"], res.get("detail"))
    unchanged = _fingerprint() == before
    book.heal("dunant", "Operator A")
    name = _names([hop["cable"]]).get(hop["cable"], hop["cable"])
    return {"story": [
        f"Dunant cut. The operator plans a detour over {name}.",
        f"Before it applies, another tenant reserves {take:.1f} Tbps on that span, leaving "
        f"{drained['left']:.1f} Tbps: less than the {plan['required_tbps']:.1f} Tbps the plan needs.",
        "The stale plan is rejected in its transaction, the operator replans on fresh state.",
    ], "checks": [
        _check("Stale plan refused", res["status"] == "REJECTED_INSUFFICIENT_HEADROOM", res["status"]),
        _check("Refusal left no trace", unchanged, "store hash identical before and after the rejected change"),
    ]}


def _stale_topology(book: _Book) -> dict[str, Any]:
    _sever("dunant")
    plan = next(p for p in _plan("dunant") if p["route"])
    second = plan["route"]["cables_used"][0]
    _sever(second)
    before = _fingerprint()
    res = _execute(plan)
    book.record("Operator A", 1, plan, res["status"], res.get("detail"))
    unchanged = _fingerprint() == before
    book.heal("dunant", "Operator A")
    book.heal(second, "Operator A")
    name = _names([second]).get(second, second)
    applied = [a for a in book.actions if a["status"] == "APPLIED"]
    avoided = all(second not in a["via"] and "dunant" not in a["via"] for a in applied)
    return {"story": [
        f"Dunant cut. The operator plans a detour over {name}.",
        f"Before it applies, {name} is cut too: the plan now points at dead glass.",
        "The reservation finds a missing hop and rolls back; the operator replans around both cuts.",
    ], "checks": [
        _check("Plan onto a dead cable refused", res["status"] == "REJECTED_INSUFFICIENT_HEADROOM",
               res.get("detail") or res["status"]),
        _check("Refusal left no trace", unchanged, "store hash identical before and after the rejected change"),
        _check("New routes avoid both cuts", avoided and bool(applied),
               f"{len(applied)} detour(s) applied, none over Dunant or {name}"),
    ]}


def _crash(book: _Book) -> dict[str, Any]:
    from mcp_server.tools.spectrum_allocator import FAULT_INJECTION

    class Crash(RuntimeError):
        pass

    def boom(stage: str) -> None:
        if stage == "rebound":
            raise Crash("process died after reserving spectrum and moving the tunnels, before commit")

    _sever("dunant")
    plan = next(p for p in _plan("dunant") if p["route"])
    before = _fingerprint()
    token = FAULT_INJECTION.set(boom)
    try:
        _execute(plan)
        crashed = False
    except Crash:
        crashed = True
    finally:
        FAULT_INJECTION.reset(token)
    unchanged = _fingerprint() == before
    book.record("Operator A", 1, plan, "CRASHED", "died after reserving spectrum and rebinding tunnels")
    book.heal("dunant", "Operator A")
    return {"story": [
        "Dunant cut. The operator reserves spectrum and moves the tunnels, then dies before commit.",
        "Relate rolls the transaction back: no half-reserved spans, no tunnel left between routes.",
        "A fresh operator retries from the graph and restores.",
    ], "checks": [
        _check("Crash injected mid-change", crashed, "fault raised after reserve + rebind, inside the transaction"),
        _check("Crash left no trace", unchanged, "store hash identical before the change and after the crash"),
    ]}


def _cascade(book: _Book) -> dict[str, Any]:
    rounds = []
    for n in range(1, CASCADE_ROUNDS + 1):
        carriers = run(CARRIER_OF, {"tunnel": PRI}, track=False).rows
        if not carriers:
            break
        _parallel(*[(lambda c=c: _sever(c["id"])) for c in carriers])  # every cable it rides, at once
        start = len(book.actions)
        for c in carriers:
            book.heal(c["id"], "Operator A")
        mine = [a for a in book.actions[start:] if PRI in a["tunnels"]]
        last = mine[-1] if mine else None
        held = _invariants(book)
        rounds.append({"round": n, "cut": [c["name"] for c in carriers], "status": last["status"] if last else "UNTOUCHED",
                       "via": last["via"] if last and last["status"] == "APPLIED" else [],
                       "latency_ms": last["latency_ms"] if last and last["status"] == "APPLIED" else None,
                       "ceiling_ms": last["ceiling_ms"] if last else None,
                       "detail": last["detail"] if last else None,
                       "invariants_held": all(c["ok"] for c in held)})
        if not last or last["status"] != "APPLIED":
            break
    via = sorted({c for r in rounds for c in r["via"]})
    names = _names(via)
    for r in rounds:
        r["via"] = [names.get(c, c) for c in r["via"]]
    survived = sum(1 for r in rounds if r["status"] == "APPLIED")
    ended = rounds[-1] if rounds else None
    return {"story": [
        "Adversarial cascade: each round cuts every cable the primary gradient tunnel is riding right now.",
        f"Restored {survived} time(s) in a row; " + (
            f"after cut {ended['round']} no detour meets the {ended['ceiling_ms']:.1f} ms budget, so it is reported "
            "down instead of being forced onto a route that breaks the job." if ended and ended["status"] != "APPLIED"
            else f"still restored after {len(rounds)} rounds."),
    ], "rounds": rounds, "checks": [
        _check("Invariants held after every cut", all(r["invariants_held"] for r in rounds),
               f"{len(rounds)} rounds, ledger and routes re-checked after each"),
        _check("Ends in an honest refusal, not a forced route",
               not ended or ended["status"] == "APPLIED" or ended["status"] in ("REFUSED", "REJECTED_INSUFFICIENT_HEADROOM"),
               (ended["detail"] or ended["status"]) if ended else "no rounds"),
    ]}


SCENARIOS: list[tuple[str, str, str, Callable[[_Book], dict[str, Any]]]] = [
    ("concurrent", "Four cuts at once", "Every cable the cluster uses fails together; four operators race for capacity.",
     _concurrent),
    ("duplicate", "Duplicate alarm", "Two operators react to the same cut. Is it fixed once or booked twice?",
     _duplicate),
    ("stale_capacity", "Stale capacity", "The headroom a plan counted on is gone before the plan is applied.",
     _stale_capacity),
    ("stale_topology", "Stale topology", "The detour itself is cut between planning and applying.",
     _stale_topology),
    ("crash", "Crash mid-change", "The process dies after reserving spectrum and moving tunnels, before commit.",
     _crash),
    ("cascade", "Cascading failures", "Keep cutting whatever the gradient traffic moved onto, until nothing is left.",
     _cascade),
]


# --------------------------------------------------------------------------- run

_lock = threading.Lock()
_state: dict[str, Any] = {"running": False, "error": None, "report": None}


def state() -> dict[str, Any]:
    return dict(_state)


def _scenario(key: str, title: str, question: str, fn: Callable[[_Book], dict[str, Any]], baseline: str) -> dict:
    book = _Book()
    t0 = time.perf_counter()
    out = fn(book)
    checks = out["checks"] + _invariants(book)
    _reset()
    recovered = _fingerprint() == baseline
    checks.append(_check("Reset restores baseline", recovered, "store hash identical to baseline after reset"
                         if recovered else "store differs from baseline after reset"))
    return {
        "key": key, "title": title, "question": question, "story": out["story"],
        "passed": all(c["ok"] for c in checks), "checks": checks, "actions": book.actions,
        "rounds": out.get("rounds"), "ms": round((time.perf_counter() - t0) * 1000, 1),
        "transactions": sum(1 for a in book.actions if a["status"] not in ("REFUSED",)),
        "rejected": sum(1 for a in book.actions if a["status"].startswith("REJECTED") or a["status"] == "CRASHED"),
    }


def start(progress: Callable[[str], None] | None = None, only: list[str] | None = None) -> dict[str, Any]:
    with _lock:
        if _state["running"]:
            raise RuntimeError("a stress test is already running")
        _state.update(running=True, error=None)
    path = get_settings().scratch_path / f"stress-{uuid.uuid4().hex[:8]}"
    snap: Engine | None = None
    try:
        t0 = time.perf_counter()
        engine().clone_to(path)
        snap = Engine(path, name="stress")
        clone_ms = (time.perf_counter() - t0) * 1000
        scenarios = []
        with use_store(snap):
            _reset()
            baseline = _fingerprint()
            for key, title, question, fn in SCENARIOS:
                if only and key not in only:
                    continue
                if progress:
                    progress(title)
                scenarios.append(_scenario(key, title, question, fn, baseline))
        report = {
            "passed": all(s["passed"] for s in scenarios),
            "scenarios": scenarios,
            "checks": sum(len(s["checks"]) for s in scenarios),
            "checks_passed": sum(c["ok"] for s in scenarios for c in s["checks"]),
            "transactions": sum(s["transactions"] for s in scenarios),
            "rejected": sum(s["rejected"] for s in scenarios),
            "clone_ms": round(clone_ms, 1),
            "total_ms": round((time.perf_counter() - t0) * 1000, 1),
            "finished_at": time.time(),
            "sandbox": "cloned store, reset between scenarios; the live store is never written",
        }
        _state["report"] = report
        return report
    except Exception as exc:
        _state["error"] = str(exc)
        raise
    finally:
        if snap is not None:
            snap.close()
        shutil.rmtree(path, ignore_errors=True)
        _state["running"] = False


def latest() -> dict[str, Any] | None:
    return _state["report"]
