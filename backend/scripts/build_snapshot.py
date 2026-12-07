"""Build the committed store snapshot, data/snapshot/fabric7.

A clean Relate store built from data/graph/topology.json, with the workloads seeded and no incidents. The app
copies it to data/store/fabric7 on first start, so judges get a ready graph and can open the snapshot
directly without starting anything. Run from backend/:

    python -m scripts.build_snapshot
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "data" / "snapshot" / "fabric7"


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="fabric7-snapshot-")) / "fabric7"
    os.environ["FABRIC7_STORE_DIR"] = str(work)
    sys.path.insert(0, str(REPO / "backend"))
    sys.path.insert(0, str(REPO))

    from app.core.config import get_settings

    get_settings.cache_clear() if hasattr(get_settings, "cache_clear") else None
    s = get_settings()
    assert s.store_path == work, s.store_path

    # Build from topology.json, never from an existing snapshot.
    snap = s.snapshot_path
    hidden = snap.with_name("fabric7.building-aside") if snap.exists() else None
    if hidden:
        snap.rename(hidden)
    try:
        from app.core.database import engine, shutdown
        from app.services.bootstrap import ensure_ready

        report = ensure_ready()
        counts = engine().counts()
        incidents = engine().run("MATCH (i:Incident) RETURN count(i) AS n", track=False).rows[0]["n"]
        engine().vacuum()
        shutdown()
    finally:
        if hidden:
            hidden.rename(snap)

    assert incidents == 0, f"a snapshot must hold no incidents, found {incidents}"
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(work, OUT)
    shutil.rmtree(work.parent, ignore_errors=True)
    size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"snapshot {OUT.relative_to(REPO)}: {counts} {size / 1e6:.1f} MB  (bootstrap: {report})")


if __name__ == "__main__":
    main()
