"""End-to-end tests through the real API against the embedded Relate store (data/store/fabric7).

They mutate the demo graph and always reset it afterwards. Run from backend/:
    pytest -q                      everything except the slow planet scan
    pytest -q -m slow              the 603-cable planet scan as well
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.database import ping, run
from app.main import app

pytestmark = pytest.mark.skipif(not ping(), reason="the Relate store could not be opened")

FEATURED = [("dunant", True), ("marea", True), ("amitie", False), ("havfrueaec-2", False)]


@pytest.fixture(scope="module")
def client():
    import time

    started = time.time()
    with TestClient(app) as c:  # runs the startup self-check
        c.post("/api/reset")
        yield c
        c.post("/api/reset")
    # Tests must not pollute the demo's incident memory.
    run("MATCH (i:Incident) WHERE i.started_at >= $t DETACH DELETE i", {"t": started})


@pytest.fixture(autouse=True)
def clean(client):
    client.post("/api/reset")
    yield
    client.post("/api/reset")


def test_health_reports_full_graph(client):
    h = client.get("/api/health").json()
    assert h["store"] == "open" and h["engine"] == "relate"
    assert h["stations"] == 1790 and h["active_spans"] == 8900 and h["jobs"] == 3


def test_fix_without_incident_is_rejected(client):
    assert client.post("/api/agent/run", json={"mode": "playbook"}).status_code == 409


@pytest.mark.parametrize("cable,stalls", FEATURED)
def test_incident_lifecycle(client, cable, stalls):
    snap = client.post("/api/chaos/anchor-drag", json={"cable_id": cable}).json()
    inc = snap["incident"]
    assert inc["cable_id"] == cable and snap["stall_active"] is stalls and inc["fault_coordinate"]
    assert client.post("/api/chaos/anchor-drag", json={"cable_id": cable}).status_code == 409

    res = client.post("/api/agent/run", json={"mode": "playbook"}).json()
    agent = res["incident"]["agent"]
    assert agent["restored"] is True and res["incident"]["resolved_at"] and not res["stall_active"]
    compromised = inc["severed_spans"][0]["srlg_id"]
    for hop in agent["detour"]["hops"]:
        assert hop["srlg_id"] != compromised, "detour must avoid the compromised risk group"
        assert hop["cable"] != cable, "detour must avoid the cut cable"
    assert agent["detour_latency_ms"] <= agent["ceiling_ms"]
    assert [s["tool"] for s in agent["steps"]] == [
        "trace_severed_blast_radius",
        "compute_optimal_optical_detour",
        "audit_secondary_choke_points",
        "execute_spectrum_reallocation",
    ]
    assert client.post("/api/agent/run", json={"mode": "playbook"}).status_code == 409
    assert any(t["state"] == "REROUTED" for t in client.get("/api/tunnels").json())


def test_cable_with_no_traffic_does_not_stall(client):
    snap = client.post("/api/chaos/anchor-drag", json={"cable_id": "2africa"}).json()
    assert snap["stall_active"] is False and snap["incident"]["degraded"] is False


def test_unknown_cable_is_rejected(client):
    assert client.post("/api/chaos/anchor-drag", json={"cable_id": "no-such-cable"}).status_code == 409


def test_reset_restores_everything(client):
    client.post("/api/chaos/anchor-drag", json={"cable_id": "dunant"})
    client.post("/api/agent/run", json={"mode": "playbook"})
    client.post("/api/reset")
    h = client.get("/api/health").json()
    assert h["active_spans"] == 8900
    assert all(t["state"] == "ACTIVE" for t in client.get("/api/tunnels").json())
    dirty = run("MATCH ()-[r:OPTICAL_SPAN]->() WHERE r.available_capacity_tbps <> r.baseline_available_tbps "
                "RETURN count(r) AS n", read_only=True).rows[0]["n"]
    assert dirty == 0


def test_startup_self_check_recovers_an_orphaned_cut(client):
    """Regression: a backend restart mid-incident used to leave the cable cut but the UI 'intact'."""
    from app.services.bootstrap import ensure_ready
    from app.services.chaos_engine import chaos

    client.post("/api/chaos/anchor-drag", json={"cable_id": "dunant"})
    chaos.incident = None  # what a process restart does to in-memory state
    report = ensure_ready()
    assert report["recovered"] is True
    assert client.post("/api/chaos/anchor-drag", json={"cable_id": "dunant"}).status_code == 200


def test_read_only_queries_cannot_write():
    """Read-only statements run in a rolled-back transaction and Relate's own query type refuses writes."""
    with pytest.raises(Exception):
        run("CREATE (:ShouldNotExist {x: 1})", read_only=True)
    assert run("MATCH (n:ShouldNotExist) RETURN count(n) AS n", read_only=True).rows[0]["n"] == 0


def test_ask_gate_refuses_writes_before_running_them():
    """Model-written Cypher is checked with EXPLAIN first: a write never reaches the store."""
    from app.services.ask_graph import check

    with pytest.raises(Exception):
        check("MATCH (j:TrainingJob) DETACH DELETE j")
    assert run("MATCH (j:TrainingJob) RETURN count(j) AS n", read_only=True).rows[0]["n"] == 3


def test_empty_question_is_rejected(client):
    assert client.post("/api/ask", json={"question": "   "}).status_code == 400


def test_engine_telemetry_counts_queries(client):
    before = client.get("/api/engine").json()["total_calls"]
    client.post("/api/chaos/anchor-drag", json={"cable_id": "dunant"})
    after = client.get("/api/engine").json()
    assert after["total_calls"] > before and len(after["capabilities"]) == 11


@pytest.mark.slow
def test_planet_scan_covers_every_cable_and_persists():
    from app.services.resilience_scan import run_scan, summary_from_graph

    s = run_scan()
    assert s["scenarios"] == 603 and s["baseline_transatlantic_tbps"] > 0
    assert s["cables_that_island_stations"] > 0 and s["cables_that_stall_training"] > 0
    persisted = summary_from_graph()
    assert persisted and persisted["scenarios"] == 603
    from app.core.config import get_settings

    scratch = get_settings().scratch_path
    leftovers = [p.name for p in scratch.glob("*")] if scratch.exists() else []
    assert not leftovers, f"sandbox stores must be cleaned up: {leftovers}"


def test_cable_catalog_lists_every_cable_with_metadata(client):
    cat = client.get("/api/cables/catalog").json()
    assert len(cat) == 603
    by_id = {c["id"]: c for c in cat}
    dunant = by_id["dunant"]
    assert dunant["rfs"] == 2021 and dunant["capacity_tbps"] == 250.0 and "GRADIENT_SYNC" in dunant["traffic"]
    assert set(dunant["countries"]) == {"France", "United States"}
    assert cat[0]["traffic"], "cables our workloads depend on are listed first"


def test_any_cable_can_be_cut_including_ones_without_workloads(client):
    snap = client.post("/api/chaos/anchor-drag", json={"cable_id": "kafos"}).json()
    assert snap["incident"]["cable_id"] == "kafos" and snap["stall_active"] is False


def test_health_never_errors_during_reset(client):
    import threading

    errors = []

    def hammer():
        for _ in range(15):
            if client.get("/api/health").status_code != 200:
                errors.append(1)

    t = threading.Thread(target=hammer)
    t.start()
    for _ in range(3):
        client.post("/api/reset")
    t.join()
    assert not errors


def test_incident_memory_is_written_and_recalled(client):
    before = client.post("/api/chaos/anchor-drag", json={"cable_id": "marea"}).json()
    n0 = before["incident"]["blast_radius"]["history"]["failures"]
    client.post("/api/agent/run", json={"mode": "playbook"})
    client.post("/api/reset")  # memory must survive a reset
    after = client.post("/api/chaos/anchor-drag", json={"cable_id": "marea"}).json()
    hist = after["incident"]["blast_radius"]["history"]
    assert hist["failures"] == n0 + 1
    assert hist["last"]["via"], "the cable that saved the day is remembered"


def test_blast_radius_walks_from_cable_to_gpu(client):
    """Track 01 'multi-hop reasoning': one 11-hop traversal from the landing station down to a GPU and its job."""
    snap = client.post("/api/chaos/anchor-drag", json={"cable_id": "dunant"}).json()
    br = snap["incident"]["blast_radius"]
    t = br["traversal"]
    assert t["hops"] == 11
    assert t["rels"] == ["LANDS", "CARRIED_BY", "TERMINATES_AT", "FEEDS", "FEEDS", "FEEDS", "FEEDS",
                         "HAS_NIC", "ATTACHED_TO", "MEMBER_OF", "COORDINATES"]
    assert t["forward"] == [True, False, True, True, True, True, True, True, True, True, False]
    assert t["nodes"][1] == "Dunant"
    impact = br["impact"]
    # the GPUs wired to the cut rings; the rest of the job stalls with them at the next all-reduce
    assert 0 < impact["gpus"] <= sum(j["gpu_count"] for j in br["affected_jobs"])
    assert impact["rings"] == len(br["affected_rings"])
    assert impact["servers"] * 8 == impact["gpus"]
    assert impact["racks"] > 0 and set(impact["campuses"]) == {"IAD", "DUB"}


def test_cable_with_no_workload_has_no_gpu_impact(client):
    snap = client.post("/api/chaos/anchor-drag", json={"cable_id": "kafos"}).json()
    br = snap["incident"]["blast_radius"]
    assert br["traversal"] is None
    assert br["impact"]["gpus"] == 0


def test_tools_are_discoverable_and_callable_over_mcp():
    """Tool selection through MCP: the agent's tools come from the FastMCP server, over the protocol."""
    import asyncio

    from mcp_server import connect
    from mcp_server.gemini_agent import _mcp_result

    async def go():
        async with connect() as s:
            names = {t.name for t in (await s.list_tools()).tools}
            res = _mcp_result(await s.call_tool("trace_severed_blast_radius", {"cable_id": "marea"}))
            return names, res

    names, res = asyncio.run(go())
    assert names == {"trace_severed_blast_radius", "compute_optimal_optical_detour",
                     "audit_secondary_choke_points", "execute_spectrum_reallocation", "recall_incident_memory",
                     "find_similar_incidents"}
    assert res["cable_name"] == "MAREA" and res["cypher_trace"]


def test_live_proof_answers_match_on_the_same_snapshot():
    """Proof is measured on the real input: the chosen cut, in a sandbox, in Relate, SQLite and DuckDB."""
    from app.services.live_proof import run_live_proof

    before = run("MATCH ()-[s:SEVERED_SPAN]->() RETURN count(s) AS n", read_only=True).rows[0]["n"]
    r = run_live_proof("dunant")
    assert r["parity"]["verified"]
    assert r["questions"]["hurt"]["answer"]["relate"]["hops"] == 11
    assert r["questions"]["hurt"]["agree"] == {"sqlite": True, "duckdb": True}
    assert r["questions"]["detour"]["agree"]["sqlite"] in (True, None)  # None = SQL gave up
    assert r["questions"]["detour"]["agree"]["duckdb"] in (True, None)
    live = run("MATCH ()-[s:SEVERED_SPAN]->() RETURN count(s) AS n", read_only=True).rows[0]["n"]
    assert live == before, "the proof never touches the live graph"


def test_ask_without_a_key_runs_the_examples_and_refuses_free_questions(client, monkeypatch):
    """No model key: the UI examples still answer, from hand-written Cypher through the same read-only gate."""
    from app.core.config import Settings
    from app.services.ask_graph import EXAMPLES

    monkeypatch.setattr(Settings, "llm_available", property(lambda self: False))
    for question in EXAMPLES:
        r = client.post("/api/ask", json={"question": question})
        assert r.status_code == 200, (question, r.text)
        body = r.json()
        assert body["reference"] is True, question
        assert body["rows"] or "incidents" in question, question  # a fresh store holds no past incidents
    r = client.post("/api/ask", json={"question": "Which cable carries the most traffic?"})
    assert r.status_code == 503 and "model key" in r.json()["detail"]


def test_red_sea_replay_measures_the_real_event_and_writes_nothing(client):
    """24 Feb 2024: AAE-1, Seacom and EIG cut together on the real map, in a rolled-back transaction."""
    spans = lambda: run("MATCH ()-[r:OPTICAL_SPAN]->() RETURN count(r) AS n", track=False).rows[0]["n"]
    before = spans()
    r = client.post("/api/replay/red-sea")
    assert r.status_code == 200, r.text
    body = r.json()
    assert spans() == before and body["written"] is False
    assert {c["id"] for c in body["cables"]} == {"asia-africa-europe-1-aae-1", "europe-india-gateway-eig",
                                                 "seacomtata-tgn-eurasia"}
    assert body["spans_cut"] > 0 and body["landing_points"] > 10
    for route in body["routes"]:
        assert route["used_cut_cables"], route  # each pair really rode the cut cables
        assert route["after"] and route["delta_ms"] > 0  # the map routes around it, a little slower
        assert not set(route["after"]["cables"]) & {c["id"] for c in body["cables"]}
    assert body["strait"]["cables_in_group"] > len(body["cables"])
    assert client.get("/api/replay/red-sea").json()["replay"]["spans_cut"] == body["spans_cut"]
