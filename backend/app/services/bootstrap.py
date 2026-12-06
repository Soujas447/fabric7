"""Startup self-check: make the store demo-ready no matter how the last session ended.

* opens the embedded Relate store (data/store/fabric7), creating it on first run
* loads the physical plant from data/graph/topology.json if the store is empty
* seeds the Layer 7 workloads and builds the GPU fabric if they are missing
* restores any incident left half-finished by a previous backend process
  (severed spans, rerouted tunnels, reserved capacity), because incident state
  lives in the backend's memory and does not survive a restart

There is no server to wait for: the store is a directory, and the database runs in this process.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.config import get_settings
from app.core.database import engine, ping, run

log = logging.getLogger("fabric7.bootstrap")


def ensure_ready() -> dict[str, Any]:
    """Never raises: a failed self-check is logged, and the API still starts so /api/health can report it."""
    try:
        return _ensure_ready()
    except Exception:
        log.exception("startup self-check failed")
        return {"store": ping(), "error": True}


def _ensure_ready() -> dict[str, Any]:
    report: dict[str, Any] = {"store": str(get_settings().store_path), "loaded": False, "seeded": False,
                              "recovered": False}

    stations = run("MATCH (s:LandingStation) RETURN count(s) AS n", track=False).rows[0]["n"]
    if stations == 0:
        from app.ingestion.import_telegeography import load_into_store, load_topology_file

        path = get_settings().graph_dir / "topology.json"
        if not path.exists():
            log.error("store is empty and %s is missing; run app.ingestion.import_telegeography", path)
            return report
        report["loaded"] = load_into_store(load_topology_file())
    else:
        from app.ingestion.import_telegeography import create_indexes

        engine().exclusive(create_indexes)  # stores built before an index was added gain it here

    jobs = run("MATCH (j:TrainingJob) RETURN count(j) AS n", track=False).rows[0]["n"]
    stale = run("MATCH (t:LogicalTunnel) WHERE t.baseline_carried_by IS NULL RETURN count(t) AS n",
                track=False).rows[0]["n"]
    if jobs == 0 or stale:
        from app.ingestion.seed_l7_clusters import seed

        report["seeded"] = seed()

    from app.ingestion.compute_fabric import ensure_fabric

    fabric = ensure_fabric()
    if fabric:
        report["fabric"] = fabric

    dirty = run("""
        OPTIONAL MATCH ()-[cut:SEVERED_SPAN]->() WITH count(cut) AS cut
        OPTIONAL MATCH ()-[r:OPTICAL_SPAN]->()
        WHERE r.status <> 'ACTIVE' OR r.available_capacity_tbps <> r.baseline_available_tbps
        WITH cut, count(r) AS spans
        OPTIONAL MATCH (t:LogicalTunnel) WHERE t.state <> 'ACTIVE'
        RETURN cut, spans, count(t) AS tunnels
    """, track=False).rows[0]
    if dirty["cut"] or dirty["spans"] or dirty["tunnels"]:
        from app.services.chaos_engine import chaos

        chaos.reset()
        report["recovered"] = True
        report["recovered_from"] = dirty
    from mcp_server.tools.memory import enrich

    report["memory_enriched"] = enrich()  # incidents remembered before fingerprints existed gain them here
    # Checkpoint, then drop superseded segment files, so the store on disk stays its real size.
    report["vacuumed_bytes"] = engine().vacuum()
    report["counts"] = engine().counts()
    log.info("startup self-check: %s", report)
    return report
