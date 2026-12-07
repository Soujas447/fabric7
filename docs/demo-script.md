# Fabric7: the 2-minute demo

The video opens with the problem and who has it, then shows the app solving it live. It has an English
caption track on YouTube as well as captions burned into the picture. It was recorded by a
Playwright script driving the real app at 1600x900, with a Kokoro TTS voice. Waits for the model or the
background proof are cut, and each cut is labelled on screen with its length. The app's own timers
("Fixed in 26.9 s", "Relate did the graph work in 1141 ms") stay visible, so no time is hidden.

## Before you record your own

1. Run `start.ps1` (Windows) or `./start.sh` and wait for http://localhost:3000.
2. Put `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` in `backend/.env` and restart the backend. The LLM agent and
   Ask on your own questions need it, and features that need a key must be shown working in the video.
3. Cut **MAREA**, fix it, **Reset**; then cut **Dunant**, fix it, **Reset**. The take you record then shows
   the **Memory** line (Dunant's own history) and the **Most like** line (the MAREA outage, by vector search).
4. Open **Stress** and run it once (under a minute), so the result is on screen when you get there.

## Script (2:00)

| Time | Screen | Narration |
|---|---|---|
| 0:00-0:28 | Four impact cards over the live globe | Every year, 150 to 200 undersea cables are damaged, mostly by anchors and fishing gear. Train AI across regions, and those cables carry it: one job, 65,536 GPUs, two countries. One cut stalls every GPU, while the network and AI teams watch different screens. Fabric7 is for the AI infrastructure and network teams who run that training, and their agents. |
| 0:28-0:40 | **Planet scan**, **Replay a real event**: the Red Sea cuts of 24 Feb 2024 on the real map, with each route's before and after latency, Gibraltar cut off, and the detours in the same Bab-el-Mandeb risk group | The real Red Sea cuts of 2024: three cables in one day, replayed on the real map. Traffic finds a detour, a few milliseconds slower, but through the same strait. |
| 0:40-0:56 | **Cut Dunant**; the cost counter and the **Memory** and **Most like** lines | Now, under a training job: cut Dunant. One Relate graph holds it all, from the seabed to every GPU. 65,536 GPUs stall. The cost starts counting. Relate's vector search finds the closest past outage. |
| 0:56-1:13 | **Restore training** with the Gemini agent; the four steps fill in; **Fixed in 26.9 s** | A Gemini agent fixes it with four tools over Relate. Who is hurt, in one 11-hop query. A detour that avoids the cut cable's trench and has spare capacity. A check for any single weak point. Then one transaction moves the traffic. |
| 1:13-1:27 | **Under the hood**, then **Ask**: "Which training jobs depend on cables landing at Virginia Beach?" | Most of that was the model thinking. Every query Relate ran is here. Anyone can ask in plain English. The model writes the query, and Relate runs it only if it is read-only. |
| 1:27-1:47 | **Stress**: Four cuts at once, Crash mid-change, Cascading failures | The stress test cuts four cables at once, and sends one alarm to two operators. It crashes a change halfway. Nothing is booked twice or left half done. It keeps cutting wherever the traffic moves, and says so honestly when no safe path is left. 52 of 52 checks pass. |
| 1:47-2:00 | **Proof**, then the end card (cut to restored, Relate's detour time, 52/52, 603 cables, repo link) | On the same data, SQLite and DuckDB give up on the detour. Relate answers in a fraction of a second. Fabric7: training back in seconds, not when the repair ship arrives. |

The Red Sea replay starts under the last intro card, so its result (with its own Relate time, about 2 s,
rolled back) is on screen when the scene opens.

Sources for the opening: ICPC (150-200 faults a year, mostly fishing and anchors); press reports on the
February 2024 Red Sea cuts (AAE-1, Seacom, EIG; the dragged anchor of the sinking Rubymar was the most likely
cause, and the last repair finished in July 2024). Links are in the README's "Why it matters".

## If something goes wrong on camera

- **The screen is stuck in a past state:** click Reset.
- **The model is slow or busy:** a run takes 20 to 60 s, and a busy model is retried. Cut the wait and say
  so on screen, or pick Playbook.
- **The numbers differ from this script:** they are measured live and vary by machine. Say what the screen shows.
