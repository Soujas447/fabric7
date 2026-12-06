"""Operational realism: concurrent failures, stale plans, a crash mid-change and a cascading failure,
on a cloned store. Every scenario must leave the capacity ledger balanced, hide no outage, respect
latency and trench constraints, and reset to exactly the baseline."""

from __future__ import annotations

import pytest

from app.core.database import ping, run

pytestmark = pytest.mark.skipif(not ping(), reason="the Relate store could not be opened")


@pytest.fixture(scope="module")
def report():
    from app.services import stress_test

    before = run("MATCH ()-[x:SEVERED_SPAN]->() RETURN count(x) AS n", track=False).rows[0]["n"]
    r = stress_test.start()
    after = run("MATCH ()-[x:SEVERED_SPAN]->() RETURN count(x) AS n", track=False).rows[0]["n"]
    assert before == after, "the stress test never writes to the live store"
    return {s["key"]: s for s in r["scenarios"]} | {"_report": r}


def test_every_scenario_passes_every_check(report):
    r = report["_report"]
    failed = [(s["key"], c["name"], c["detail"]) for s in r["scenarios"] for c in s["checks"] if not c["ok"]]
    assert not failed and r["passed"] and r["checks_passed"] == r["checks"] >= 50


@pytest.mark.parametrize("key", ["concurrent", "duplicate", "stale_capacity", "stale_topology", "crash", "cascade"])
def test_scenario_checks_the_ledger_and_recovery(report, key):
    names = {c["name"] for c in report[key]["checks"]}
    assert {"No oversubscription", "Capacity ledger balances", "No hidden outage", "Latency within budget",
            "Trench isolation", "Tunnel wiring matches route", "Reset restores baseline"} <= names


def test_concurrent_cuts_restore_every_class(report):
    applied = {a["traffic_class"] for a in report["concurrent"]["actions"] if a["status"] == "APPLIED"}
    assert applied == {"GRADIENT_SYNC", "CHECKPOINT_BURST", "BULK_BACKUP"}


def test_duplicate_alarm_is_booked_once(report):
    statuses = [a["status"] for a in report["duplicate"]["actions"]]
    assert statuses.count("APPLIED") == 1 and "REJECTED_STALE_PLAN" in statuses


def test_stale_plans_are_rejected_then_replanned(report):
    for key in ("stale_capacity", "stale_topology"):
        statuses = [a["status"] for a in report[key]["actions"]]
        assert statuses[0] == "REJECTED_INSUFFICIENT_HEADROOM" and "APPLIED" in statuses[1:]


def test_crash_rolls_back_then_retry_restores(report):
    statuses = [a["status"] for a in report["crash"]["actions"]]
    assert statuses == ["CRASHED", "APPLIED"]


def test_cascade_reroutes_repeatedly_then_refuses_honestly(report):
    rounds = report["cascade"]["rounds"]
    assert sum(r["status"] == "APPLIED" for r in rounds) >= 3
    assert all(r["invariants_held"] for r in rounds)
    last = rounds[-1]
    assert last["status"] == "REFUSED" and "exceeds" in last["detail"]
    assert all(r["latency_ms"] <= r["ceiling_ms"] for r in rounds if r["status"] == "APPLIED")


def test_moving_a_rerouted_tunnel_releases_its_old_detour(report):
    """The cascade moves tunnels off detours they already hold; the ledger only balances if those are given back."""
    moves = [a for a in report["cascade"]["actions"] if a["status"] == "APPLIED" and "tun_iad_dub_pri" in a["tunnels"]]
    assert len(moves) >= 3
    ledger = next(c for c in report["cascade"]["checks"] if c["name"] == "Capacity ledger balances")
    assert ledger["ok"], ledger["detail"]
