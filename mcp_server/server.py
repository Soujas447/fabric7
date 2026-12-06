"""Fabric7 MCP server: the restoration tools over the embedded Relate store.

The same FastMCP server is reachable three ways:

* in-process, over the MCP SDK's in-memory transport: how Fabric7's own Gemini and Claude agents
  discover and call the tools (mcp_server.connect), with the full MCP protocol in between;
* over streamable HTTP at http://localhost:8010/mcp while the backend runs, so Claude Code, Claude
  Desktop or any MCP client can drive the live demo;
* standalone over stdio, `python -m mcp_server.server`, when the backend is not running (a Relate
  store has one writer, so the standalone server and the backend cannot both open it).
"""

from __future__ import annotations

import argparse
from functools import partial
from typing import Any

import anyio

import mcp_server  # noqa: F401 - puts backend/ on sys.path
from mcp.server.fastmcp import FastMCP

from mcp_server import tools


async def _off_loop(fn, *args) -> dict[str, Any]:
    """Run a tool on a worker thread: it waits on the Relate engine thread, never on the event loop."""
    return await anyio.to_thread.run_sync(partial(fn, *args))

mcp = FastMCP(
    "fabric7",
    instructions=(
        "Cross-layer optical restoration tools for a geo-distributed AI supercluster. One embedded Relate "
        "graph holds TeleGeography's subsea cables and landing stations (Layer 1) joined to training jobs, "
        "NCCL rings, logical tunnels and every GPU behind them (Layer 7). Typical order: "
        "trace_severed_blast_radius -> compute_optimal_optical_detour -> audit_secondary_choke_points -> "
        "execute_spectrum_reallocation. recall_incident_memory searches past outages by words; "
        "find_similar_incidents finds past outages with the same impact profile by vector search."
    ),
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
)


@mcp.tool()
async def trace_severed_blast_radius(cable_id: str) -> dict[str, Any]:
    """Trace the upward blast radius of a severed subsea cable into Layer 7: affected training jobs, NCCL rings
    and logical tunnels, every GPU behind the cut (one 11-hop Cypher pattern from seabed to GPU), the compromised
    Shared Risk Link Group, other tunnels that share it, and what the graph remembers about this cable's past
    failures. cable_id is a cable system id such as 'dunant'."""
    return await _off_loop(tools.trace_severed_blast_radius, cable_id)


@mcp.tool()
async def compute_optimal_optical_detour(
    src_station_code: str,
    dst_station_code: str,
    required_bandwidth_tbps: float,
    max_latency_ceiling_ms: float,
    excluded_srlg_id: str,
) -> dict[str, Any]:
    """Lowest-latency optical route between two stations that avoids excluded_srlg_id, has
    required_bandwidth_tbps of headroom on every span and stays under max_latency_ceiling_ms. The search runs
    as Cypher inside a rolled-back Relate transaction with the constraints applied during the search. Returns the
    best route plus fallbacks, each computed with one more cable of the best route removed."""
    return await _off_loop(tools.compute_optimal_optical_detour, src_station_code, dst_station_code,
                           required_bandwidth_tbps, max_latency_ceiling_ms, excluded_srlg_id)


@mcp.tool()
async def audit_secondary_choke_points(
    station_codes: list[str],
    src_station_code: str = "IAD",
    dst_station_code: str = "DUB",
    max_latency_ceiling_ms: float = 1e9,
    excluded_srlg_id: str = "",
    required_bandwidth_tbps: float = 0.0,
) -> dict[str, Any]:
    """N-1 audit of a candidate detour: for each intermediate station, the best route left if that station also
    fails, under the same constraints. CRITICAL = no route survives (a single point of failure), ELEVATED = a route
    survives with under 2 ms of the latency budget left, NOMINAL otherwise."""
    return await _off_loop(tools.audit_secondary_choke_points, station_codes, src_station_code, dst_station_code,
                           max_latency_ceiling_ms, excluded_srlg_id, required_bandwidth_tbps)


@mcp.tool()
async def execute_spectrum_reallocation(
    hop_sequence: list[dict],
    spectrum_slice_tbps: float,
    traffic_class: str,
    tunnel_ids: list[str] | None = None,
) -> dict[str, Any]:
    """In one ACID transaction: reserve spectrum_slice_tbps on every hop ({from, to, cable} objects), demote
    BULK_BACKUP tunnels sharing those cables, and rebind tunnel_ids onto the new route. All or nothing. Returns a
    simulated flex-grid ROADM configuration payload."""
    return await _off_loop(tools.execute_spectrum_reallocation, hop_sequence, spectrum_slice_tbps, traffic_class,
                           tunnel_ids)


@mcp.tool()
async def recall_incident_memory(query: str, limit: int = 5) -> dict[str, Any]:
    """Full-text search over every outage Fabric7 has resolved (Relate SEARCH on the incident memory), with the
    cable that failed and the cables traffic moved onto. query is plain words, e.g. 'dunant' or 'havfrue'."""
    return await _off_loop(tools.recall_incident_memory, query, limit)


@mcp.tool()
async def find_similar_incidents(cable_id: str, gpus_affected: int = 0, gradient_sync: bool = False,
                                 limit: int = 3) -> dict[str, Any]:
    """Past outages on OTHER cables that hurt the cluster the same way as a cut of cable_id: a vector search
    (Relate VECTOR INDEX) over impact fingerprints computed in Cypher from where the cable lands, its capacity
    and length, the GPUs frozen and whether gradient sync rode on it. Each precedent says which cables saved it
    and how long the fix took. Take gpus_affected and gradient_sync from trace_severed_blast_radius."""
    return await _off_loop(tools.find_similar_incidents, cable_id, gpus_affected, gradient_sync, limit)


def main() -> None:
    ap = argparse.ArgumentParser(description="Fabric7 MCP server (stdio by default)")
    ap.add_argument("--http", action="store_true", help="serve streamable HTTP instead of stdio")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    from app.services.bootstrap import ensure_ready

    ensure_ready()
    if args.http:
        mcp.settings.port = args.port
        mcp.run(transport="streamable-http")
    else:
        mcp.run()


if __name__ == "__main__":
    main()
