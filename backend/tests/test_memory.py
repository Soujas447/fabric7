"""Incident memory on Relate: the vector index over impact fingerprints, DATETIME / DURATION time to restore,
percentile statistics, and the live schema Ask the graph is grounded in."""

from __future__ import annotations

import pytest

from app.core.database import ping, run

pytestmark = pytest.mark.skipif(not ping(), reason="the Relate store could not be opened")


@pytest.fixture(scope="module")
def fixed_dunant():
    """One new, fully resolved Dunant outage, written by the real cut -> agent -> fix path."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        c.post("/api/reset")
        before = run("MATCH (i:Incident) RETURN count(i) AS n", track=False).rows[0]["n"]
        assert c.post("/api/chaos/anchor-drag", json={"cable_id": "dunant"}).status_code == 200
        assert c.post("/api/agent/run", json={"mode": "playbook"}).status_code == 200
        c.post("/api/reset")
    newest = run("""MATCH (i:Incident)-[:SEVERED]->(:CableSystem {id: 'dunant'})
                    RETURN i ORDER BY i.resolved_at DESC LIMIT 1""", track=False).rows[0]["i"]
    return {"before": before, "incident": newest}


def test_vector_index_is_in_the_store():
    rows = run("SHOW INDEXES YIELD name, type RETURN name, type", track=False).rows
    assert {"name": "incident_fingerprint", "type": "VECTOR"} in rows


def test_a_fix_is_fingerprinted_and_timed_inside_relate(fixed_dunant):
    i = fixed_dunant["incident"]
    props = i.properties if hasattr(i, "properties") else dict(i)
    assert len(props["fingerprint"]) == 8
    assert props["gpus_affected"] > 0
    row = run("""MATCH (i:Incident {id: $id})
                 RETURN i.time_to_restore.milliseconds AS ms, duration.between(i.cut_at, i.fixed_at) = i.time_to_restore AS same,
                        abs(i.time_to_restore.milliseconds - toInteger((i.resolved_at - i.started_at) * 1000)) <= 1 AS exact""",
              {"id": props["id"]}, track=False).rows[0]
    assert row["ms"] >= 0 and row["same"] and row["exact"]
    left = run("MATCH (i:Incident) WHERE i.fingerprint IS NULL OR i.time_to_restore IS NULL RETURN count(i) AS n",
               track=False).rows[0]["n"]
    assert left == 0, "every remembered incident is fingerprinted"


def test_vector_search_finds_a_similar_outage_on_another_cable(fixed_dunant):
    from mcp_server.tools.memory import SIMILAR_MIN, find_similar_incidents

    marea = find_similar_incidents("marea", gpus_affected=32768, gradient_sync=True)
    assert marea["precedents"], "a MAREA cut looks like the Dunant outage"
    best = marea["precedents"][0]
    assert best["cable_id"] == "dunant" and best["similarity"] >= SIMILAR_MIN
    assert best["rerouted_via"], "the precedent says which cable saved it"
    assert all(p["cable_id"] != "marea" for p in marea["precedents"]), "a cable is never its own precedent"
    assert "VECTOR INDEX incident_fingerprint" in marea["cypher_trace"][0]["cypher"]


def test_an_unlike_outage_has_no_precedent(fixed_dunant):
    from mcp_server.tools.memory import find_similar_incidents

    pacific = find_similar_incidents("apcn-2", gpus_affected=0, gradient_sync=False)
    assert pacific["precedents"] == []


def test_blast_radius_reports_precedents(fixed_dunant):
    from fastapi.testclient import TestClient

    from app.main import app
    from mcp_server.tools import trace_severed_blast_radius

    with TestClient(app) as c:
        c.post("/api/reset")
        c.post("/api/chaos/anchor-drag", json={"cable_id": "marea"})
        try:
            blast = trace_severed_blast_radius("marea")
        finally:
            c.post("/api/reset")
    assert blast["precedents"] and blast["precedents"][0]["cable_id"] == "dunant"
    assert any(t["label"] == "vector_precedents" for t in blast["cypher_trace"])


def test_restore_statistics_are_relate_durations_and_percentiles(fixed_dunant):
    from mcp_server.tools.memory import restore_stats

    s = restore_stats()
    assert s["incidents"] > fixed_dunant["before"]
    assert 0 <= s["p50_ms"] <= s["p90_ms"]
    assert s["last_fixed_at"]


def test_memory_api_carries_statistics(fixed_dunant):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        body = c.get("/api/memory").json()
    assert body["stats"]["incidents"] >= 1
    assert body["incidents"][0]["restore_ms"] is not None


def test_vector_and_temporal_statements_are_classified():
    from app.core.telemetry import classify
    from mcp_server.tools.memory import SIMILAR, STATS

    assert classify(SIMILAR) == "vector"
    assert classify(STATS) == "temporal"


def test_ask_prompt_uses_the_live_schema():
    from app.services.ask_graph import live_schema

    text = live_schema()
    incident = next(line for line in text.splitlines() if line.startswith(":Incident"))
    assert "time_to_restore DURATION" in incident and "fixed_at ZONED DATETIME" in incident
    assert any(line.startswith("[:OPTICAL_SPAN]") and "latency_ms FLOAT" in line for line in text.splitlines())


def test_every_cable_has_a_finite_fingerprint():
    """Every one of the 603 cables can be fingerprinted, including those with an unknown (-1) length."""
    from mcp_server.tools.memory import DIMENSIONS, _FINGERPRINT

    q = "MATCH (c:CableSystem)\n" + _FINGERPRINT.format(carry="", gpus="0", gradient="false") + """
        RETURN count(c) AS cables,
               sum(CASE WHEN size(fingerprint) = $dims AND all(x IN fingerprint WHERE NOT isNaN(x) AND abs(x) < 10)
                        THEN 1 ELSE 0 END) AS finite"""
    row = run(q, {"dims": DIMENSIONS}, track=False).rows[0]
    assert row["cables"] >= 600 and row["finite"] == row["cables"]
