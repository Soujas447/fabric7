# Fabric7: the 2-minute demo

The video opens with the problem and who has it, then shows the app solving it live. It has an English
caption track on YouTube as well as captions burned into the picture. It was recorded by a
Playwright script driving the real app at 1600x900, with a Kokoro TTS voice. Waits for the model or the
background proof are cut, and each cut is labelled on screen with its length. The app's own timers
("Fixed in 22.2 s", "Relate did the graph work in 3363 ms") stay visible, so no time is hidden.

## Before you record your own

1. Run `start.ps1` (Windows) or `./start.sh` and wait for http://localhost:3000.
2. Put `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` in `backend/.env` and restart the backend. The LLM agent and
   Ask on your own questions need it, and features that need a key must be shown working in the video.
3. Cut **MAREA**, fix it, **Reset**; then cut **Dunant**, fix it, **Reset**. The take you record then shows
   the **Memory** line (Dunant's own history) and the **Most like** line (the MAREA outage, by vector search).
4. Open **Stress** and run it once (under a minute), so the result is on screen when you get there.

## Script (1:58)

| Time | Screen | Narration |
|---|---|---|
| 0:00-0:34 | Five impact cards over the live globe | Every year, 150 to 200 undersea cables are damaged, mostly by anchors and fishing gear. In 2024, a sinking ship likely cut three Red Sea cables in one day; repairs took months. Train AI across regions and those cables carry it: one job, 65,536 GPUs, two countries. One cut stalls every GPU, while the network and AI teams watch different screens. Fabric7 is for the AI infrastructure and network teams who run that training, and their agents. |
| 0:34-0:51 | **Cut Dunant**; the cost counter and the **Memory** and **Most like** lines | One Relate graph holds 600 real cables and every switch, server and GPU above them. 65,536 GPUs stall, the cost starts counting, and Relate's vector search finds the closest past outage. |
| 0:51-1:08 | **Restore training** with the Gemini agent; the four steps fill in | Who is hurt, in one 11-hop query. A detour that avoids the cut cable's trench and has spare capacity. A check for any single weak point. Then one transaction moves the traffic. |
| 1:08-1:14 | **Fixed in 22.2 s**, then **Under the hood** | Most of that time was the model thinking. Every query Relate ran is here, with its timing. |
| 1:14-1:22 | **Ask**: "Which training jobs depend on cables landing at Virginia Beach?" | The model writes the query, and Relate runs it only if it is read-only. |
| 1:22-1:45 | **Stress**: Four cuts at once, Crash mid-change, Cascading failures | Four cables cut at once, one alarm sent to two operators, a change crashed halfway: nothing booked twice or left half done. It keeps cutting wherever the traffic moves, and when no safe path is left it says so. 52 of 52 checks pass. |
| 1:45-1:58 | **Proof**, then the end card (cut to restored, Relate's detour time, 52/52, 603 cables, repo link) | On the same data, SQLite and DuckDB give up on the detour; Relate answers in a fraction of a second. Training back in seconds, not when the repair ship arrives. |

Sources for the opening: ICPC (150-200 faults a year, mostly fishing and anchors); press reports on the
February 2024 Red Sea cuts (AAE-1, Seacom, EIG; the dragged anchor of the sinking Rubymar was the most likely
cause, and the last repair finished in July 2024). Links are in the README's "Why it matters".

## If something goes wrong on camera

- **The screen is stuck in a past state:** click Reset.
- **The model is slow or busy:** a run takes 20 to 60 s, and a busy model is retried. Cut the wait and say
  so on screen, or pick Playbook.
- **The numbers differ from this script:** they are measured live and vary by machine. Say what the screen shows.
