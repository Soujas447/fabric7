"""Fast unit tests: pure logic, no store required."""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from app.core.telemetry import CAPABILITIES, classify
from app.ingestion.geo import haversine_km, project_on_segment
from app.ingestion.import_telegeography import era_capacity_tbps, generate_codes
from app.services.ask_graph import _clean
from app.services.resilience_scan import _risk


def test_light_in_silica_constant():
    from app.core.config import get_settings

    tau = get_settings().tau_ms_per_km
    assert math.isclose(tau, 0.004897, rel_tol=1e-3)  # 4.897 us/km


def test_haversine_known_distance():
    # Virginia Beach -> Bude: about 5,700 km great-circle (cables run longer, ~6,000-6,600 km)
    d = haversine_km((-75.98, 36.85), (-4.54, 50.83))
    assert 5_600 < d < 5_800


def test_projection_on_segment_is_bounded():
    t, q, d = project_on_segment((0.0, 1.0), (-1.0, 0.0), (1.0, 0.0))
    assert 0.0 <= t <= 1.0 and math.isclose(q[0], 0.0, abs_tol=1e-6) and 100 < d < 120


def test_station_codes_are_unique_and_honour_overrides():
    stations = [{"id": "virginia-beach-va-united-states", "name": "Virginia Beach, VA, United States"}] + [
        {"id": f"s{i}", "name": f"Saint Place {i}, Somewhere"} for i in range(60)
    ]
    codes = generate_codes(stations)
    assert codes["virginia-beach-va-united-states"] == "VAB"
    assert len(set(codes.values())) == len(codes)


def test_capacity_model_is_monotonic_by_era():
    years = [1990, 1998, 2003, 2008, 2013, 2016, 2019, 2023]
    caps = [era_capacity_tbps(y) for y in years]
    assert caps == sorted(caps)


def test_telemetry_classifies_every_capability():
    assert classify("MATCH (s:LandingStation) SEARCH s IN (VECTOR INDEX x FOR $q LIMIT 5) RETURN s") == "vector"
    assert classify("MATCH p = ANY SHORTEST (a)-[:OPTICAL_SPAN]->+(b) RETURN p") == "shortest"
    assert classify("MATCH (a)-[r:OPTICAL_SPAN]->(b) WITH a.__d + r.latency_ms AS nd SET b.__d = nd") == "weighted"
    assert classify("MATCH (s:LandingStation) RETURN point.distance(s.location, $p) AS d") == "geo"
    assert classify("CREATE INDEX FOR (n:X) ON (n.id)") == "index"
    assert classify("MATCH (a)-[r:X]->(b) SET r.x = 1") == "mutation"
    assert classify("MATCH (a)-[r:X]->(b) RETURN a") == "traversal"
    # a count with no relationship hop is not a traversal (it used to inflate the engine bar)
    assert classify("MATCH (n:LandingStation) RETURN count(n) AS n") == "lookup"
    assert classify("MATCH (c:CableSystem) SEARCH c IN (FULLTEXT INDEX cable_names FOR $q LIMIT 5) RETURN c") == "search"
    assert classify("MATCH (i:Incident) RETURN percentileCont(i.time_to_restore.milliseconds, 0.9) AS p") == "temporal"
    assert len(CAPABILITIES) == 11


def test_risk_score_orders_impacts_sensibly():
    quiet = _risk(0, 0, 0, 0.0, False, 0.0)
    islands = _risk(9, 5, 0, 0.0, False, 0.0)
    gpus = _risk(0, 0, 65_536, 0.0, False, 0.0)
    cut_off = _risk(0, 0, 0, None, True, 0.0)
    assert quiet == 0.0 and islands > quiet and gpus > quiet and cut_off > quiet


def test_generated_cypher_is_cleaned_and_bounded():
    q = _clean("```cypher\nMATCH (n) RETURN n;\n```")
    assert q.startswith("MATCH") and q.rstrip().endswith("LIMIT 25") and "```" not in q
    assert _clean("MATCH (n) RETURN n LIMIT 5").endswith("LIMIT 5")


def test_llm_switch_for_a_public_demo():
    from app.core.config import Settings

    # Independent of any key in the developer's backend/.env or environment.
    clean = dict(_env_file=None, gemini_api_key=None, anthropic_api_key=None)
    assert not Settings(**clean, llm_enabled=False, vertex_project_id="p").llm_available  # demo: Gemini off
    assert not Settings(**clean, llm_provider="gemini", vertex_project_id=None).llm_available  # no project, no Gemini
    assert Settings(**clean, llm_provider="gemini", vertex_project_id="p").llm_available


def test_hourly_cap_site_and_visitor_limits(monkeypatch):
    from app.core import limits

    cap = limits.HourlyCap(site_per_hour=3, visitor_per_hour=2)
    assert cap.take("a") is None and cap.take("a") is None
    assert cap.take("a") == "visitor"          # a's two runs are used
    assert cap.take("b") is None               # the site still has room
    assert cap.take("c") == "site"             # three runs this hour in total
    now = limits.time.time()
    monkeypatch.setattr(limits.time, "time", lambda: now + limits.WINDOW_S + 1)
    assert cap.take("a") is None               # an hour later the window has moved on
    assert limits.HourlyCap(0, 0).take("x") is None  # 0 = no limit (local runs)


def test_first_start_copies_the_committed_snapshot(tmp_path):
    """A ready store ships in the repo: first start copies it into place, and never touches it again."""
    from app.core.database import _seed_from_snapshot

    snap, store = tmp_path / "snapshot", tmp_path / "store" / "fabric7"
    (snap / "nodes").mkdir(parents=True)
    (snap / "manifest.json").write_text("{}", encoding="utf-8")
    (snap / "nodes" / "part.parquet").write_bytes(b"x")

    assert _seed_from_snapshot(store, snap) is True
    assert (store / "manifest.json").exists() and (store / "nodes" / "part.parquet").exists()

    (store / "manifest.json").write_text('{"changed": true}', encoding="utf-8")
    assert _seed_from_snapshot(store, snap) is False  # an existing store is never overwritten
    assert "changed" in (store / "manifest.json").read_text(encoding="utf-8")
    assert _seed_from_snapshot(tmp_path / "other", tmp_path / "missing") is False  # no snapshot: build instead


def test_committed_snapshot_is_a_clean_store():
    """The snapshot in the repo opens with Relate and holds the full graph with no incidents."""
    import shutil
    import tempfile

    import relate

    from app.core.config import get_settings

    snap = get_settings().snapshot_path
    if not (snap / "manifest.json").exists():
        pytest.skip("no committed snapshot")
    copy = Path(tempfile.mkdtemp()) / "fabric7"
    shutil.copytree(snap, copy)
    db = relate.Database(str(copy))
    assert (db.node_count(), db.relationship_count()) == (166264, 260802)


def test_a_busy_model_is_retried(monkeypatch):
    """Gemini's 503 'high demand' usually clears in seconds: complete() asks again instead of failing."""
    from types import SimpleNamespace

    from app.core import llm

    calls = []

    def generate_content(**_):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("503 UNAVAILABLE. This model is currently experiencing high demand.")
        return SimpleNamespace(text="ok")

    monkeypatch.setattr(llm, "get_settings", lambda: SimpleNamespace(provider="gemini", gemini_model="m", model_name="m"))
    monkeypatch.setattr(llm, "_gemini", lambda: SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    monkeypatch.setattr(llm.time, "sleep", lambda _s: None)
    assert llm.complete("system", "prompt") == "ok" and len(calls) == 2
