"""Fabric7's graph algorithms, written in Cypher and run inside Relate, checked against textbook code.

Relate has no algorithm library, so the weighted shortest path (latency search) and reachability are
rounds of ordinary Cypher inside a rolled-back transaction (app.core.paths). These tests take the
same edges out of the store, run a plain-Python Dijkstra and breadth-first search over them, and
require identical answers:
    pytest -q tests/test_algorithms.py
"""

from __future__ import annotations

import heapq
from collections import deque

import pytest

from app.core.database import engine, ping, run
from app.core.paths import latency_search, latency_tree, reachable_from

pytestmark = pytest.mark.skipif(not ping(), reason="the Relate store could not be opened")

PAIRS = [("IAD", "DUB"), ("DUB", "IAD"), ("VAB", "BUD"), ("FOR", "MUM"), ("MRS", "IAD")]


@pytest.fixture(scope="module")
def spans():
    return run("""MATCH (a:LandingStation)-[r:OPTICAL_SPAN]->(b:LandingStation)
                  RETURN a.code AS a, b.code AS b, a.id AS a_id, b.id AS b_id, r.latency_ms AS w,
                         r.srlg_id AS srlg, r.cable_id AS cable""", read_only=True, track=False).rows


Graph = dict[str, dict[str, float]]


def _graph(spans, *, srlg: str = "", cables=(), stations=()) -> Graph:
    """The surviving optical layer under the same rules the Cypher search applies: {a: {b: latency}}."""
    g: Graph = {}
    for e in spans:
        if e["srlg"] == srlg or e["cable"] in cables or e["b"] in stations:
            continue
        out = g.setdefault(e["a"], {})
        g.setdefault(e["b"], {})
        # parallel spans between two stations: keep the fastest, as a shortest path would
        out[e["b"]] = min(e["w"], out.get(e["b"], float("inf")))
    return g


def _dijkstra(g: Graph, src: str) -> dict[str, float]:
    dist: dict[str, float] = {}
    heap = [(0.0, src)]
    while heap:
        d, v = heapq.heappop(heap)
        if v in dist:
            continue
        dist[v] = d
        for u, w in g.get(v, {}).items():
            if u not in dist:
                heapq.heappush(heap, (d + w, u))
    return dist


def _bfs(g: Graph, src: str) -> dict[str, int]:
    hops, queue = {src: 0}, deque([src])
    while queue:
        v = queue.popleft()
        for u in g.get(v, {}):
            if u not in hops:
                hops[u] = hops[v] + 1
                queue.append(u)
    return hops


def _known(spans, *codes: str) -> bool:
    have = {e["a"] for e in spans}
    return all(c in have for c in codes)


@pytest.mark.parametrize("src,dst", PAIRS)
def test_latency_search_matches_dijkstra(spans, src, dst):
    if not _known(spans, src, dst):
        pytest.skip(f"{src} or {dst} is not in this dataset")
    res = engine().exclusive(lambda s: latency_search(s, src, dst))
    assert res["path_found"]
    want = _dijkstra(_graph(spans), src)[dst]
    assert res["total_latency_ms"] == pytest.approx(want, abs=1e-3)
    seq = res["hop_sequence"]
    assert seq[0] == src and seq[-1] == dst and len(set(seq)) == len(seq), "a simple path"


def test_constraints_are_applied_during_the_search(spans):
    """Excluding Dunant's trench and banning a station gives the same answer as deleting them first."""
    first = engine().exclusive(lambda s: latency_search(s, "IAD", "DUB"))
    srlg = max(first["hops"], key=lambda h: h["latency_ms"])["srlg_id"]  # the ocean crossing's trench
    base = engine().exclusive(lambda s: latency_search(s, "IAD", "DUB", excluded_srlg=srlg))
    via = base["hop_sequence"][1:-1]
    assert via, "the detour has intermediate stations"
    banned = via[0]
    res = engine().exclusive(lambda s: latency_search(s, "IAD", "DUB", excluded_srlg=srlg, banned_stations=[banned]))
    g = _graph(spans, srlg=srlg, stations=(banned,))
    want = _dijkstra(g, "IAD")["DUB"]
    assert res["path_found"] and res["total_latency_ms"] == pytest.approx(want, abs=1e-3)
    assert banned not in res["hop_sequence"]
    assert all(h["srlg_id"] != srlg for h in res["hops"])


def test_latency_ceiling_is_respected():
    res = engine().exclusive(lambda s: latency_search(s, "IAD", "DUB", ceiling_ms=1.0))
    assert not res["path_found"]


def test_latency_tree_matches_single_source_dijkstra(spans):
    tree = engine().exclusive(lambda s: latency_tree(s, "IAD"))
    want = _dijkstra(_graph(spans), "IAD")
    assert set(tree) == set(want)
    worst = max(abs(tree[c]["d"] - want[c]) for c in want)
    assert worst < 1e-3


def test_reachability_matches_bfs(spans):
    def work(s):
        s.begin()
        try:
            return reachable_from(s, "IAD")
        finally:
            s.rollback()

    ours = engine().exclusive(work)
    codes = set(_bfs(_graph(spans), "IAD"))
    ids = {e["a"]: e["a_id"] for e in spans} | {e["b"]: e["b_id"] for e in spans}
    assert ours == {ids[c] for c in codes}


def test_any_shortest_hop_count_matches_bfs(spans):
    hops = run("""MATCH p = ANY SHORTEST (:LandingStation {code: 'IAD'})-[:OPTICAL_SPAN]->+(:LandingStation {code: 'DUB'})
                  RETURN length(p) AS hops""", read_only=True, track=False).rows[0]["hops"]
    assert hops == _bfs(_graph(spans), "IAD")["DUB"]


def test_search_leaves_no_scratch_state():
    engine().exclusive(lambda s: latency_search(s, "IAD", "DUB"))
    left = run("MATCH (n:LandingStation) WHERE n.__d IS NOT NULL OR n.__k IS NOT NULL RETURN count(n) AS n",
               read_only=True, track=False).rows[0]["n"]
    assert left == 0, "the rolled-back transaction must leave nothing behind"
