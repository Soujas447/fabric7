"""Graph algorithms written in Cypher, run inside Relate.

Relate is an embedded engine with a full Cypher 25 / GQL pattern language but no algorithm library.
Two of Fabric7's questions need more than a pattern:

* the lowest-latency route between two stations (a weighted shortest path), and
* which stations a cut strands (reachability from the network's core).

Both are written here as rounds of ordinary Cypher. Each round is one statement that relaxes every
span leaving the current frontier and writes the working state (distance, predecessor, round) onto
the nodes it reached. The work runs inside a transaction that is rolled back at the end, so the
scratch properties never reach the store, other readers never see them, and nothing has to be
cleaned up. Relate's transactions are the algorithm's scratchpad.

Unweighted questions use Relate's GQL path selectors directly (`ANY SHORTEST`, `SHORTEST k`).
"""

from __future__ import annotations

import time
from typing import Any

from app.core.database import Session

MAX_ROUNDS = 256

SEED = """
MATCH (s:LandingStation {code: $src})
SET s.__d = 0.0, s.__r = 0
RETURN count(s) AS n
"""

# One Bellman-Ford round over the frontier. Spans are stored once per direction, so a directed
# pattern covers both. Filters are applied during the search, never after it: a span in the
# excluded trench (SRLG), without headroom, on a banned cable or into a banned station is simply
# never relaxed.
# Pruning: nothing is extended past the latency ceiling or past the best distance already found
# to the destination, which keeps the frontier small.
RELAX = """
OPTIONAL MATCH (t:LandingStation {code: $dst})
MATCH (a:LandingStation WHERE a.__r = $round)-[r:OPTICAL_SPAN]->(b:LandingStation)
WHERE r.srlg_id <> $excluded_srlg
  AND r.available_capacity_tbps >= $required_tbps
  AND NOT r.cable_id IN $banned_cables
  AND NOT b.code IN $banned_stations
WITH t, b, a.__d + r.latency_ms AS nd, r.span_id AS via, a.code AS prev
WHERE nd <= $ceiling_ms AND (t.__d IS NULL OR nd < t.__d) AND (b.__d IS NULL OR nd < b.__d - 1e-9)
WITH b, nd, via, prev ORDER BY nd
WITH b, collect({nd: nd, via: via, prev: prev})[0] AS best
SET b.__d = best.nd, b.__p = best.via, b.__a = best.prev, b.__r = $round + 1
RETURN count(b) AS improved
"""

TRACE_BACK = """
MATCH (n:LandingStation) WHERE n.__d IS NOT NULL AND n.__d <= $limit
RETURN n.code AS code, n.__d AS d, n.__p AS via, n.__a AS prev
"""

SPAN_DETAILS = """
UNWIND $span_ids AS sid
MATCH (a:LandingStation)-[r:OPTICAL_SPAN {span_id: sid}]->(b:LandingStation)
WHERE a.code IN $codes AND b.code IN $codes
RETURN sid AS span_id, a.code AS a, b.code AS b, r.cable_id AS cable, r.medium AS medium,
       r.latency_ms AS latency_ms, r.srlg_id AS srlg_id, r.status AS status,
       r.available_capacity_tbps AS available_capacity_tbps, r.length_km AS length_km
"""

CLEAR = """
MATCH (n:LandingStation) WHERE n.__d IS NOT NULL
REMOVE n.__d, n.__r, n.__p, n.__a
"""


def _grow(s: Session, src: str, dst: str | None, *, excluded_srlg: str | None, required_tbps: float,
          ceiling_ms: float, banned_cables: list[str] | tuple[str, ...],
          banned_stations: list[str] | tuple[str, ...] = ()) -> tuple[dict[str, dict], int, float]:
    """Run relaxation rounds from src. Returns {code: {d, via, prev}} for every station reached,
    the number of rounds and the engine time. Caller owns the transaction."""
    engine_ms = s.run(SEED, {"src": src}, track=False).engine_ms
    params = {"dst": dst or "", "excluded_srlg": excluded_srlg or "", "required_tbps": float(required_tbps),
              "ceiling_ms": float(ceiling_ms), "banned_cables": list(banned_cables),
              "banned_stations": list(banned_stations)}
    rounds = 0
    while rounds < MAX_ROUNDS:
        res = s.run(RELAX, {**params, "round": rounds}, track=False)
        engine_ms += res.engine_ms
        rounds += 1
        if not res.rows or res.rows[0]["improved"] == 0:
            break
    if dst:
        found = s.run("MATCH (t:LandingStation {code: $dst}) RETURN t.__d AS d", {"dst": dst}, track=False)
        engine_ms += found.engine_ms
        limit = found.rows[0]["d"] if found.rows and found.rows[0]["d"] is not None else None
        if limit is None:
            return {}, rounds, engine_ms
    else:
        limit = ceiling_ms
    back = s.run(TRACE_BACK, {"limit": limit + 1e-9}, track=False)
    engine_ms += back.engine_ms
    tree = {r["code"]: {"d": r["d"], "via": r["via"], "prev": r["prev"]} for r in back.rows}
    return tree, rounds, engine_ms


def _walk(tree: dict[str, dict], src: str, dst: str) -> tuple[list[str], list[dict]]:
    """Station codes and tree entries along the tree's path src -> dst ([] when dst was not reached)."""
    if dst not in tree or src == dst:
        return [], []
    node, steps = dst, []
    while node != src and node in tree and len(steps) <= MAX_ROUNDS:
        steps.append((node, tree[node]))
        node = tree[node]["prev"]
    if node != src:
        return [], []
    steps.reverse()
    return [src] + [code for code, _ in steps], [entry for _, entry in steps]


def _hops(s: Session, codes: list[str], chain: list[dict]) -> tuple[list[dict], float]:
    if not chain:
        return [], 0.0
    details = s.run(SPAN_DETAILS, {"span_ids": [c["via"] for c in chain], "codes": codes}, track=False)
    by_span = {(d["span_id"], d["a"], d["b"]): d for d in details.rows}
    hops = []
    for a, b, c in zip(codes, codes[1:], chain):
        d = by_span.get((c["via"], a, b))
        if d:
            hops.append({"from": a, "to": b, "cable": d["cable"], "span_id": d["span_id"], "medium": d["medium"],
                         "latency_ms": d["latency_ms"], "srlg_id": d["srlg_id"],
                         "available_capacity_tbps": d["available_capacity_tbps"], "length_km": d["length_km"]})
    return hops, details.engine_ms


def _in_scratch(s: Session, fn):
    """Run fn inside a rolled-back transaction, or inside the caller's one (then clear the scratch marks)."""
    nested = s.db.transaction_active()
    if not nested:
        s.begin()
    try:
        out = fn()
        if nested:
            s.run(CLEAR, track=False)
        return out
    finally:
        if not nested:
            s.rollback()


def latency_search(s: Session, src: str, dst: str, *, excluded_srlg: str | None = None,
                   required_tbps: float = 0.0, ceiling_ms: float = 1e9,
                   banned_cables: list[str] | tuple[str, ...] = (),
                   banned_stations: list[str] | tuple[str, ...] = (), label: str | None = None) -> dict[str, Any]:
    """Lowest-latency path src -> dst under the constraints, or path_found False."""
    t0 = time.perf_counter()

    def work():
        tree, rounds, engine_ms = _grow(s, src, dst, excluded_srlg=excluded_srlg, required_tbps=required_tbps,
                                        ceiling_ms=ceiling_ms, banned_cables=banned_cables,
                                        banned_stations=banned_stations)
        codes, chain = _walk(tree, src, dst)
        hops, ms = _hops(s, codes, chain)
        return codes, hops, (tree.get(dst) or {}).get("d"), rounds, engine_ms + ms

    codes, hops, dist, rounds, engine_ms = _in_scratch(s, work)
    path_found = dist is not None and len(hops) == len(codes) - 1 and len(hops) > 0
    from app.core.telemetry import telemetry

    if s._engine.name == "live":
        telemetry.record(label or f"latency search {src} -> {dst}: {rounds} Cypher rounds, rolled back",
                         engine_ms, len(hops), kind="weighted")
    return {
        "path_found": path_found,
        "hop_sequence": codes if path_found else [],
        "hops": hops if path_found else [],
        "cables_used": list(dict.fromkeys(h["cable"] for h in hops if h["cable"] != "backhaul")) if path_found else [],
        "total_latency_ms": round(dist, 4) if path_found else None,
        "rounds": rounds,
        "engine_ms": round(engine_ms, 4),
        "wall_ms": round((time.perf_counter() - t0) * 1000.0, 4),
    }


def latency_tree(s: Session, src: str, *, banned_cables: list[str] | tuple[str, ...] = (),
                 ceiling_ms: float = 1e9) -> dict[str, dict]:
    """Lowest latency from src to every station it reaches: {code: {d, via, prev}}."""
    return _in_scratch(s, lambda: _grow(s, src, None, excluded_srlg=None, required_tbps=0.0,
                                        ceiling_ms=ceiling_ms, banned_cables=banned_cables)[0])


def tree_path(s: Session, tree: dict[str, dict], src: str, dst: str) -> dict[str, Any] | None:
    """The route src -> dst in a latency tree, with span details."""
    codes, chain = _walk(tree, src, dst)
    if not codes:
        return {"hops": [src], "spans": [], "cables": [], "latency_ms": 0.0} if src == dst else None
    hops, _ = _hops(s, codes, chain)
    return {"hops": codes, "spans": [h["span_id"] for h in hops], "cables": [h["cable"] for h in hops],
            "latency_ms": tree[dst]["d"]}


def search_trace(result: dict[str, Any], label: str, params: dict[str, Any]) -> dict[str, Any]:
    """A Query-drawer record for one latency search (its relaxation statement and how often it ran)."""
    return {
        "label": label,
        "cypher": RELAX.strip(),
        "params": {**params, "rounds": result["rounds"]},
        "engine_ms": result["engine_ms"],
        "wall_ms": result["wall_ms"],
        "rows": len(result["hops"]),
        "stats": {"rounds": result["rounds"], "rolled_back": True},
    }


# --------------------------------------------------------------------------- reachability

MARK_CORE = """
MATCH (a:LandingStation WHERE a.__k = $round)-[:OPTICAL_SPAN]->(b:LandingStation)
WHERE b.__k IS NULL
SET b.__k = $round + 1
RETURN count(DISTINCT b) AS reached
"""


def reachable_from(s: Session, code: str) -> set[str]:
    """Ids of every station connected to `code` over live spans. Must run inside a transaction
    (the marks are scratch state); it removes them again before returning."""
    s.run("MATCH (n:LandingStation {code: $c}) SET n.__k = 0", {"c": code}, track=False)
    rounds = 0
    while rounds < MAX_ROUNDS * 4:
        res = s.run(MARK_CORE, {"round": rounds}, track=False)
        rounds += 1
        if not res.rows or res.rows[0]["reached"] == 0:
            break
    ids = {r["id"] for r in s.run("MATCH (n:LandingStation) WHERE n.__k IS NOT NULL RETURN n.id AS id",
                                  track=False).rows}
    s.run("MATCH (n:LandingStation) WHERE n.__k IS NOT NULL REMOVE n.__k", track=False)
    return ids


# An endpoint of a cut is stranded when no path of live spans leads back to the core. ANY SHORTEST
# stops at the first path it finds, so a connected endpoint costs one short search.
STRANDED = """
UNWIND $codes AS code
MATCH (e:LandingStation {code: code}), (core:LandingStation {code: $core})
OPTIONAL MATCH p = ANY SHORTEST (e)-[:OPTICAL_SPAN]->+(core)
WITH e, p WHERE p IS NULL
RETURN collect(e.code) AS stranded
"""
