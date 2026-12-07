"""The embedded Relate store, and timed query execution.

Fabric7 has no database server. The whole graph (TeleGeography's subsea plant, the AI training
workloads and their GPU fabric, incident memory and scan results) lives in one Relate store on disk,
opened in this process with the `relate-db` client.

Threading
---------
A Relate connection belongs to the thread that opened it. Every statement therefore runs on one
dedicated engine thread that owns the handle; other threads submit work to it and wait. That also
makes the store's single writer explicit: statements are serialized, so a multi-statement job (a
what-if inside a transaction that is rolled back, for example) runs without anything interleaving.

Every query goes through `run()`, which records the engine time Relate reports for the statement
(parse + plan + execute, `QueryResult.elapsed_ms`) next to the client wall-clock time. The UI
shows both; neither number is synthesized.
"""

from __future__ import annotations

import logging
import queue
import shutil
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

import relate

from app.core.config import get_settings

T = TypeVar("T")


@dataclass
class TimedResult:
    rows: list[dict[str, Any]]
    engine_ms: float  # Relate's own time for the statement: parse + plan + execute
    wall_ms: float  # client-observed time, including the hop to the engine thread
    cypher: str
    params: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    query_type: str = "r"

    def trace(self, label: str) -> dict[str, Any]:
        """Serializable record of this query for the Query drawer."""
        return {
            "label": label,
            "cypher": self.cypher.strip(),
            "params": _jsonable(self.params),
            "engine_ms": round(self.engine_ms, 4),
            "wall_ms": round(self.wall_ms, 4),
            "rows": len(self.rows),
            "stats": self.stats,
        }


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, relate.Point):
        return {"latitude": value.y, "longitude": value.x}
    return value


def _plain(value: Any) -> Any:
    """Relate values to plain Python, so results serialize to JSON for the API."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, relate.Point):
        return {"latitude": value.y, "longitude": value.x}
    if isinstance(value, relate.Node):
        return {"labels": list(value.labels), **_plain(dict(value.properties))}
    if isinstance(value, relate.Relationship):
        return {"type": value.type, **_plain(dict(value.properties))}
    if isinstance(value, relate.Path):
        return {"nodes": [_plain(n) for n in value.nodes], "relationships": [_plain(r) for r in value.relationships]}
    return value


class ReadOnlyViolation(RuntimeError):
    """A statement sent with read_only=True that would have written to the store."""


class Session:
    """Direct access to the store from inside the engine thread (see `Engine.exclusive`)."""

    def __init__(self, engine: "Engine", db: relate.Database) -> None:
        self._engine = engine
        self.db = db

    def run(self, cypher: str, params: dict[str, Any] | None = None, *, track: bool = True,
            kind: str | None = None) -> TimedResult:
        return self._engine._execute(self.db, cypher, params, track=track, kind=kind)

    def begin(self) -> None:
        self.db.begin_transaction()

    def commit(self) -> str | None:
        return self.db.commit_transaction()

    def rollback(self) -> None:
        self.db.rollback_transaction()


class Engine:
    """One Relate store, owned by one thread."""

    def __init__(self, path: str | Path, name: str = "live") -> None:
        self.path = str(path)
        self.name = name
        self._jobs: queue.Queue[tuple[Callable[[Session], Any], Future] | None] = queue.Queue()
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._thread = threading.Thread(target=self._loop, name=f"relate-{name}", daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._error is not None:
            raise self._error

    # -- engine thread ---------------------------------------------------------------------------
    def _loop(self) -> None:
        try:
            if self.path != ":memory:":
                Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            db = relate.Database(self.path)
        except BaseException as exc:  # surfaced to the constructor
            self._error = exc
            self._ready.set()
            return
        session = Session(self, db)
        self._ready.set()
        while True:
            job = self._jobs.get()
            if job is None:
                break
            fn, fut = job
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn(session))
            except BaseException as exc:
                if db.transaction_active():
                    db.rollback_transaction()  # never leave a half-finished job behind
                fut.set_exception(exc)
        db.close()

    def _execute(self, db: relate.Database, cypher: str, params: dict[str, Any] | None, *, track: bool,
                 kind: str | None) -> TimedResult:
        params = params or {}
        t0 = time.perf_counter()
        res = db.execute(cypher, params)
        wall = (time.perf_counter() - t0) * 1000.0
        rows = [_plain(r) for r in res.data]
        stats = {k: v for k, v in (res.stats or {}).items() if v}
        engine_ms = float(res.elapsed_ms or 0.0)
        if track and self.name == "live":
            from app.core.telemetry import telemetry

            telemetry.record(cypher, engine_ms, len(rows), kind=kind)
        return TimedResult(rows=rows, engine_ms=engine_ms, wall_ms=wall, cypher=cypher, params=params,
                           stats=stats, query_type=res.query_type)

    # -- any thread ------------------------------------------------------------------------------
    def on_engine_thread(self) -> bool:
        return threading.current_thread() is self._thread

    def exclusive(self, fn: Callable[[Session], T]) -> T:
        """Run fn with sole use of the store. Nothing else runs until it returns."""
        if self.on_engine_thread():
            raise RuntimeError("exclusive() is not re-entrant; use the Session you were given")
        fut: Future = Future()
        self._jobs.put((fn, fut))
        return fut.result()

    def run(self, cypher: str, params: dict[str, Any] | None = None, *, track: bool = True,
            kind: str | None = None, read_only: bool = False) -> TimedResult:
        """One statement. read_only=True runs it inside a transaction and refuses it, rolling the
        transaction back, unless Relate classifies the statement as a pure read (query_type 'r')."""
        t0 = time.perf_counter()
        if read_only:
            def guarded(s: Session) -> TimedResult:
                s.begin()
                try:
                    out = s.run(cypher, params, track=track, kind=kind)
                finally:
                    if s.db.transaction_active():
                        s.rollback()
                if out.query_type != "r":
                    raise ReadOnlyViolation(f"refused: statement is not read-only (query_type {out.query_type!r})")
                return out

            res = self.exclusive(guarded)
        else:
            res = self.exclusive(lambda s: s.run(cypher, params, track=track, kind=kind))
        res.wall_ms = (time.perf_counter() - t0) * 1000.0
        return res

    def transaction(self, fn: Callable[[Session], T], *, commit: bool = True) -> T:
        """Run fn inside one explicit transaction: committed when fn returns, rolled back if it raises,
        and always rolled back when commit=False (a what-if that leaves no trace)."""
        def job(s: Session) -> T:
            s.begin()
            try:
                out = fn(s)
            except BaseException:
                s.rollback()
                raise
            if commit:
                s.commit()
            else:
                s.rollback()
            return out

        return self.exclusive(job)

    def flush(self) -> None:
        self.exclusive(lambda s: s.db.flush())

    def clone_to(self, dst: str | Path) -> Path:
        """Copy the store to dst while nothing can write: a Relate store is just files on disk."""
        dst = Path(dst)

        def job(s: Session) -> None:
            s.db.flush()
            if dst.exists():
                shutil.rmtree(dst, ignore_errors=True)
            src = Path(self.path)
            if src.is_dir():
                shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".relate.writer"))
            else:
                shutil.copy2(src, dst)

        self.exclusive(job)
        return dst

    def vacuum(self) -> int:
        """Flush, then delete segment files the manifest no longer references. Relate writes immutable
        Parquet segments; a superseded segment stays on disk until something removes it. Runs on the
        engine thread, so nothing writes meanwhile. Returns the bytes freed."""
        def job(s: Session) -> int:
            s.db.flush()
            root = Path(self.path)
            manifest = root / "manifest.json"
            if not root.is_dir() or not manifest.exists():
                return 0
            import json

            m = json.loads(manifest.read_text(encoding="utf-8"))
            live = {Path(part["path"]).as_posix() for key in ("node_parts", "rel_parts") for part in m.get(key, [])}
            if not m.get("node_parts") or not m.get("rel_parts"):
                return 0  # an unfamiliar manifest: touch nothing
            freed = 0
            for folder in ("nodes", "relationships"):
                for f in (root / folder).glob("*.parquet"):
                    if f"{folder}/{f.name}" not in live:
                        try:
                            size = f.stat().st_size
                            f.unlink()
                            freed += size
                        except OSError:
                            pass  # still open: next time
            return freed

        return self.exclusive(job)

    def counts(self) -> dict[str, int]:
        return self.exclusive(lambda s: {"nodes": s.db.node_count(), "relationships": s.db.relationship_count()})

    def close(self) -> None:
        if self._thread.is_alive():
            self._jobs.put(None)
            self._thread.join(timeout=30)


_lock = threading.Lock()
_live: Engine | None = None
_override: ContextVar[Engine | None] = ContextVar("store_override", default=None)


def live_engine() -> Engine:
    """The process-wide live store, opened on first use."""
    global _live
    if _live is None:
        with _lock:
            if _live is None:
                s = get_settings()
                _seed_from_snapshot(s.store_path, s.snapshot_path)
                _live = Engine(s.store_path, name="live")
    return _live


def _seed_from_snapshot(store: Path, snapshot: Path) -> bool:
    """First start: copy the committed snapshot (data/snapshot/fabric7) into place, so the store is ready at
    once and the snapshot itself is never written to. Without a snapshot, bootstrap builds the store from
    data/graph/topology.json instead."""
    if (store / "manifest.json").exists() or not (snapshot / "manifest.json").exists():
        return False
    if store.exists() and any(store.iterdir()):
        return False  # something is already there: leave it alone
    store.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(snapshot, store, dirs_exist_ok=True)
    logging.getLogger("fabric7.store").info("copied the committed store snapshot %s into %s", snapshot, store)
    return True


def engine() -> Engine:
    """The store this context works on: the live one, or a snapshot pointed at with use_store()."""
    return _override.get() or live_engine()


@contextmanager
def use_store(other: Engine) -> Iterator[Engine]:
    """Point every run() in this context at another store, e.g. a cloned snapshot."""
    token = _override.set(other)
    try:
        yield other
    finally:
        _override.reset(token)


def run(cypher: str, params: dict[str, Any] | None = None, *, track: bool = True,
        kind: str | None = None, read_only: bool = False) -> TimedResult:
    """Run one statement on the current store. read_only=True is enforced by Relate itself: the
    statement runs in a transaction that is always rolled back and is refused unless it is a pure read."""
    return engine().run(cypher, params, track=track, kind=kind, read_only=read_only)


def ping() -> bool:
    try:
        return engine().run("RETURN 1 AS ok", track=False).rows[0]["ok"] == 1
    except Exception:
        return False


def shutdown() -> None:
    global _live
    if _live is not None:
        try:
            _live.vacuum()
        except Exception:
            pass
        _live.close()
        _live = None
