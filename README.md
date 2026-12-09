# Fabric7

**When an undersea cable breaks, Fabric7 gets a cross-region AI training job running again in seconds,
not after the repair ship arrives. Every step runs on one embedded Relate graph, from the seabed up to
the GPU.**

[2-minute video](https://youtu.be/PRvYABho6qM) · [run it in one command](#run-it) · [no key needed for the tour](#a-three-minute-tour-no-key-needed)

| | |
|---|---|
| **Problem** | A cable cut freezes every GPU in a synchronous training job, and the team that sees the cable alarm is not the team that sees the frozen job. |
| **What Fabric7 does** | It finds who is hurt, picks a detour that avoids the cut's shared trench and fits the latency budget, checks that the detour survives one more failure, then moves the traffic in one ACID transaction. |
| **Result** | The no-key Playbook agent restores training about 1.5 s after the cut; the Gemini agent takes 20 to 35 s, mostly model thinking. On the same snapshot, Relate finds the detour in well under a second (0.3 to 0.7 s across our runs); SQLite and DuckDB give up at their 10 s limit. 52 of 52 correctness checks hold under stress. |
| **Who uses it** | AI infrastructure and network operations teams, SREs, capacity planners, and the AI agents they run (six MCP tools). |

![The problem, what Fabric7 does about it, the measured results and who it is for](docs/impact.jpg)

## Why it matters

**Cables break all the time.** The International Cable Protection Committee counts roughly
[150 to 200 submarine cable faults a year](https://www.iscpc.org/news/media-enquiries/), mostly from
fishing gear and ships' anchors. On 24 February 2024 three Red Sea cables (AAE-1, Seacom and EIG) were cut
on the same day; the [most likely cause](https://www.datacenterknowledge.com/outages/houthi-sunk-ship-seen-as-likely-cause-of-severed-red-sea-cables)
was the dragged anchor of a sinking ship, and [the last repair finished in July](https://www.datacenterdynamics.com/en/news/subsea-cable-repairs-in-houthi-controlled-waters-in-the-red-sea-completed/).
A repair takes days to months, so the traffic has to move around the break in the meantime.

**Training is starting to ride on those cables.** The largest runs already span several data centres,
and cross-region training puts gradient traffic on long-haul and subsea links. Synchronous training
waits for its slowest link: when one link dies, every GPU in the job stops. Fabric7's modelled job is
65,536 GPUs in Ashburn and Dublin, syncing every 45 ms. Its stall cost is deliberately low, $18,420 an
hour (about $0.28 per GPU-hour); at $2 per GPU-hour the same stall would cost about $131,000 an hour.

**The data that would fix it is split.** The network team sees a cable alarm. The ML team sees a frozen
job. Nobody's tool knows which NCCL ring rides which tunnel over which cable through which trench.
Fabric7 keeps all of it in one graph, so "which jobs did this cut stall, and where can they go" is one
query, not a phone call between two teams.

### A real event, replayed on the real map

The modelled GPU cluster is not needed to see the problem. On the **Planet scan** screen, **Replay a real
event** cuts the three cables that failed in the Red Sea on 24 February 2024 (AAE-1, SEACOM and EIG) on
TeleGeography's map, in one Relate transaction that is measured and rolled back (2 to 3 s, nothing
written; `POST /api/replay/red-sea`). What the real map says:

| Measured | Result |
|---|---|
| Cut | 74 spans, 31 landing points |
| Mumbai → Marseille | 45.3 → 48.8 ms (+3.5 ms), now via SeaMeWe-4 and Hawk |
| Sihanoukville → Marseille | 69.3 → 73.7 ms (+4.4 ms) |
| Mumbai → Bude (UK) | 58.6 → 62.1 ms (+3.5 ms) |
| Cut off with no route left | Gibraltar (its only cable in the map is EIG) |
| Where the detours run | SeaMeWe-4, PEACE and 2Africa: the same Bab-el-Mandeb risk group as 13 cables |

The internet routed around the cut, a few milliseconds slower, as it did in 2024. The finding that matters
is the last row: the detours squeeze through the same strait, so a second anchor there would hit them too.
That is the question Fabric7 answers for every cut: not only "is there a route" but "does it share the
risk that just failed".

## Who it is for

| Who | What they get from Fabric7 |
|---|---|
| **AI infrastructure and ML platform teams** running multi-site training | The moment a cable fails: which jobs, rings, racks and GPUs stall, what it costs per hour, and a restore in seconds. |
| **Network operations (NOC)** for long-haul and subsea capacity | A detour that avoids the cut's shared trench, has headroom on every span, fits the jitter budget and survives one more failure, applied atomically or not at all. |
| **SREs and incident commanders** | Incident memory: has this cable failed before, what fixed it, which past outage on *another* cable looks most like this one (vector search), and median and p90 time to restore. |
| **Capacity and resilience planners** | The planet scan: every one of 603 cables cut once, ranked by stranded stations, lost Atlantic capacity and frozen GPUs. |
| **Anyone with a question** | Ask the graph in plain English; the model writes Cypher, and Relate runs it only if it is read-only. |
| **AI agents** | Six MCP tools over HTTP: `claude mcp add --transport http fabric7 http://localhost:8010/mcp`. |

## How it works

TeleGeography's real cable map is Layer 1; the switches, servers, NICs, GPUs, NCCL rings and jobs above
it are Layer 7. They live in one Relate store, and an agent answers four questions over MCP:

1. **Who is hurt?** One 11-hop Cypher pattern from the landing station to the GPU and its job.
2. **Where is a safe detour?** A latency search written in Cypher that excludes the cut cable's
   shared trench, needs spare capacity on every span and stays inside the jitter budget.
3. **Can the detour survive one more failure?** An N-1 audit that removes each relay station in turn.
4. **Move the traffic.** One ACID transaction reserves the spectrum, demotes backup traffic and
   rebinds the tunnels. Either all of it happens or none of it does.

Every outage is written back as incident memory, and Relate recalls it three ways: by words (a full-text
index), by likeness (a vector index over impact fingerprints, so a MAREA cut finds the Dunant outage and
the cable that saved it) and by time (`DATETIME`s and a `DURATION` per incident, aggregated into
time-to-restore percentiles).

A clean single cut is the easy case, so the **Stress** screen breaks things on purpose. It cuts four
cables at the same instant, sends the same alarm to two operators, lets plans go stale before they are
applied, crashes a change half-way through, and keeps cutting whatever the traffic moves onto. It then
audits the graph: no span over-reserved, every reservation backed by a tunnel, no outage hidden, and
latency and trench constraints respected (52 of 52 checks; [details](#stress-operational-realism)).

![Fabric7](docs/screenshot.jpg)

## Run it

You need Python 3.11+ and Node 20.9+. You do **not** need Docker or a database server: Relate is
embedded in the backend process (`pip install relate-db`).

```bash
./start.sh                                               # macOS / Linux (or: bash start.sh)
powershell -ExecutionPolicy Bypass -File .\start.ps1     # Windows
```

The script installs both sides, then starts the API on http://localhost:8010 and the app on
http://localhost:3000. The graph is ready at once: the repo ships a clean Relate store in
`data/snapshot/fabric7` (6 MB, 166,264 nodes, 260,802 relationships), and the first start copies it to
`data/store/fabric7`, so the snapshot itself is never written to. The first run still takes a few minutes
for the Python and Node packages; later runs start in seconds. Both servers listen on localhost only, so
nothing is exposed to your network. On a slow connection, if installing a package times out, the script
stops and says so: run it again and it picks up where it left off.

### A three-minute tour (no key needed)

1. **Incident**: press **Cut Dunant**. The panel shows the 65,536 stalled GPUs and the cost so far. A fresh
   store has no history, so memory appears from the second outage on: after a MAREA fix, a Dunant cut
   finds that outage as the closest match (vector search), and repeat cuts recall the cable's own past
   (full-text).
2. Under **Agent**, choose **Playbook** (or the LLM agent if you added a key) and press **Restore
   training**. Then open **Under the hood** at the bottom right: every Cypher statement, its parameters
   and Relate's own engine time.
3. **Stress**: press **Run the stress test** (under a minute). Open any scenario to see what was cut, what
   was refused and why, and the invariants checked on the graph afterwards.
4. **Proof**: press **Prove it on this cut** for the same questions in Relate, SQLite and DuckDB on one
   hash-checked snapshot.
5. **Planet scan**: press **Replay a real event** for the Red Sea cuts of 24 February 2024 on the real
   map (about 2 s, rolled back). Or press **Run the planet scan** to cut all 603 cables one at a time in rolled-back
   transactions.
6. **Ask**: click an example question. Without a key, the examples run hand-written Cypher through the
   same read-only check; your own questions need a model key.

### Look at the graph without starting the app

The snapshot is a plain Relate directory store, so `pip install relate-db` is enough to query it:

```python
import shutil, tempfile, relate

store = shutil.copytree("data/snapshot/fabric7", tempfile.mkdtemp() + "/fabric7")  # a copy keeps the snapshot pristine
db = relate.Database(store)
print(db.node_count(), "nodes,", db.relationship_count(), "relationships")
res = db.execute("""
    MATCH (c:CableSystem {id: 'dunant'})<-[:CARRIED_BY]-(t:LogicalTunnel)
          <-[:USES_TUNNEL]-(:NCCL_Ring)<-[:COORDINATES]-(j:TrainingJob)
    RETURN DISTINCT j.name AS job, j.gpu_count AS gpus, t.id AS tunnel
""")
print(res.data)  # Llama-4 400B MoE pretrain, 65,536 GPUs, on tun_iad_dub_pri
```

`python -m scripts.build_snapshot` (from `backend/`) rebuilds the snapshot from `data/graph/topology.json`.
Delete `data/snapshot/` and the app builds the store from that file instead (about 20 s).

<details><summary>Manual steps</summary>

```bash
cd backend
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                # optional: add a model key, see below
uvicorn app.main:app --port 8010                    # copies data/snapshot/fabric7 into data/store on first start

cd ../frontend
npm ci && npm run build && npm start                # http://localhost:3000
```

Containers: `docker compose up --build`. The store lives in a named volume.
</details>

### Model keys (bring your own)

The Playbook agent, cable cuts, the planet scan and the proof need **no key**. A key turns on the
**LLM agent**, where the model chooses the MCP tools itself, and **Ask the graph** for your own questions
(text to Cypher; the example questions work without one). A busy or rate-limited model is retried. Put
**one** key in `backend/.env`; never commit that file.

| Provider | Variable in `backend/.env` | Default model | Override |
|---|---|---|---|
| Anthropic | `ANTHROPIC_API_KEY` | `claude-opus-5-5` | `FABRIC7_ANTHROPIC_MODEL` |
| Google | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) | `gemini-2.5-flash` | `FABRIC7_GEMINI_MODEL` |

The provider follows whichever key is present. If you set both, choose one with
`FABRIC7_LLM_PROVIDER=anthropic|gemini`. Restart the backend after you change `.env`.

## How Fabric7 uses Relate

Relate is the only datastore. A fresh store holds 166,264 nodes and 260,802 relationships in a 7 MB directory
store at `data/store/fabric7`, opened in-process.

**Mode: directory.** Incidents, reroutes and capacity reservations must survive a restart, so the graph is a
persistent directory store rather than an in-memory one. A directory is also easy to copy, so Fabric7 clones it
into sandboxes for the planet scan, the SQL proof and the stress test without touching the live graph. A clean copy
of the store is committed at `data/snapshot/fabric7`; the app copies it to `data/store/fabric7` on first start
and works there, and the app's store panel and **Under the hood** show its path, size, labels and indexes.

| Relate capability | What Fabric7 does with it | Where |
|---|---|---|
| **Embedded store, one writer** | One engine thread owns the `relate.Database`; every caller queues work to it, so there is never a lock clash. | [backend/app/core/database.py](backend/app/core/database.py) |
| **Multi-hop Cypher 25 patterns** | Blast radius: `LANDS → CARRIED_BY → TERMINATES_AT → FEEDS ×4 → HAS_NIC → ATTACHED_TO → MEMBER_OF → COORDINATES`, seabed to GPU in one pattern. | [mcp_server/tools/blast_radius.py](mcp_server/tools/blast_radius.py) |
| **Transactions as an algorithm's scratchpad** | Relate has no algorithm library, so the weighted shortest path is a series of Bellman-Ford rounds in plain Cypher. The rounds write distance and predecessor onto nodes inside a transaction that is **rolled back**, so the working state never reaches the store. Constraints (trench, headroom, banned cables and stations, latency ceiling) apply during the search, not after it. The result matches a textbook Dijkstra exactly. | [backend/app/core/paths.py](backend/app/core/paths.py) |
| **GQL path selectors** | `ANY SHORTEST (e)-[:OPTICAL_SPAN]->+(core)` decides which stations a cut strands; Ask answers hop-count questions with `SHORTEST`. | [paths.py](backend/app/core/paths.py), [resilience_scan.py](backend/app/services/resilience_scan.py) |
| **ACID writes with rollback** | Spectrum reallocation is one explicit transaction: a stale-plan guard, giving back the tunnel's previous detour, reserving every hop, demoting backup traffic and rebinding tunnels. If any hop is gone or lacks headroom, or the tunnels were already restored by someone else, the whole transaction is rolled back and nothing moves. The Stress screen crashes it half-way on purpose and checks that the store hashes back to exactly where it was. | [mcp_server/tools/spectrum_allocator.py](mcp_server/tools/spectrum_allocator.py) |
| **What-if transactions** | The planet scan cuts all 603 cables. Each cut is a transaction that measures the damage (stranded stations, GPUs, transatlantic capacity) and is then rolled back. | [backend/app/services/resilience_scan.py](backend/app/services/resilience_scan.py) |
| **A store is a directory** | Sandboxes are store clones: flush, copy the directory, then open it on its own engine thread. The scan runs four in parallel; the proof cuts the cable in a clone; the stress test breaks a clone six ways. | `Engine.clone_to` in [database.py](backend/app/core/database.py) |
| **Full-text indexes + `SEARCH`** | Incident memory (`incident_notes`) feeds the agent's `recall_incident_memory` tool and the store panel. Ask grounds station and cable names (`station_names`, `cable_names`) before the model writes Cypher. | [mcp_server/tools/memory.py](mcp_server/tools/memory.py), [ask_graph.py](backend/app/services/ask_graph.py) |
| **Vector index + vector `SEARCH`** | Each incident gets an 8-dimension impact fingerprint, computed **inside Relate with Cypher arithmetic** from where the cable lands (mean of its stations on the unit sphere), its capacity and length, the GPUs frozen and whether gradient sync rode on it. A `VECTOR INDEX` (cosine) over the fingerprints lets a new cut find past outages on *other* cables that hurt the cluster the same way: `SEARCH i IN (VECTOR INDEX incident_fingerprint FOR fingerprint LIMIT …)`. The blast radius reports them, the agent gets a sixth MCP tool, `find_similar_incidents`, and the incident screen shows the closest one. Old incidents are backfilled on start by the same statement. | [mcp_server/tools/memory.py](mcp_server/tools/memory.py), [blast_radius.py](mcp_server/tools/blast_radius.py) |
| **Temporal types** | Every incident stores `cut_at` and `fixed_at` as `DATETIME`s and `time_to_restore = duration.between(cut_at, fixed_at)` as a `DURATION`. The store panel's median, p90 and mean time to restore are one aggregate: `avg()` and `percentileCont()` over those durations. | [mcp_server/tools/memory.py](mcp_server/tools/memory.py) |
| **Geospatial points** | Stations carry `point({latitude, longitude})` with a `POINT INDEX`. A cut reports the nearest stations to the fault with `point.distance`. | [import_telegeography.py](backend/app/ingestion/import_telegeography.py), [chaos_engine.py](backend/app/services/chaos_engine.py) |
| **`EXPLAIN` and `query_type`** | Model-written Cypher is planned first and refused unless Relate classifies it as a pure read (`'r'`). `read_only=True` anywhere in the code is enforced the same way, inside a transaction that is always rolled back. | [ask_graph.py](backend/app/services/ask_graph.py), [database.py](backend/app/core/database.py) |
| **Introspection** | `CALL dbms.components()`, `SHOW INDEXES`, `node_count()`, `relationship_count()` drive the live store panel (`GET /api/store`). Ask the graph builds its prompt from `CALL db.schema.nodeTypeProperties()` and `db.schema.relTypeProperties()`, so the model always sees the exact labels, properties and types in the store. | [routes.py](backend/app/api/routes.py), [ask_graph.py](backend/app/services/ask_graph.py) |
| **Segment housekeeping** | Relate writes immutable Parquet segments. At start and shutdown Fabric7 flushes, then deletes the segments the manifest no longer references, so the store stays at its real size. | `Engine.vacuum` in [database.py](backend/app/core/database.py) |

Every statement goes through one function, which classifies it by capability and records Relate's own
`elapsed_ms`. The bar at the bottom of the app shows that live, and **Under the hood** shows the exact
Cypher, parameters and engine time for every step.

### MCP

The six tools are served by one FastMCP server:

- `trace_severed_blast_radius`
- `compute_optimal_optical_detour`
- `audit_secondary_choke_points`
- `execute_spectrum_reallocation`
- `recall_incident_memory` (full-text)
- `find_similar_incidents` (vector search)

It is reachable three ways:

- **In process**, over the MCP SDK's in-memory transport. Fabric7's own Claude and Gemini agents
  discover and call the tools through the full protocol this way.
- **Streamable HTTP** at `http://localhost:8010/mcp` while the backend runs. For example:
  `claude mcp add --transport http fabric7 http://localhost:8010/mcp`
- **stdio**, with `python -m mcp_server.server` when the backend is stopped. A Relate store has a
  single writer, so the standalone server and the backend cannot both open it.

## The five screens

- **Incident**: pick any of the 603 cables, cut it, and let the agent restore it. The globe shows the
  dark cable and the new route; the panel shows the 11-hop pattern.
- **Planet scan**: every cable on Earth fails once, ranked three ways: by stranded stations, by lost
  Atlantic capacity and by frozen GPUs. **Replay a real event** re-runs the Red Sea cuts of 24 February
  2024 (see "A real event, replayed" above).
- **Ask**: plain-English questions become read-only Cypher, and the answers light up the globe.
- **Proof**: Fabric7 clones the store, cuts the chosen cable, and answers the agent's two questions in
  Relate, SQLite and DuckDB on the same snapshot. All three copies are SHA-256 checked as identical
  and the answers are compared. Both SQL engines run the same SQL with a 10 s limit. DuckDB is about
  as fast as Relate on the "who is hurt" joins, but both SQL engines give up on the detour, a
  recursive CTE with no hop limit. The headline uses the smaller of the two speedups.
- **Stress**: six operational failure scenarios on a cloned store, audited against the graph (below).

## Stress: operational realism

Does restoration stay correct when failures pile up, plans go stale and processes die? The stress test
(`POST /api/stress`, the **Stress** screen, [stress_test.py](backend/app/services/stress_test.py)) runs
on a clone of the store, so the live demo is never touched. "Operators" use the agent's real MCP tool
functions (blast radius, detour, reallocation). Unlike the demo playbook, they restore every traffic
class and replan when a reallocation is rejected. Several run at once on separate threads.

| Scenario | What happens | What must hold |
|---|---|---|
| Four cuts at once | Dunant, MAREA, Amitie and Havfrue/AEC-2 cut in the same instant; four operators plan on the same view, then apply together | every class restored, nothing over-booked |
| Duplicate alarm | Two operators fix the same Dunant cut at once | applied once; the second is refused as `REJECTED_STALE_PLAN` |
| Stale capacity | Another tenant takes the headroom between planning and applying | rejected in the transaction, no trace left, replanned |
| Stale topology | The planned detour is itself cut before it is applied | rejected (hop gone), no trace left, new route avoids both cuts |
| Crash mid-change | The process dies after reserving spectrum and rebinding tunnels, before commit | store hash identical to before; a retry restores |
| Cascading failures | Each round cuts every cable the gradient tunnel rides now | rerouted 7 times over 20 cut cables, then refused (best route 81.5 ms against a 50.1 ms budget) and reported down |

After every scenario (and every cascade round) the graph itself is audited:
- **No oversubscription:** no span below zero headroom.
- **The ledger balances:** on every span, the capacity taken equals the bandwidth of the tunnels routed over it.
- **No hidden outage:** the tunnels on severed glass are exactly the ones reported down.
- **Latency and trench:** every moved tunnel is within its jitter budget, and every detour avoids the failed cable's risk group.
- **Wiring:** `CARRIED_BY` matches each tunnel's route.
- **Recovery:** each reset hashes back to the baseline.

The ledger check found a real bug. A tunnel that moved off a detour which had failed in turn kept its
old reservation, so in the cascade 56 spans ended up over-counted. Reallocation now gives the previous
detour back in the same transaction, and refuses tunnels that are no longer on severed glass, so a
duplicate alarm cannot book capacity twice.

What it does not model: optical impairments and ROADM timing (the ROADM payload is simulated),
telemetry that is wrong rather than late, or more than one cluster pair competing for the ocean.

## Architecture

```
frontend/   Next.js 16 + React 19, react-three-fiber globe, zustand; one websocket for live events
backend/    FastAPI on :8010
  app/core/database.py      the Relate engine thread, transactions, clones, read-only gate, vacuum
  app/core/paths.py         latency search and reachability in Cypher
  app/ingestion/            TeleGeography → topology.json → Relate store; the modelled fabric (Layer 2-7)
  app/services/             chaos engine, planet scan, live proof, stress test, Ask the graph and its eval
mcp_server/   FastMCP server, the six tools, the Playbook / Claude / Gemini agent runners
data/         TeleGeography data (CC BY-NC-SA 3.0), derived topology; the store is created in data/store/
```

## Tests

```bash
cd backend
pytest -q              # 182 tests: API end to end, scenarios, stress, MCP, read-only gate, and Cypher algorithms against textbook Dijkstra and BFS
pytest -q -m slow      # plus the full 603-cable planet scan
```

`tests/test_algorithms.py` checks the Cypher latency search, the single-source latency tree,
reachability and `ANY SHORTEST` against a plain-Python Dijkstra and breadth-first search on the same
edges. The backend has no graph library besides Relate.

## Data and licences

- **Code:** MIT ([LICENSE](LICENSE)).
- **Cable and landing-station data:** © TeleGeography, from the
  [Submarine Cable Map](https://www.submarinecablemap.com), under CC BY-NC-SA 3.0 (see
  [data/LICENSE-DATA.md](data/LICENSE-DATA.md)).
- **Modelled:** the AI cluster above the cables (campuses, switches, GPUs, jobs, traffic) and each
  cable's capacity by era. It is labelled as modelled in the app.

### What is real and what is modelled

| Part | Source |
|---|---|
| 603 cables, 1,790 landing stations, which cables land where, routes | TeleGeography's public map |
| Span latency | Computed from each route's length at the speed of light in fibre (4.897 µs/km) |
| Shared trenches (risk groups) | Derived: cables landing on the same shallow shelf (for example Virginia Beach) or passing a named choke point (for example Gibraltar) share one; otherwise one per cable |
| Cable capacity | Modelled by build year (newer cables carry more) |
| Campuses, halls, racks, switches, 75,776 GPUs, NCCL rings, jobs | Modelled as a standard leaf-spine fabric |
| Gradient sync every 45 ms with a 12 ms jitter budget | Modelled targets for a cross-region training job |

The algorithms do not depend on the modelled numbers: change them in `data/graph/topology.json` or the
seed scripts and the same Cypher finds the impact and the detour.

## Use of AI tools

Fabric7 was built with help from AI coding assistants, including Claude Code. They were used for code
generation, refactoring, writing tests and drafting documentation. Every design decision, number and
claim in this repository was checked by running the code: the test suite, the live proof and the
end-to-end runs. At runtime the optional LLM agent and Ask the graph call Claude or Gemini with the
judge's own key, as described above. The demo video's narration voice was generated with Kokoro TTS
(Apache-2.0), and the screen recording was made by a Playwright script driving the live app; it has no
music or third-party footage.
