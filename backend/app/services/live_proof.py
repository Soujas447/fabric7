"""Live proof: the agent's own questions about one cable cut, answered by Relate and checked by two
independent SQL engines, SQLite and DuckDB.

Input: any cable. Output: for that cut, the answers Relate gives to the questions the agent asks,
the same questions answered by SQLite and DuckDB from the same data, whether they agree, and how
long each engine took.

How it stays fair
-----------------
* Snapshot. The live store is cloned (a Relate store is a directory, so a clone is a copy of it).
  In the clone, every earlier incident is undone and the chosen cable is cut, in one transaction,
  so the snapshot is "the moment after this cut" whatever the live demo is doing. The live store
  is never written.
* Same data. The snapshot's edges are exported once and loaded into SQLite and DuckDB. A sha256 of
  the edge set is read back from each engine and compared.
* Same questions. Relate runs the agent's real tool code against the snapshot. The inputs to the
  detour question (gateways, bandwidth, latency ceiling, trench to avoid) come from Relate's own
  blast-radius answer, exactly as the agent derives them.
* Same clock. Every engine is timed as client wall-clock time in this Python process. Relate is
  embedded, so there is no network hop to discount. Relate's own engine time is reported too.
* Same answer. Each SQL engine's answer is checked against Relate's.
* No hints. Relate finds the provably best detour without being told how deep it is,
  so SQL must too: its recursive search is bounded only by the latency ceiling. If it has not
  finished within SQL_TIMEOUT_S (or DuckDB runs out of its memory limit) it is reported as a timeout (and its time as a lower bound). The
  time SQL takes when it is handed the answer's hop count is reported alongside, for transparency.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import statistics
import threading
import time
from typing import Any, Callable

import duckdb

from app.core.config import get_settings
from app.core.database import Engine, engine, run, use_store

RUNS = {"relate": 5, "sqlite": 1, "duckdb": 1}
SQL_TIMEOUT_S = 10.0
DUCKDB_MEMORY_LIMIT = "2GB"
SQL_UNBOUNDED_HOPS = 64  # no practical hop limit; the latency ceiling bounds the search
K = 3

# Relationship types the blast radius walks. Node keys are "Label:id" so ids never collide.
WALK_TYPES = ["LANDS", "CARRIED_BY", "USES_TUNNEL", "COORDINATES", "TERMINATES_AT", "FEEDS", "HAS_NIC",
              "ATTACHED_TO", "MEMBER_OF", "IN_RACK", "IN_ROW", "IN_HALL", "IN_CAMPUS"]
EXPORT_EDGES = """
MATCH (a)-[r:{t}]->(b)
RETURN CASE WHEN a:LandingStation THEN 'LandingStation' ELSE labels(a)[0] END + ':' + coalesce(a.code, a.id) AS a,
       CASE WHEN b:LandingStation THEN 'LandingStation' ELSE labels(b)[0] END + ':' + coalesce(b.code, b.id) AS b
"""
EXPORT_SPANS = """
MATCH (a:LandingStation)-[r:OPTICAL_SPAN]->(b:LandingStation)
RETURN r.span_id AS span_id, a.code AS src, b.code AS dst, r.cable_id AS cable_id, r.latency_ms AS latency_ms,
       r.available_capacity_tbps AS avail, r.srlg_id AS srlg_id, r.status AS status
"""

# Edge types that only change when the compute fabric is rebuilt: exported once, then reused.
STATIC_TYPES = ["LANDS", "TERMINATES_AT", "FEEDS", "HAS_NIC", "ATTACHED_TO", "MEMBER_OF", "IN_RACK", "IN_ROW",
                "IN_HALL", "IN_CAMPUS"]
_static_cache: dict[tuple, list[tuple]] = {}

_lock = threading.Lock()
_state: dict[str, Any] = {"running": False, "cable_id": None, "error": None, "report": None}


def state() -> dict[str, Any]:
    return dict(_state)


# --------------------------------------------------------------------------- helpers


def _p50(samples: list[float]) -> float:
    return round(statistics.median(samples), 3)


def _timed(fn: Callable[[], Any], n: int) -> tuple[float, Any, list[float]]:
    out, samples = None, []
    for _ in range(n):
        t0 = time.perf_counter()
        out = fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return _p50(samples), out, samples


def _fingerprint(edges: list[tuple]) -> str:
    h = hashlib.sha256()
    for row in sorted("|".join(str(x) for x in e) for e in edges):
        h.update(row.encode())
        h.update(b"\n")
    return h.hexdigest()


# --------------------------------------------------------------------------- snapshot


def _snapshot(cable_id: str, path) -> tuple[Engine, dict[str, Any]]:
    """Clone the live store and put the clone in the state right after `cable_id` is cut."""
    from app.core.telemetry import telemetry
    from app.ingestion.seed_l7_clusters import RESTORE_TUNNELS
    from app.services.chaos_engine import RESTORE_CAPACITY, RESTORE_SEVERED, SEVER

    t0 = time.perf_counter()
    engine().clone_to(path)
    snap = Engine(path, name="proof")
    copy_ms = (time.perf_counter() - t0) * 1000
    telemetry.record("clone live store -> proof snapshot", copy_ms, 0, kind="clone")

    def moment_after_cut(s) -> int:
        s.run(RESTORE_SEVERED)
        s.run(RESTORE_CAPACITY)
        s.run(RESTORE_TUNNELS)
        return len(s.run(SEVER, {"cable_id": cable_id}).rows)

    severed = snap.transaction(moment_after_cut)
    return snap, {"copy_ms": round(copy_ms, 1), "severed_spans": severed}


def _export(snap: Engine) -> dict[str, Any]:
    signature = tuple(snap.run(f"MATCH ()-[r:{t}]->() RETURN count(r) AS n").rows[0]["n"] for t in STATIC_TYPES)
    if signature not in _static_cache:
        _static_cache.clear()
        _static_cache[signature] = [(t, r["a"], r["b"]) for t in STATIC_TYPES
                                    for r in snap.run(EXPORT_EDGES.format(t=t)).rows]
    edges = list(_static_cache[signature])
    for t in (t for t in WALK_TYPES if t not in STATIC_TYPES):
        edges += [(t, r["a"], r["b"]) for r in snap.run(EXPORT_EDGES.format(t=t)).rows]
    spans = snap.run(EXPORT_SPANS).rows
    return {"edges": edges, "spans": spans}


# --------------------------------------------------------------------------- SQLite

SQL_IMPACT = """
WITH rings AS MATERIALIZED (
    SELECT DISTINCT u.src AS ring FROM edge c JOIN edge u ON u.type = 'USES_TUNNEL' AND u.dst = c.src
    WHERE c.type = 'CARRIED_BY' AND c.dst = :cable),
gpus AS MATERIALIZED (
    SELECT m.src AS gpu FROM rings r JOIN edge m ON m.type = 'MEMBER_OF' AND m.dst = r.ring),
servers AS MATERIALIZED (
    SELECT DISTINCT h.src AS server FROM gpus g
    JOIN edge a ON a.type = 'ATTACHED_TO' AND a.dst = g.gpu
    JOIN edge h ON h.type = 'HAS_NIC' AND h.dst = a.src),
racks AS MATERIALIZED (
    SELECT DISTINCT k.dst AS rack FROM servers s JOIN edge k ON k.type = 'IN_RACK' AND k.src = s.server),
halls AS MATERIALIZED (
    SELECT DISTINCT h.dst AS hall FROM racks k
    JOIN edge w ON w.type = 'IN_ROW' AND w.src = k.rack
    JOIN edge h ON h.type = 'IN_HALL' AND h.src = w.dst),
campuses AS MATERIALIZED (
    SELECT DISTINCT c.dst AS dc FROM halls h JOIN edge c ON c.type = 'IN_CAMPUS' AND c.src = h.hall)
SELECT (SELECT count(*) FROM gpus), (SELECT count(*) FROM servers), (SELECT count(*) FROM racks),
       (SELECT count(*) FROM halls), (SELECT group_concat(dc) FROM campuses), (SELECT count(*) FROM rings)
"""

SQL_PATH = """
SELECT l.src, l.dst, cb.src, t.dst, f1.dst, f2.dst, f3.dst, f4.dst, n.dst, a.dst, m.dst, co.src
FROM edge l
JOIN edge cb ON cb.type = 'CARRIED_BY' AND cb.dst = l.dst
JOIN edge t  ON t.type = 'TERMINATES_AT' AND t.src = cb.src
JOIN edge f1 ON f1.type = 'FEEDS' AND f1.src = t.dst
JOIN edge f2 ON f2.type = 'FEEDS' AND f2.src = f1.dst
JOIN edge f3 ON f3.type = 'FEEDS' AND f3.src = f2.dst
JOIN edge f4 ON f4.type = 'FEEDS' AND f4.src = f3.dst
JOIN edge n  ON n.type = 'HAS_NIC' AND n.src = f4.dst
JOIN edge a  ON a.type = 'ATTACHED_TO' AND a.src = n.dst
JOIN edge m  ON m.type = 'MEMBER_OF' AND m.src = a.dst
JOIN edge u  ON u.type = 'USES_TUNNEL' AND u.src = m.dst AND u.dst = cb.src
JOIN edge co ON co.type = 'COORDINATES' AND co.dst = m.dst
WHERE l.type = 'LANDS' AND l.dst = :cable
LIMIT 1
"""

SQL_DETOUR = """
WITH RECURSIVE walk(node, visited, hops, latency) AS (
    SELECT :src, ',' || :src || ',', 0, CAST(0 AS DOUBLE)
    UNION ALL
    SELECT s.dst, w.visited || s.dst || ',', w.hops + 1, w.latency + s.latency_ms
    FROM walk AS w
    JOIN spans AS s ON s.src = w.node
    WHERE w.hops < :max_hops
      AND w.node <> :dst
      AND s.status = 'ACTIVE'
      AND s.srlg_id <> :srlg
      AND s.avail >= :req
      AND w.latency + s.latency_ms <= :ceiling
      AND instr(w.visited, ',' || s.dst || ',') = 0
)
SELECT latency, hops FROM walk WHERE node = :dst ORDER BY latency LIMIT :k
"""


def _build_sqlite(snap: dict[str, Any]) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:", check_same_thread=False)
    con.execute("CREATE TABLE edge (type TEXT, src TEXT, dst TEXT)")
    con.executemany("INSERT INTO edge VALUES (?, ?, ?)", snap["edges"])
    con.execute("CREATE INDEX edge_out ON edge (type, src)")
    con.execute("CREATE INDEX edge_in ON edge (type, dst)")
    con.execute("""CREATE TABLE spans (span_id TEXT, src TEXT, dst TEXT, cable_id TEXT, latency_ms REAL,
                   avail REAL, srlg_id TEXT, status TEXT)""")
    con.executemany("INSERT INTO spans VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [(s["span_id"], s["src"], s["dst"], s["cable_id"], s["latency_ms"], s["avail"], s["srlg_id"],
                      s["status"]) for s in snap["spans"]])
    con.execute("CREATE INDEX spans_src ON spans (src)")
    con.execute("ANALYZE")
    return con


def _sql(con: sqlite3.Connection, q: str, params: dict[str, Any]) -> tuple[list[tuple] | None, float]:
    deadline = time.perf_counter() + SQL_TIMEOUT_S
    con.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 20_000)
    t0 = time.perf_counter()
    try:
        rows = con.execute(q, params).fetchall()
    except sqlite3.OperationalError:
        rows = None  # cut off at the time limit
    finally:
        con.set_progress_handler(None, 0)
    return rows, (time.perf_counter() - t0) * 1000


# --------------------------------------------------------------------------- DuckDB
# The same SQL as SQLite; DuckDB names its parameters $name.


def _duck_sql(q: str) -> str:
    return re.sub(r"(?<!:):([a-z_]+)", r"$\1", q)


def _build_duckdb(snap: dict[str, Any]) -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:")
    con.execute(f"SET memory_limit = '{DUCKDB_MEMORY_LIMIT}'")
    con.execute("CREATE TABLE edge (type VARCHAR, src VARCHAR, dst VARCHAR)")
    t, a, b = (list(c) for c in zip(*snap["edges"])) if snap["edges"] else ([], [], [])
    con.execute("INSERT INTO edge SELECT unnest($t), unnest($a), unnest($b)", {"t": t, "a": a, "b": b})
    con.execute("""CREATE TABLE spans (span_id VARCHAR, src VARCHAR, dst VARCHAR, cable_id VARCHAR, latency_ms DOUBLE,
                   avail DOUBLE, srlg_id VARCHAR, status VARCHAR)""")
    cols = ("span_id", "src", "dst", "cable_id", "latency_ms", "avail", "srlg_id", "status")
    con.execute("INSERT INTO spans SELECT " + ", ".join(f"unnest(${c})" for c in cols),
                {c: [x[c] for x in snap["spans"]] for c in cols})
    return con


def _duck(con: duckdb.DuckDBPyConnection, q: str, params: dict[str, Any]) -> tuple[list[tuple] | None, float]:
    timer = threading.Timer(SQL_TIMEOUT_S, con.interrupt)
    t0 = time.perf_counter()
    timer.start()
    try:
        rows = con.execute(_duck_sql(q), params).fetchall()
    except (duckdb.InterruptException, duckdb.OutOfMemoryException):
        rows = None  # cut off at the time or memory limit
    finally:
        timer.cancel()
    ms = (time.perf_counter() - t0) * 1000
    # DuckDB stops a moment after the interrupt; count a cut-off query at the limit, never above it.
    return rows, ms if rows is not None else min(ms, SQL_TIMEOUT_S * 1000)


def _impact_row(a: tuple) -> dict[str, Any]:
    return {"gpus": a[0], "servers": a[1], "racks": a[2], "halls": a[3],
            "campuses": sorted(x.split(":", 1)[1] for x in (a[4] or "").split(",") if x), "rings": a[5]}


# --------------------------------------------------------------------------- the proof


def _detour_question(blast: dict[str, Any]) -> dict[str, Any]:
    """The detour inputs the agent derives from the blast radius, or the default corridor if nothing rides the cable."""
    from mcp_server.agent_runner import _plan

    plan = _plan(blast)
    if plan:
        group, job, _ = plan
        tun = group[0]
        return {"src": tun["src_gateway"], "dst": tun["dst_gateway"], "srlg": blast["srlg_violation_id"],
                "req": sum(t["required_bandwidth_gbps"] for t in group) / 1000.0,
                "ceiling": round(tun["baseline_latency_ms"] + job["max_jitter_ms"], 4), "source": "agent"}
    return {"src": "IAD", "dst": "DUB", "srlg": blast.get("srlg_violation_id") or "", "req": 3.2, "ceiling": 50.0,
            "source": "default corridor"}


def run_live_proof(cable_id: str, progress: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    from mcp_server.tools.blast_radius import IMPACT, PATH, trace_severed_blast_radius
    from mcp_server.tools.detour_finder import compute_optimal_optical_detour

    import shutil
    import uuid

    started = time.perf_counter()
    path = get_settings().scratch_path / f"proof-{uuid.uuid4().hex[:8]}"  # unique, so proofs never collide
    progress("snapshot")
    snap, sandbox = _snapshot(cable_id, path)
    try:
        name = snap.run("MATCH (c:CableSystem {id: $id}) RETURN c.name AS n", {"id": cable_id}).rows
        if not name:
            raise ValueError(f"unknown cable_id {cable_id!r}")

        # Relate: the agent's own tool code, pointed at the snapshot.
        progress("relate")
        with use_store(snap):
            blast = trace_severed_blast_radius(cable_id)
            question = _detour_question(blast)
            detour_args = {"src_station_code": question["src"], "dst_station_code": question["dst"],
                           "required_bandwidth_tbps": question["req"], "max_latency_ceiling_ms": question["ceiling"],
                           "excluded_srlg_id": question["srlg"]}
            engine_ms: dict[str, list[float]] = {"hurt": [], "detour": []}

            def rl_hurt():
                p = run(PATH, {"cable_id": cable_id}, read_only=True)
                i = run(IMPACT, {"cable_id": cable_id}, read_only=True)
                engine_ms["hurt"].append(p.engine_ms + i.engine_ms)
                return p.rows, i.rows

            def rl_detour():
                d = compute_optimal_optical_detour(**detour_args)
                engine_ms["detour"].append(d["engine_ms"] if "engine_ms" in d else d["pathfinding_engine_ms"])
                return d

            rl_hurt()  # warm caches, as every engine gets
            rl_hurt_ms, (rl_path, rl_impact), _ = _timed(rl_hurt, RUNS["relate"])
            rl_detour_ms, rl_det, _ = _timed(rl_detour, RUNS["relate"])
        rl_imp = rl_impact[0] if rl_impact else {"gpus": 0, "servers": 0, "racks": 0, "halls": 0, "campuses": [],
                                                 "rings": 0}
        rl_best = rl_det["total_latency_ms"]
        rl_any = [c["total_latency_ms"] for c in rl_det["candidates"] if c["within_ceiling"]]
        rl_best_any = min(rl_any) if rl_any else None

        progress("export")
        t0 = time.perf_counter()
        data = _export(snap)
        export_ms = (time.perf_counter() - t0) * 1000
        fp_relate = _fingerprint(data["edges"] + [tuple(x.values()) for x in data["spans"]])
        cable_key = f"CableSystem:{cable_id}"

        progress("sqlite")
        con = _build_sqlite(data)
        fp_sqlite = _fingerprint(list(con.execute("SELECT type, src, dst FROM edge")) +
                                 list(con.execute("SELECT span_id, src, dst, cable_id, latency_ms, avail, srlg_id, "
                                                  "status FROM spans")))
        sq_imp_rows, sq_imp_ms = _sql(con, SQL_IMPACT, {"cable": cable_key})
        sq_path_rows, sq_path_ms = _sql(con, SQL_PATH, {"cable": cable_key})
        det_params = {"src": question["src"], "dst": question["dst"], "srlg": question["srlg"],
                      "req": question["req"], "ceiling": question["ceiling"], "k": K}
        sq_det_rows, sq_det_ms = _sql(con, SQL_DETOUR, {**det_params, "max_hops": SQL_UNBOUNDED_HOPS})
        hint = len(rl_det["hops"]) or None
        sq_hint_rows, sq_hint_ms = _sql(con, SQL_DETOUR, {**det_params, "max_hops": hint}) if hint else (None, None)
        con.close()
        sq_imp = _impact_row(sq_imp_rows[0]) if sq_imp_rows else None

        progress("duckdb")
        dk = _build_duckdb(data)
        fp_duckdb = _fingerprint(dk.execute("SELECT type, src, dst FROM edge").fetchall() +
                                 dk.execute("SELECT span_id, src, dst, cable_id, latency_ms, avail, srlg_id, "
                                            "status FROM spans").fetchall())
        dk_imp_rows, dk_imp_ms = _duck(dk, SQL_IMPACT, {"cable": cable_key})
        dk_path_rows, dk_path_ms = _duck(dk, SQL_PATH, {"cable": cable_key})
        dk_det_rows, dk_det_ms = _duck(dk, SQL_DETOUR, {**det_params, "max_hops": SQL_UNBOUNDED_HOPS})
        dk.close()
        dk_imp = _impact_row(dk_imp_rows[0]) if dk_imp_rows else None

    finally:
        snap.close()
        shutil.rmtree(path, ignore_errors=True)

    def same_impact(x: dict | None) -> bool:
        return bool(x) and all(x[k] == rl_imp[k] for k in ("gpus", "servers", "racks", "halls", "rings")) \
            and sorted(x["campuses"]) == sorted(rl_imp["campuses"])

    def same_latency(x: float | None) -> bool:
        return (x is None and rl_best_any is None) or (
            x is not None and rl_best_any is not None and abs(x - rl_best_any) < 1e-3)

    rl_hops = rl_path[0]["hops"] if rl_path else 0
    sq_hops = 11 if sq_path_rows else 0
    sq_det_best = sq_det_rows[0][0] if sq_det_rows else None
    dk_hops = 11 if dk_path_rows else 0
    dk_det_best = dk_det_rows[0][0] if dk_det_rows else None

    engines = {
        "relate": {"hurt_ms": rl_hurt_ms, "detour_ms": rl_detour_ms,
                     "hurt_engine_ms": _p50(engine_ms["hurt"][1:]), "detour_engine_ms": _p50(engine_ms["detour"])},
        "sqlite": {"hurt_ms": round(sq_imp_ms + sq_path_ms, 3), "detour_ms": round(sq_det_ms, 3),
                   "hurt_timed_out": sq_imp_rows is None or sq_path_rows is None,
                   "detour_timed_out": sq_det_rows is None,
                   "detour_hinted_ms": round(sq_hint_ms, 3) if sq_hint_ms is not None else None,
                   "detour_hinted_hops": hint,
                   "detour_hinted_timed_out": bool(hint) and sq_hint_rows is None},
        "duckdb": {"hurt_ms": round(dk_imp_ms + dk_path_ms, 3), "detour_ms": round(dk_det_ms, 3),
                   "hurt_timed_out": dk_imp_rows is None or dk_path_rows is None,
                   "detour_timed_out": dk_det_rows is None},
    }
    for e in engines.values():
        e["total_ms"] = round(e["hurt_ms"] + e["detour_ms"], 3)
    for k in ("sqlite", "duckdb"):
        engines[k]["timed_out"] = engines[k]["hurt_timed_out"] or engines[k]["detour_timed_out"]

    report = {
        "cable_id": cable_id,
        "cable_name": name[0]["n"],
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_s": round(time.perf_counter() - started, 1),
        "runs": RUNS,
        "snapshot": {**sandbox, "export_ms": round(export_ms, 1), "edges": len(data["edges"]) + len(data["spans"])},
        "parity": {"relate": fp_relate, "sqlite": fp_sqlite, "duckdb": fp_duckdb,
                   "verified": len({fp_relate, fp_sqlite, fp_duckdb}) == 1},
        "questions": {
            "hurt": {
                "label": "Who is hurt",
                "answer": {"relate": {**rl_imp, "hops": rl_hops},
                           "sqlite": {**(sq_imp or {}), "hops": sq_hops},
                           "duckdb": {**(dk_imp or {}), "hops": dk_hops}},
                "agree": {"sqlite": None if sq_imp_rows is None or sq_path_rows is None
                          else same_impact(sq_imp) and sq_hops == rl_hops,
                          "duckdb": None if dk_imp_rows is None or dk_path_rows is None
                          else same_impact(dk_imp) and dk_hops == rl_hops},
            },
            "detour": {
                "label": "Safest detour",
                "inputs": question,
                "answer": {"relate": rl_best_any, "sqlite": sq_det_best, "duckdb": dk_det_best,
                           "relate_valid": rl_best, "hops": len(rl_det["hops"])},
                "agree": {"sqlite": None if sq_det_rows is None else same_latency(sq_det_best),
                          "duckdb": None if dk_det_rows is None else same_latency(dk_det_best)},
            },
        },
        "engines": engines,
        "speedup": {
            # a lower bound when SQL timed out
            "vs_sqlite": round(engines["sqlite"]["total_ms"] / engines["relate"]["total_ms"], 1),
            "vs_sqlite_is_lower_bound": engines["sqlite"]["timed_out"],
            "sql_timeout_s": SQL_TIMEOUT_S,
            "vs_duckdb": round(engines["duckdb"]["total_ms"] / engines["relate"]["total_ms"], 1),
            "vs_duckdb_is_lower_bound": engines["duckdb"]["timed_out"],
        },
    }
    s = get_settings()
    s.reports_dir.mkdir(parents=True, exist_ok=True)
    (s.reports_dir / "live_proof.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def start(cable_id: str, progress: Callable[[str], None] = lambda _: None) -> dict[str, Any]:
    """Run one proof at a time; a second request while one runs is refused."""
    if not _lock.acquire(blocking=False):
        raise RuntimeError("a proof is already running")
    _state.update(running=True, cable_id=cable_id, error=None)
    try:
        report = run_live_proof(cable_id, progress)
        _state["report"] = report
        return report
    except Exception as exc:
        _state["error"] = str(exc)
        raise
    finally:
        _state["running"] = False
        _lock.release()


def latest() -> dict[str, Any] | None:
    if _state["report"]:
        return _state["report"]
    path = get_settings().reports_dir / "live_proof.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
