"""Ask the graph: a plain-English question -> grounded, checked Cypher -> the Relate store.

The pipeline, every step of it on Relate:

1. Ground. The question's words are run through Relate's full-text indexes over station, country and
   cable names (SEARCH ... FULLTEXT INDEX), so the model is told which nodes the question is about
   ("Virginia Beach" is station VAB) instead of guessing names.
2. Write. The model (Gemini or Claude) writes one Cypher statement against the schema below, plus the
   exact property list Relate reports for itself (CALL db.schema.nodeTypeProperties / relTypeProperties),
   so the prompt can never drift from what is really in the store.
3. Check. Relate plans the statement with EXPLAIN without running it. The plan reports the statement's
   type: anything but a pure read ('r') is refused, so a model can never change the store. A statement
   that fails to plan goes back to the model once, with Relate's own error message, for a repair.
4. Run. The checked statement runs; results are capped, and the station codes and cable ids found in
   them are returned so the UI can light them up on the globe.

Without a model key, the example questions (and the eval's questions) still run: each has a hand-written
reference statement, which goes through the same EXPLAIN check and is labelled as such, never as model output.
"""

from __future__ import annotations

import re
import time
from typing import Any

from app.core.config import get_settings
from app.core.database import run
from app.core.llm import complete
from app.core.telemetry import telemetry

SCHEMA = """
One Relate graph (embedded Cypher 25 / GQL database).

Nodes
(:LandingStation {id, code, name, lat, lon, location (a WGS-84 point), country (ISO-2), country_name, kind})
   kind is 'LANDING_STATION' or 'DC_GATEWAY'. Gateways: code 'IAD' (Ashburn, US) and 'DUB' (Dublin).
   Gateways also carry the label :DataCenter.
(:CableSystem {id, name, design_capacity_tbps, capacity_model, length_km, ready_for_service, owners,
               scan_risk, scan_rank, scan_isolated_stations, scan_isolated_countries (list),
               scan_gpus_at_risk, scan_latency_delta_ms, scan_capacity_loss_tbps})
   ready_for_service is an integer year (e.g. 2020); owners is one comma-separated string.
   The scan_* properties come from the planet-wide failure scan (higher scan_risk = more dangerous):
   scan_isolated_stations = landing stations that fall off the subsea network if this cable fails (in
   scan_isolated_countries); scan_gpus_at_risk = GPUs whose gradient sync would freeze.
(:TrainingJob {id, name, model_params, gpu_count, sync_interval_ms, max_jitter_ms, priority})
(:NCCL_Ring {id, ring_index, bucket_size_mb, timeout_threshold_ms})
(:LogicalTunnel {id, src_dc, dst_dc, src_gateway, dst_gateway, required_bandwidth_gbps, traffic_class,
                 state, baseline_latency_ms, current_latency_ms, route_codes (list)})
(:ResilienceScan {id, scenarios, duration_ms, baseline_capacity_tbps})
Compute fabric (both campuses, campus property 'IAD' or 'DUB'):
(:BorderRouter {id, campus}) (:SuperSpine {id, campus}) (:Spine {id, campus}) (:Leaf {id, campus})
(:Server {id, campus, model}) (:NIC {id, campus, model}) (:GPU {id, campus, model, slot})
(:Rack {id, campus}) (:Row {id, campus}) (:DataHall {id, campus})
(:Incident {id, kind, summary, started_at, resolved_at (epoch seconds), restored, stall_seconds, loss_usd, agent_mode,
            agent_ms, graph_engine_ms, traffic_class, gpus_restored, gpus_affected, latency_delta_ms, job_ids (list),
            cut_at, fixed_at (DATETIME), time_to_restore (DURATION), fingerprint (8-dim vector)})
   Incident memory: every past outage Fabric7 resolved. Time to restore in ms: i.time_to_restore.milliseconds.

Relationships
(:LandingStation)-[:OPTICAL_SPAN {span_id, cable_id, medium ('SUBSEA'|'BACKHAUL'), length_km, latency_ms,
                                   max_capacity_tbps, available_capacity_tbps, srlg_id, status}]->(:LandingStation)
   Each physical span exists once per direction. cable_id = CableSystem.id ('backhaul' for overland links).
(:LandingStation)-[:SEVERED_SPAN {...same properties}]->(:LandingStation)   spans currently cut
(:LandingStation)-[:LANDS]->(:CableSystem)     a cable lands at this station (use this to go from stations to cables)
(:TrainingJob)-[:COORDINATES]->(:NCCL_Ring)
(:NCCL_Ring)-[:USES_TUNNEL]->(:LogicalTunnel)
(:LogicalTunnel)-[:CARRIED_BY]->(:CableSystem)
(:ResilienceScan)-[:RANKED {rank, risk}]->(:CableSystem)
(:LogicalTunnel)-[:TERMINATES_AT]->(:BorderRouter)-[:FEEDS]->(:SuperSpine)-[:FEEDS]->(:Spine)-[:FEEDS]->(:Leaf)
   -[:FEEDS]->(:Server)-[:HAS_NIC]->(:NIC)-[:ATTACHED_TO]->(:GPU)-[:MEMBER_OF]->(:NCCL_Ring)
(:Server)-[:IN_RACK]->(:Rack)-[:IN_ROW]->(:Row)-[:IN_HALL]->(:DataHall)-[:IN_CAMPUS]->(:LandingStation)  campus gateway IAD / DUB
(:Incident)-[:SEVERED]->(:CableSystem)        the cable that failed
(:Incident)-[:REROUTED_VIA]->(:CableSystem)   the subsea cable(s) the traffic moved onto

Useful Relate syntax
- Shortest hop path:  MATCH p = ANY SHORTEST (a:LandingStation {code: 'IAD'})-[:OPTICAL_SPAN]->+(b:LandingStation {code: 'DUB'})
- Distance in metres: point.distance(a.location, b.location)
- Full-text search:   MATCH (c:CableSystem) SEARCH c IN (FULLTEXT INDEX cable_names FOR 'marea' LIMIT 5) SCORE AS score
  (indexes: station_names over LandingStation name/country_name/code, cable_names over CableSystem name/owners,
   incident_notes over Incident summary)
- Similar incidents:  MATCH (i:Incident) SEARCH i IN (VECTOR INDEX incident_fingerprint FOR other.fingerprint LIMIT 5) SCORE AS score
- Durations:          duration.between(a, b), avg(i.time_to_restore), percentileCont(i.time_to_restore.milliseconds, 0.9)
"""

INSTRUCTIONS = """You translate questions about a subsea-cable and AI-training graph into ONE read-only
Cypher statement for Relate (Cypher 25, GQL path patterns). Rules:
- Output only the Cypher statement. No prose, no markdown fences.
- Read-only: MATCH / OPTIONAL MATCH / WHERE / WITH / UNWIND / RETURN / ORDER BY / LIMIT / SEARCH only.
- Always end with LIMIT 25 or less.
- Return human-readable columns (names, codes, numbers) with clear aliases.
- Use the grounded entities given with the question: they are the exact nodes the question names. Match them
  by key, never by name: stations by code ({code: 'VAB'}), cables by id ({id: 'dunant'}). Stored names are
  long (e.g. 'Virginia Beach, VA, United States'), so {name: 'Virginia Beach'} matches nothing.
- To find cables at a station use (s:LandingStation)-[:LANDS]->(c:CableSystem). Prefer pure traversals such as
  (s)-[:LANDS]->(c)<-[:CARRIED_BY]-(t)<-[:USES_TUNNEL]-(r)<-[:COORDINATES]-(j) over property joins.
- Country names are in country_name (e.g. 'United States', 'Ireland').
- For case-insensitive name matching use toLower(c.name) CONTAINS 'marea'.
"""

GROUND_STATIONS = """
MATCH (s:LandingStation)
SEARCH s IN (FULLTEXT INDEX station_names FOR $q LIMIT 6) SCORE AS score
RETURN s.code AS code, s.name AS name, score
"""
GROUND_CABLES = """
MATCH (c:CableSystem)
SEARCH c IN (FULLTEXT INDEX cable_names FOR $q LIMIT 4) SCORE AS score
RETURN c.id AS id, c.name AS name, score
"""
STOP = {"which", "what", "where", "when", "how", "many", "much", "the", "and", "for", "with", "from", "that", "this",
        "are", "is", "does", "do", "land", "lands", "landing", "cable", "cables", "station", "stations", "show", "list",
        "most", "into", "through", "between", "if", "fails", "fail", "would", "will", "any", "all", "near", "of",
        "to", "in", "at", "on", "by", "a", "an", "me", "there", "their", "its", "who", "graph", "gpu", "gpus"}


def ground(question: str) -> dict[str, Any]:
    """Nodes the question names, found with Relate's full-text indexes (strong matches only)."""
    words = [w for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9\-]+", question) if w.lower() not in STOP]
    if not words:
        return {"stations": [], "cables": [], "engine_ms": 0.0}
    q = " ".join(words)
    st = run(GROUND_STATIONS, {"q": q}, kind="search")
    cb = run(GROUND_CABLES, {"q": q}, kind="search")

    def strong(rows: list[dict]) -> list[dict]:
        top = max((r["score"] for r in rows), default=0.0)
        return [{k: v for k, v in r.items() if k != "score"} for r in rows if r["score"] >= 0.6 * top][:3]

    return {"stations": strong(st.rows), "cables": strong(cb.rows), "engine_ms": st.engine_ms + cb.engine_ms}


class Refused(ValueError):
    pass


def check(cypher: str) -> dict[str, Any]:
    """Plan the statement with EXPLAIN. Raises Refused for anything that is not a pure read."""
    plan = run(f"EXPLAIN {cypher}", track=False)
    if plan.query_type != "r":
        raise Refused(f"refused: Relate planned this as a '{plan.query_type}' statement, and Ask only reads")
    return {"query_type": plan.query_type, "engine_ms": plan.engine_ms}


def _clean(cypher: str) -> str:
    cypher = cypher.strip()
    cypher = re.sub(r"^```(?:cypher)?\s*|\s*```$", "", cypher, flags=re.I).strip()
    cypher = cypher.rstrip(";").strip()
    if not re.search(r"\bLIMIT\s+\d+\s*$", cypher, re.I):
        cypher += "\nLIMIT 25"
    return cypher


def _jsonable(v: Any) -> Any:
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return str(v)


_LIVE_SCHEMA_TTL_S = 60.0
_live_schema: dict[str, Any] = {"at": 0.0, "text": ""}


def live_schema() -> str:
    """Every label and relationship type with its properties and types, as Relate itself reports them."""
    now = time.monotonic()
    if _live_schema["text"] and now - _live_schema["at"] < _LIVE_SCHEMA_TTL_S:
        return _live_schema["text"]
    props: dict[str, list[str]] = {}

    def add(key: str, row: dict[str, Any]) -> None:
        props.setdefault(key, [])
        if row.get("propertyName"):
            kind = "/".join(t.replace(" NOT NULL", "") for t in row.get("propertyTypes") or [])
            props[key].append(f"{row['propertyName']} {kind}".strip())

    for r in run("CALL db.schema.nodeTypeProperties()", track=False).rows:
        add(r["nodeType"], r)
    for r in run("CALL db.schema.relTypeProperties()", track=False).rows:
        add(r["relType"], r)
    lines = [f"{k}  {', '.join(sorted(v)) or '(no properties)'}" for k, v in sorted(props.items())]
    text = ("Live property schema, read from Relate itself (CALL db.schema.nodeTypeProperties() and "
            "db.schema.relTypeProperties()). Use exactly these names:\n" + "\n".join(lines))
    _live_schema.update(at=now, text=text)
    return text


def _write(question: str, grounding: dict[str, Any], repair: tuple[str, str] | None = None) -> str:
    try:
        live = live_schema()
    except Exception:  # the hand-written schema alone still works
        live = ""
    entities = []
    for st in grounding["stations"]:
        entities.append(f"station {{code: '{st['code']}'}} = {st['name']}")
    for c in grounding["cables"]:
        entities.append(f"cable {{id: '{c['id']}'}} = {c['name']}")
    prompt = f"{SCHEMA}\n{live}\n\nGrounded entities: {'; '.join(entities) or 'none found'}\n\nQuestion: {question}"
    if repair:
        prompt += (f"\n\nYour previous statement:\n{repair[0]}\nRelate rejected it with:\n{repair[1]}\n"
                   "Write a corrected statement.")
    return _clean(complete(INSTRUCTIONS, prompt))


# Hand-written Cypher for the Ask screen's example questions, so they work without a model key.
EXAMPLES = {
    "Which training jobs depend on cables landing at Virginia Beach?": """
        MATCH (s:LandingStation {code: 'VAB'})-[:LANDS]->(c:CableSystem)<-[:CARRIED_BY]-(:LogicalTunnel)
              <-[:USES_TUNNEL]-(:NCCL_Ring)<-[:COORDINATES]-(j:TrainingJob)
        RETURN DISTINCT j.id AS job_id, j.name AS job_name, j.gpu_count AS gpus, c.name AS cable_name
        ORDER BY job_id, cable_name LIMIT 25""",
    "Which five landing stations are closest to Virginia Beach, in km?": """
        MATCH (v:LandingStation {code: 'VAB'}), (s:LandingStation)
        WHERE s <> v AND s.kind = 'LANDING_STATION'
        WITH s, point.distance(v.location, s.location) / 1000.0 AS km ORDER BY km LIMIT 5
        RETURN s.code AS code, s.name AS name, round(km) AS km""",
    "Which past incidents mention Dunant, and which cables took the traffic?": """
        MATCH (i:Incident) SEARCH i IN (FULLTEXT INDEX incident_notes FOR 'dunant' LIMIT 25) SCORE AS score
        OPTIONAL MATCH (i)-[:REROUTED_VIA]->(c:CableSystem)
        RETURN i.id AS incident, i.summary AS summary, collect(DISTINCT c.name) AS rerouted_via, score
        ORDER BY score DESC LIMIT 25""",
}


def reference_cypher(question: str) -> str | None:
    """The hand-written statement for a known question (the screen's examples, then the eval's), if any."""
    q = question.strip()
    if q in EXAMPLES:
        return EXAMPLES[q]
    from app.services.ask_eval import CASES

    return next((c.gold for c in CASES if c.question == q), None)


def ask(question: str, *, reference: str | None = None) -> dict[str, Any]:
    """With `reference`, that hand-written statement is used instead of asking a model."""
    s = get_settings()
    t0 = time.perf_counter()
    grounding = ground(question)
    cypher = _clean(reference) if reference else _write(question, grounding)
    repaired = False
    try:
        checked = check(cypher)
    except Refused as exc:
        return {"question": question, "cypher": cypher, "error": str(exc), "grounding": grounding,
                "llm_ms": round((time.perf_counter() - t0) * 1000, 1)}
    except Exception as exc:  # did not plan: one repair round with Relate's own message
        if reference:
            return {"question": question, "cypher": cypher, "error": str(exc), "grounding": grounding}
        cypher = _write(question, grounding, repair=(cypher, str(exc)))
        repaired = True
        try:
            checked = check(cypher)
        except Exception as exc2:
            return {"question": question, "cypher": cypher, "error": str(exc2), "grounding": grounding,
                    "repaired": True, "llm_ms": round((time.perf_counter() - t0) * 1000, 1)}
    llm_ms = (time.perf_counter() - t0) * 1000
    try:
        res = run(cypher, track=False)
    except Exception as exc:
        telemetry.record(cypher, 0.0, 0, kind="text2cypher")
        return {"question": question, "cypher": cypher, "error": str(exc), "llm_ms": round(llm_ms, 1)}
    telemetry.record(cypher, res.engine_ms, len(res.rows), kind="text2cypher")

    rows = [{k: _jsonable(v) for k, v in r.items()} for r in res.rows[:25]]
    st_rows = run("MATCH (s:LandingStation) RETURN s.code AS code, s.name AS name", track=False).rows
    stations = {r["code"] for r in st_rows}
    station_names = {r["name"]: r["code"] for r in st_rows}
    cb_rows = run("MATCH (c:CableSystem) RETURN c.id AS id, c.name AS name", track=False).rows
    cables = {r["id"] for r in cb_rows}
    names = {r["name"]: r["id"] for r in cb_rows}
    hit_stations: set[str] = set()
    hit_cables: set[str] = set()

    def scan(v: Any) -> None:
        if isinstance(v, str):
            if v in stations:
                hit_stations.add(v)
            if v in station_names:
                hit_stations.add(station_names[v])
            if v in cables:
                hit_cables.add(v)
            if v in names:
                hit_cables.add(names[v])
        elif isinstance(v, list):
            for x in v:
                scan(x)
        elif isinstance(v, dict):
            for x in v.values():
                scan(x)

    for r in rows:
        scan(r)
    return {
        "question": question,
        "cypher": cypher,
        "columns": list(rows[0].keys()) if rows else [],
        "rows": rows,
        "row_count": len(res.rows),
        "engine_ms": round(res.engine_ms, 3),
        "llm_ms": round(llm_ms, 1),
        "model": "reference query (no model key)" if reference else s.model_name,
        "reference": bool(reference),
        "grounding": grounding,
        "checked": {**checked, "repaired": repaired},
        "schema_types": len(_live_schema["text"].splitlines()) - 1 if _live_schema["text"] else 0,
        "highlight": {"stations": sorted(hit_stations), "cables": sorted(hit_cables)},
    }
