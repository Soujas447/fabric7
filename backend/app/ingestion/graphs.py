"""The small amount of in-memory graph code the importer needs, in plain Python.

Used only while topology.json is built from TeleGeography's geometry, before anything reaches
Relate: undirected adjacency, connected components, Dijkstra and a Kruskal spanning tree. Edge and
neighbour order is insertion order, and ties are broken by that order, so the import is
deterministic.
"""

from __future__ import annotations

import heapq
from itertools import count
from typing import Any, Hashable, Iterable, Iterator

Node = Hashable


class Graph:
    """Undirected graph with one attribute dict per node and one per edge, shared by both ends."""

    def __init__(self) -> None:
        self.nodes: dict[Node, dict[str, Any]] = {}
        self.adj: dict[Node, dict[Node, dict[str, Any]]] = {}

    def __contains__(self, n: Node) -> bool:
        return n in self.adj

    def add_node(self, n: Node, **attr: Any) -> None:
        if n not in self.adj:
            self.adj[n] = {}
            self.nodes[n] = {}
        self.nodes[n].update(attr)

    def add_nodes_from(self, ns: Iterable[Node]) -> None:
        for n in ns:
            self.add_node(n)

    def add_edge(self, u: Node, v: Node, **attr: Any) -> None:
        self.add_node(u)
        self.add_node(v)
        data = self.adj[u].get(v, {})
        data.update(attr)
        self.adj[u][v] = data
        self.adj[v][u] = data

    def add_edges_from(self, es: Iterable[tuple[Node, Node]]) -> None:
        for u, v in es:
            self.add_edge(u, v)

    def remove_edge(self, u: Node, v: Node) -> None:
        del self.adj[u][v]
        if u != v:
            del self.adj[v][u]

    def edge(self, u: Node, v: Node) -> dict[str, Any]:
        return self.adj[u][v]

    def edges(self) -> Iterator[tuple[Node, Node, dict[str, Any]]]:
        """Each undirected edge once, as (u, v, data), in node then neighbour insertion order."""
        seen: set[Node] = set()
        for u, nbrs in self.adj.items():
            for v, data in nbrs.items():
                if v not in seen:
                    yield u, v, data
            seen.add(u)

    def number_of_edges(self) -> int:
        return sum(1 for _ in self.edges())


def connected_components(g: Graph) -> Iterator[set[Node]]:
    """Components in the order of their first node."""
    seen: set[Node] = set()
    for start in g.adj:
        if start in seen:
            continue
        comp, frontier = {start}, [start]
        while frontier:
            nxt = []
            for v in frontier:
                for u in g.adj[v]:
                    if u not in comp:
                        comp.add(u)
                        nxt.append(u)
            frontier = nxt
        seen |= comp
        yield comp


def single_source_dijkstra(g: Graph, source: Node, weight: str) -> tuple[dict[Node, float], dict[Node, list[Node]]]:
    """Distance and one shortest path to every reachable node. On equal distances the first path found wins."""
    dist: dict[Node, float] = {}
    best: dict[Node, float] = {source: 0}
    paths: dict[Node, list[Node]] = {source: [source]}
    tie = count()
    heap: list[tuple[float, int, Node]] = [(0, next(tie), source)]
    while heap:
        d, _, v = heapq.heappop(heap)
        if v in dist:
            continue
        dist[v] = d
        for u, data in g.adj[v].items():
            nd = d + data.get(weight, 1)
            if u in dist:
                continue
            if u not in best or nd < best[u]:
                best[u] = nd
                heapq.heappush(heap, (nd, next(tie), u))
                paths[u] = paths[v] + [u]
    return dist, paths


def minimum_spanning_edges(g: Graph, weight: str) -> Iterator[tuple[Node, Node, dict[str, Any]]]:
    """Kruskal: edges by weight (stable, so ties keep edge order), skipping any that close a cycle."""
    parent: dict[Node, Node] = {}

    def root(x: Node) -> Node:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for u, v, data in sorted(g.edges(), key=lambda e: e[2].get(weight, 1)):
        ru, rv = root(u), root(v)
        if ru != rv:
            parent[ru] = rv
            yield u, v, data
