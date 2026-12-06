# Fabric7: 2-minute demo script

Record at 1600x900 or larger, one browser tab only (every open tab shares the demo state). Keep the
whole video under 2:00.

## Before you record

1. Run `start.ps1` (Windows) or `./start.sh` and wait for http://localhost:3000.
2. To show the LLM agent, put `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` in `backend/.env` first. Without
   a key the Playbook runs the same tools; skip the 0:30 line about the model.
3. Rehearse once: cut **MAREA**, fix it, click **Reset**; then cut Dunant, fix it, click **Reset**. Both fixes
   are stored in incident memory, so the take you record shows the **Memory** line (Dunant's own history)
   and the **Most like** line (the MAREA outage, found by vector search).
4. Open **Planet scan** and run it once, so the leaderboards are warm.

## Script

| Time | Screen and action | Say |
|---|---|---|
| 0:00-0:12 | Incident start screen, globe turning. | "65,536 GPUs train one model across Ashburn and Dublin, synced every 45 milliseconds over subsea cables. One cut and every GPU stops." |
| 0:12-0:22 | Open the cable picker, type "kafos" to show search, pick **Dunant**. | "This is the real map: 603 cables, 1,790 landing stations, and every switch, server and GPU behind them. 166,000 nodes in one embedded Relate graph. No database server." |
| 0:22-0:32 | **Cut Dunant**. The cost counter rolls. Point at **Memory**. | "An anchor drag cuts Dunant. Relate remembers this cable has failed before, and its vector index finds the most similar outage on another cable, and what saved it." |
| 0:32-0:58 | **Restore training**. Narrate the four rows as they fill in; point at the 11-hop pattern panel. | "The agent calls four MCP tools on Relate. Who is hurt: one 11-hop Cypher pattern from the seabed to the GPU. 32,768 GPUs, 4,096 servers, 1,024 racks. A safe detour: a latency search written in Cypher, run inside a transaction that is rolled back, with MAREA excluded because it shares Dunant's trench. Then an N-1 audit, and one ACID transaction moves the traffic." |
| 0:58-1:08 | Result screen: **Fixed in ~1 s**, three numbers. | "Fixed in about a second, 7.7 milliseconds faster than before, and committed to the store on disk." |
| 1:08-1:15 | Click **Under the hood ↑**. Point at the Cypher, then the store panel. | "Every query is here with Relate's own engine time, and the store itself: 29 indexes, full-text, vector and geospatial." |
| 1:15-1:28 | **Planet scan** → **Run again** (speed up 3x in the edit). | "What if every cable on Earth failed? Fabric7 clones the store four times and cuts all 603 cables, each one a what-if transaction, measured and rolled back. KAFOS strands nine landing stations." |
| 1:28-1:48 | **Stress**, already run (it takes about 30 s; run it before recording). Read the headline, then open **Cascading failures** and scroll the rounds. | "One clean cut is the easy case. Here four cables fail at once, two operators answer the same alarm, plans go stale, a change crashes half-way, and every round cuts whatever the traffic just moved onto. Seven reroutes, then it refuses instead of breaking the latency budget. After every step Relate audits the books: 52 of 52 checks, nothing double-booked, no hidden outage." |
| 1:48-2:00 | **Proof**. Read the headline. | "The same cut, on the same hash-checked snapshot, in Relate, SQLite and DuckDB. Both SQL engines give up on the detour after ten seconds. Fabric7: a self-healing network, on Relate." |

*Ask the graph is left out of the two minutes to make room for Stress; show it if you have time to spare.*

## If something goes wrong on camera

- **The screen is stuck in a past state:** click Reset.
- **The model is slow:** a run takes 20 to 60 s. Speed it up in the edit, or pick Playbook.
- **The numbers differ from this script:** they are measured live and vary by machine. Say what the screen shows.
