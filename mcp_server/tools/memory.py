"""Incident memory: what the graph remembers about past outages, recalled three ways.

Every resolved incident is written into the store as an (:Incident) node linked to the cable that
failed and to the cables traffic moved onto. Relate then recalls it:

* by words: a full-text index over the one-line summaries (`recall_incident_memory`);
* by likeness: a vector index over an impact fingerprint, so a new cut finds the past outages that
  hurt the cluster the same way, even on a different cable (`find_similar_incidents`);
* by time: each incident carries Relate `DATETIME`s for the cut and the fix and a `DURATION` between
  them, so time-to-restore statistics are one aggregate (`restore_stats`).

The fingerprint is computed inside Relate with Cypher arithmetic, from the graph itself: where the
cable lands (the mean of its landing stations on the unit sphere), its capacity, its length, how many
stations it touches, how many GPUs it froze and whether gradient sync rode on it (an unknown length or
capacity, which TeleGeography gives as -1, counts as 0). Because it is a
query, old incidents are backfilled by the same statement that fingerprints new ones.
"""

from __future__ import annotations

from typing import Any

from app.core.database import run

DIMENSIONS = 8
SIMILAR_MIN = 0.95  # Relate scores cosine as (1 + cos) / 2: 0.5 is unrelated, 1.0 is the same profile
SIMILAR_POOL = 200  # nearest neighbours fetched before the same cable is filtered out

VECTOR_INDEX = (
    "CREATE VECTOR INDEX incident_fingerprint FOR (n:Incident) ON (n.fingerprint) "
    f"OPTIONS {{indexConfig: {{`vector.dimensions`: {DIMENSIONS}, `vector.similarity_function`: 'cosine'}}}}"
)

# The fingerprint, as Cypher over (c:CableSystem) and its landing stations. `{gpus}` and `{gradient}` are
# expressions: parameters for a live cut, stored properties for a remembered one.
_FINGERPRINT = """
MATCH (c)<-[:LANDS]-(s:LandingStation)
WITH {carry}c, {gpus} AS gpus, {gradient} AS gradient, count(s) AS landings,
     avg(cos(radians(s.lat)) * cos(radians(s.lon))) AS x,
     avg(cos(radians(s.lat)) * sin(radians(s.lon))) AS y,
     avg(sin(radians(s.lat))) AS z
WITH {carry}c, [1.5 * x, 1.5 * y, 1.5 * z,
     log10(1 + gpus) / 5.0,
     CASE WHEN gradient THEN 1.0 ELSE 0.0 END,
     CASE WHEN c.design_capacity_tbps > 0 THEN log10(1 + c.design_capacity_tbps) / 3.0 ELSE 0.0 END,
     CASE WHEN c.length_km > 0 THEN log10(1 + c.length_km) / 5.0 ELSE 0.0 END,
     CASE WHEN landings >= 10 THEN 1.0 ELSE landings / 10.0 END] AS fingerprint
"""

# Fingerprint and timestamp every incident that lacks them: new ones after each fix, old ones on start.
ENRICH = """
MATCH (i:Incident)-[:SEVERED]->(c:CableSystem)
WHERE i.fingerprint IS NULL OR i.time_to_restore IS NULL
""" + _FINGERPRINT.format(carry="i, ", gpus="coalesce(i.gpus_affected, i.gpus_restored, 0)",
                          gradient="coalesce(i.traffic_class, '') = 'GRADIENT_SYNC'") + """
SET i.fingerprint = fingerprint,
    i.cut_at = datetime({epochMillis: toInteger(i.started_at * 1000)}),
    i.fixed_at = datetime({epochMillis: toInteger(i.resolved_at * 1000)})
SET i.time_to_restore = duration.between(i.cut_at, i.fixed_at)
RETURN count(i) AS enriched
"""

SIMILAR = """
MATCH (c:CableSystem {id: $cable_id})
""" + _FINGERPRINT.format(carry="", gpus="$gpus", gradient="$gradient") + """
MATCH (i:Incident)
SEARCH i IN (VECTOR INDEX incident_fingerprint FOR fingerprint LIMIT $pool) SCORE AS score
MATCH (i)-[:SEVERED]->(cut:CableSystem)
WHERE cut.id <> $cable_id AND score >= $min_score
OPTIONAL MATCH (i)-[:REROUTED_VIA]->(v:CableSystem)
WITH cut, i, score, collect(v.name) AS via
ORDER BY score DESC
WITH cut, collect({incident: i.id, score: score, via: via, fixed_at: toString(i.fixed_at),
                   restore_ms: i.time_to_restore.milliseconds, agent_ms: i.agent_ms, agent: i.agent_mode,
                   gpus: i.gpus_restored})[0] AS best
RETURN cut.id AS cable_id, cut.name AS cable, best.incident AS incident, round(best.score, 4) AS similarity,
       best.via AS rerouted_via, best.restore_ms AS restore_ms, best.agent_ms AS agent_ms, best.fixed_at AS fixed_at,
       best.agent AS agent,
       best.gpus AS gpus_restored
ORDER BY similarity DESC
LIMIT $limit
"""

RECALL = """
MATCH (i:Incident)
SEARCH i IN (FULLTEXT INDEX incident_notes FOR $query LIMIT $limit) SCORE AS score
OPTIONAL MATCH (i)-[:SEVERED]->(cut:CableSystem)
OPTIONAL MATCH (i)-[:REROUTED_VIA]->(via:CableSystem)
WITH i, score, cut, collect(via.name) AS via
RETURN i.id AS incident, i.summary AS summary, cut.name AS cable, via AS rerouted_via,
       i.agent_mode AS agent, i.gpus_restored AS gpus_restored, i.resolved_at AS resolved_at,
       toString(i.fixed_at) AS fixed_at, i.time_to_restore.milliseconds AS restore_ms,
       round(score, 4) AS score
ORDER BY score DESC
"""

STATS = """
MATCH (i:Incident) WHERE i.time_to_restore IS NOT NULL
WITH i, i.time_to_restore.milliseconds AS ms
RETURN count(i) AS incidents,
       round(avg(ms)) AS mean_ms,
       round(percentileCont(ms, 0.5)) AS p50_ms,
       round(percentileCont(ms, 0.9)) AS p90_ms,
       toString(max(i.fixed_at)) AS last_fixed_at,
       count(DISTINCT [(i)-[:SEVERED]->(c) | c.id][0]) AS cables
"""


def enrich(session=None) -> int:
    """Fingerprint and timestamp incidents that lack them. Returns how many were updated."""
    res = session.run(ENRICH, track=False) if session is not None else run(ENRICH, kind="vector")
    return res.rows[0]["enriched"] if res.rows else 0


def recall_incident_memory(query: str, limit: int = 5) -> dict[str, Any]:
    res = run(RECALL, {"query": query, "limit": max(1, min(int(limit), 25))}, kind="search")
    return {"query": query, "incidents": res.rows, "cypher_trace": [res.trace("full_text_recall")],
            "engine_ms": round(res.engine_ms, 4), "wall_ms": round(res.wall_ms, 4)}


def find_similar_incidents(cable_id: str, gpus_affected: int = 0, gradient_sync: bool = False,
                           limit: int = 3) -> dict[str, Any]:
    res = run(SIMILAR, {"cable_id": cable_id, "gpus": max(0, int(gpus_affected)), "gradient": bool(gradient_sync),
                        "pool": SIMILAR_POOL, "min_score": SIMILAR_MIN, "limit": max(1, min(int(limit), 10))},
              read_only=True, kind="vector")
    return {"cable_id": cable_id, "precedents": res.rows, "cypher_trace": [res.trace("vector_precedents")],
            "engine_ms": round(res.engine_ms, 4), "wall_ms": round(res.wall_ms, 4)}


def restore_stats() -> dict[str, Any]:
    rows = run(STATS, read_only=True, kind="temporal").rows
    return rows[0] if rows and rows[0]["incidents"] else {"incidents": 0}
