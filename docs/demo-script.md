# Fabric7: 2-minute demo script

Record at 1600x900 or larger, one browser tab only (every open tab shares the demo state). Keep the
whole video under 2:00.

## Before you record

1. Run `start.ps1` (Windows) or `./start.sh` and wait for http://localhost:3000.
2. Put `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` in `backend/.env` first. **This is required for the video:**
   the rules say features that need a key must be shown working in the demo, and the LLM agent and Ask
   both need one. Restart the backend after adding it.
3. Rehearse once: cut **MAREA**, fix it, click **Reset**; then cut Dunant, fix it, click **Reset**. Both fixes
   are stored in incident memory, so the take you record shows the **Memory** line (Dunant's own history)
   and the **Most like** line (the MAREA outage, found by vector search).
4. Open **Stress** and run it once (about 30 s), so the result is on screen when you get there.
5. Music, images and anything else in the video must be your own or used with permission; record your
   own voice-over. Upload to YouTube or Vimeo as **public or unlisted** (judges must not need a login).

## Script

| Time | Screen and action | Say |
|---|---|---|
| 0:00-0:10 | Incident screen, globe turning. Pick **Dunant**. | "65,536 GPUs train one model across Ashburn and Dublin, synced every 45 milliseconds over subsea cables. All of it, from the seabed to the GPU, is one embedded Relate graph." |
| 0:10-0:15 | **Cut Dunant**. Point at **Most like**. | "An anchor cuts Dunant. Relate's vector index recalls the most similar past outage." |
| 0:15-0:40 | Agent on **LLM**, **Restore training**. Cut the wait in the edit; point at the rows as they fill. | "The model drives four MCP tools on Relate. Who is hurt: one 11-hop Cypher pattern. A detour: a latency search that avoids Dunant's trench, inside a rolled-back transaction. Then one ACID transaction reserves the spectrum and moves the traffic. Fixed in about a second." |
| 0:40-0:48 | **Ask**: click "closest to Virginia Beach". | "Ask in plain English; Relate runs the Cypher only if EXPLAIN says it is a read." |
| 0:48-1:40 | **Stress** (already run). Hold on the headline, then open each row as you name it; end on **Cascading failures**, scrolling the rounds. | "But does it stay correct when operations get messy? **Concurrent failures**: four cables cut in the same instant, four operators racing for capacity. **Stale telemetry**: a plan whose capacity is taken, or whose detour is cut, before it lands. Relate's transaction rejects it and leaves no trace. A duplicate alarm is booked once. A **crash** half-way through a change rolls back to the exact same hash. And **real constraints**: every round cuts whatever the traffic just moved onto. Seven reroutes, then it refuses rather than break the 50-millisecond budget, and reports the outage. After every step Relate audits the books: no span over-reserved, every reservation backed by a tunnel. 52 of 52. It even caught a capacity leak in our own code." |
| 1:40-2:00 | **Proof**. Read the headline. | "And on the same snapshot, SQLite and DuckDB give up on the detour. Fabric7: self-healing AI networks, on Relate." |

*The planet scan is left out of the two minutes so Stress gets 50 seconds; the README covers it.*

## If something goes wrong on camera

- **The screen is stuck in a past state:** click Reset.
- **The model is slow:** a run takes 20 to 60 s. Speed it up in the edit, or pick Playbook.
- **The numbers differ from this script:** they are measured live and vary by machine. Say what the screen shows.
