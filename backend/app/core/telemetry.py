"""Live Relate engine telemetry.

Every statement executed through app.core.database.run() is classified by the Relate capability
it exercises and aggregated here. The API streams a snapshot to the UI a few times a second,
so the engine bar shows real statements and the engine time Relate reported, never an animation.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Any

# Display order matters: this is the order of the engine bar.
CAPABILITIES: list[tuple[str, str, str]] = [
    ("traversal", "Multi-hop Cypher", "seabed to GPU in one pattern"),
    ("shortest", "SHORTEST paths", "GQL path selectors for reachability"),
    ("weighted", "Latency search", "weighted search inside a transaction"),
    ("whatif", "What-if rollback", "cuts measured, then rolled back"),
    ("clone", "Store clones", "a sandbox is a copy of one directory"),
    ("mutation", "ACID writes", "cuts, reservations, rebinds"),
    ("search", "Full-text SEARCH", "incident memory and entity lookup"),
    ("vector", "Vector search", "similar past outages by impact fingerprint"),
    ("temporal", "Temporal", "DATETIME and DURATION: time to restore"),
    ("geo", "Geospatial", "points and distances in metres"),
    ("text2cypher", "Text to Cypher", "EXPLAIN-gated, read-only"),
]

_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("vector", re.compile(r"\bSEARCH\s+\w+\s+IN\s*\(\s*VECTOR\b|db\.index\.vector", re.I)),
    ("search", re.compile(r"\bSEARCH\s+\w+\s+IN\s*\(", re.I)),
    ("temporal", re.compile(r"duration\.between|time_to_restore", re.I)),
    ("geo", re.compile(r"point\.distance|point\(\{", re.I)),
    ("weighted", re.compile(r"\b__d\b")),
    ("shortest", re.compile(r"\bSHORTEST\b|shortestPath", re.I)),
    ("index", re.compile(r"CREATE\s+(FULLTEXT\s+|VECTOR\s+|POINT\s+)?INDEX", re.I)),
    ("mutation", re.compile(r"\b(SET|CREATE|DELETE|MERGE)\b", re.I)),
    ("traversal", re.compile(r"-\[", re.I)),
]


def classify(cypher: str) -> str:
    for kind, rx in _RULES:
        if rx.search(cypher):
            return kind
    # No relationship hop (e.g. the UI's health counts): a plain lookup. It counts toward the
    # session total but is not shown as its own capability.
    return "lookup"


def _label(cypher: str) -> str:
    line = " ".join(cypher.split())
    return line[:140]


class Telemetry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stats = {k: {"calls": 0, "engine_ms": 0.0, "last_ms": 0.0, "last_at": 0.0} for k, _, _ in CAPABILITIES}
        self._recent: deque[dict[str, Any]] = deque(maxlen=8)
        self._window: deque[float] = deque()
        self._version = 0
        self._total_calls = 0
        self._total_engine = 0.0

    def record(self, cypher: str, engine_ms: float, rows: int, kind: str | None = None) -> None:
        kind = kind or classify(cypher)
        now = time.time()
        with self._lock:
            st = self._stats.setdefault(kind, {"calls": 0, "engine_ms": 0.0, "last_ms": 0.0, "last_at": 0.0})
            st["calls"] += 1
            st["engine_ms"] += engine_ms
            st["last_ms"] = engine_ms
            st["last_at"] = now
            self._recent.appendleft({"kind": kind, "query": _label(cypher), "engine_ms": round(engine_ms, 3),
                                     "rows": rows, "at": now})
            self._window.append(now)
            self._total_calls += 1
            self._total_engine += engine_ms
            self._version += 1

    @property
    def version(self) -> int:
        return self._version

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            while self._window and now - self._window[0] > 1.0:
                self._window.popleft()
            return {
                "capabilities": [
                    {"key": k, "name": name, "does": does, "calls": self._stats[k]["calls"],
                     "engine_ms": round(self._stats[k]["engine_ms"], 2),
                     "last_ms": round(self._stats[k]["last_ms"], 3),
                     "age_s": round(now - self._stats[k]["last_at"], 2) if self._stats[k]["last_at"] else None}
                    for k, name, does in CAPABILITIES
                ],
                "recent": list(self._recent),
                "queries_per_s": len(self._window),
                "total_calls": self._total_calls,
                "total_engine_ms": round(self._total_engine, 1),
                "server_time": now,
            }


telemetry = Telemetry()
