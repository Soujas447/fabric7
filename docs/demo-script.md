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
4. Open **Planet scan** and run it once, so the leaderboards are warm.
5. Open **Stress** and run it once (about 30 s), so the result is on screen when you get there.
6. Music, images and anything else in the video must be your own or used with permission; record your
   own voice-over. Upload to YouTube or Vimeo as **public or unlisted** (judges must not need a login).

## Script

| Time | Screen and action | Say |
|---|---|---|
| 0:00-0:10 | Incident start screen, globe turning. | "65,536 GPUs train one model across Ashburn and Dublin, synced every 45 milliseconds over subsea cables. One cut and every GPU stops." |
| 0:10-0:18 | Open the cable picker, pick **Dunant**. | "The real map: 603 cables, 1,790 landing stations, every switch, server and GPU behind them. 166,000 nodes in one embedded Relate graph. No database server." |
| 0:18-0:26 | **Cut Dunant**. Point at **Memory** and **Most like**. | "Relate remembers this cable failed before, and its vector index finds the most similar outage on another cable, and what saved it." |
| 0:26-0:48 | Agent set to the **LLM** (Claude or Gemini), **Restore training**. Speed up the wait in the edit. Narrate the four rows; point at the 11-hop panel. | "The model picks MCP tools on Relate. Who is hurt: one 11-hop Cypher pattern from the seabed to the GPU. A safe detour: a latency search in Cypher, in a transaction that is rolled back, avoiding Dunant's trench. An N-1 audit, then one ACID transaction moves the traffic." |
| 0:48-0:56 | Result screen, then **Under the hood ↑**. | "Fixed, committed to the store on disk, and every query is here with Relate's own engine time." |
| 0:56-1:06 | **Planet scan** → **Run again** (speed up 3x). | "What if every cable on Earth failed? Four store clones cut all 603, each a what-if transaction, measured and rolled back." |
| 1:06-1:16 | **Ask**, click "closest to Virginia Beach". The answer lights up the globe. | "Or just ask. The model writes Cypher, and Relate runs it only if EXPLAIN says it is a pure read." |
| 1:16-1:44 | **Stress** (already run). Read the headline, open **Cascading failures**, scroll the rounds. | "One clean cut is the easy case. Here four cables fail at once, two operators answer one alarm, plans go stale, a change crashes half-way, and every round cuts whatever the traffic just moved onto. Seven reroutes, then it refuses instead of breaking the budget. After every step Relate audits the books: 52 of 52 checks." |
| 1:44-2:00 | **Proof**. Read the headline. | "The same cut on a hash-checked snapshot in Relate, SQLite and DuckDB. Both SQL engines give up on the detour. Fabric7: a self-healing network, on Relate." |

## If something goes wrong on camera

- **The screen is stuck in a past state:** click Reset.
- **The model is slow:** a run takes 20 to 60 s. Speed it up in the edit, or pick Playbook.
- **The numbers differ from this script:** they are measured live and vary by machine. Say what the screen shows.
