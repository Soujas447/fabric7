# Fabric7: 2-minute demo script

Record at 1600x900 or larger, one browser tab only (every open tab shares the demo state). Keep the
whole video under 2:00; the narration runs about 1:50, so the video ends near 1:55.

## Before you record

1. Run `start.ps1` (Windows) or `./start.sh` and wait for http://localhost:3000.
2. Put `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` in `backend/.env` first. **This is required for the video:**
   the rules say features that need a key must be shown working in the demo, and the LLM agent and Ask
   both need one. Restart the backend after adding it.
3. Rehearse once: cut **MAREA**, fix it, click **Reset**; then cut Dunant, fix it, click **Reset**. Both fixes
   are stored in incident memory, so the take you record shows the **Memory** line (Dunant's own history)
   and the **Most like** line (the MAREA outage, found by vector search).
4. Open **Stress** and run it once (under a minute), so the result is on screen when you get there.
5. Music, images and anything else in the video must be your own or used with permission; record your
   own voice-over. Upload to YouTube or Vimeo as **public or unlisted** (judges must not need a login).

## Script

| Time | Screen and action | Say |
|---|---|---|
| 0:00-0:11 | Incident screen, globe turning. Pick **Dunant**. | "Sixty-five thousand GPUs train one model across Ashburn and Dublin, synced every 45 milliseconds over subsea cables. All of it, from the seabed to the GPU, lives in one embedded Relate graph." |
| 0:11-0:17 | **Cut Dunant**. Point at **Most like**. | "An anchor drags through Dunant. Relate's vector index recalls the most similar past outage, and what saved it." |
| 0:17-0:42 | Agent on **LLM**, **Restore training**. Cut the wait in the edit; point at the rows as they fill. | "The model drives four MCP tools on Relate. Who is hurt: one 11-hop Cypher pattern. Where to go: a latency search that avoids Dunant's trench, run inside a transaction that is rolled back. Then one ACID transaction reserves the spectrum and moves the traffic. Fixed in about a second." |
| 0:42-0:50 | **Ask**: click "closest to Virginia Beach". | "Or ask in plain English. The model writes Cypher, and Relate runs it only if EXPLAIN says it is a read." |
| 0:50-1:42 | **Stress** (already run). Hold on the headline, open each row as you name it, end on **Cascading failures** scrolling the rounds. | "But does it stay correct when operations get messy? Concurrent failures: four cables cut in the same instant, four operators racing for the same capacity. Stale telemetry: a plan whose headroom is taken, or whose detour is cut, before it lands. Relate's transaction rejects it and leaves no trace. A duplicate alarm is booked exactly once. A crash half-way through a change rolls back to the identical hash. And real network constraints: every round cuts whatever the traffic just moved onto. Seven reroutes across twenty dead cables, then it refuses rather than break the 50-millisecond budget, and reports the outage honestly. After every step, Relate audits the books: no span over-reserved, every reservation backed by a tunnel. 52 of 52 checks. It even caught a capacity leak in our own code." |
| 1:42-1:55 | **Proof**. Read the headline. | "And on the same hash-checked snapshot, SQLite and DuckDB give up on the detour. Fabric7: self-healing AI networks, on Relate." |

*The planet scan is left out of the two minutes so Stress gets 50 seconds; the README covers it.*

## If something goes wrong on camera

- **The screen is stuck in a past state:** click Reset.
- **The model is slow:** a run takes 20 to 60 s. Speed it up in the edit, or pick Playbook.
- **The numbers differ from this script:** they are measured live and vary by machine. Say what the screen shows.
