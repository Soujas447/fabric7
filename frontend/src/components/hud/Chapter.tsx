"use client";

import { useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import type { Snapshot } from "@/lib/types";
import { leadX, type Precedent } from "@/lib/types";
import { useMeshStore } from "@/store/useMeshStore";
import { TOOL_ORDER, placeName, useStory, type Story } from "@/store/useStory";
import CablePicker, { CableCard } from "./CablePicker";
import Roll from "./Roll";

const QUESTIONS = ["Who is hurt?", "Find a safe detour", "Survive one more failure?", "Move the traffic"];
/** "gemini-3.8-flash" -> "Gemini 3.8 Flash", "claude-opus-5-5" -> "Claude Opus 5.5" */
const prettyModel = (m?: string) =>
  (m ?? "model")
    .split("-")
    .reduce<string[]>((out, w) => {
      if (/^\d+$/.test(w) && out.length && /^\d+(\.\d+)?$/.test(out[out.length - 1])) out[out.length - 1] += `.${w}`;
      else out.push(w.charAt(0).toUpperCase() + w.slice(1));
      return out;
    }, [])
    .join(" ");
const duration = (ms: number) => (ms >= 2000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`);
const money = (v: number, dp = 2) =>
  `$${v.toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp })}`;

const H1 = "display-h1 font-sans font-medium tracking-[-0.035em] text-ink";
const LINE = "gap-line max-w-[480px] font-sans text-[16px] leading-[25px] text-ink-2";

function Primary({ children, onClick, tone }: { children: ReactNode; onClick: () => void; tone: "fault" | "amber" }) {
  const cls = tone === "fault" ? "bg-fault text-ground hover:bg-[#ff6a4a]" : "bg-route text-ground hover:bg-[#e0ff7a]";
  return (
    <button
      type="button"
      onClick={onClick}
      className={`gap-action group inline-flex items-center gap-10 px-5 py-3.5 font-sans text-[14px] font-medium tracking-[-0.005em] transition-colors duration-150 ${cls}`}
    >
      {children}
      <span className="font-mono transition-transform duration-150 group-hover:translate-x-1">→</span>
    </button>
  );
}

/** One line of state: a coloured dot and a plain sentence. */
function Status({ children, dot }: { children: ReactNode; dot: string }) {
  return (
    <div className="flex items-center gap-2.5 font-mono text-label uppercase text-ink-2">
      <span className={`h-[6px] w-[6px] shrink-0 rounded-full ${dot}`} />
      {children}
    </div>
  );
}

/** A labelled fact, for the status panel. */
function Fact({ k, children }: { k: string; children: ReactNode }) {
  return (
    <>
      <dt className="label pt-[4px]">{k}</dt>
      <dd className="text-ink-1">{children}</dd>
    </>
  );
}

/** Who drives the fix: a model choosing the Relate-backed tools over MCP (default), or the deterministic playbook. */
function AgentPicker() {
  const mode = useMeshStore((st) => st.agentMode);
  const model = useMeshStore((st) => st.health?.llm_model) ?? "model";
  const llmOff = useMeshStore((st) => st.health?.llm_available === false);
  const set = useMeshStore((st) => st.set);
  const opts: ["playbook" | "llm", string][] = [
    ["llm", prettyModel(model)],
    ["playbook", "Playbook"],
  ];
  return (
    <div className="mt-5 flex flex-wrap items-center font-sans text-[13px]">
      <span className="label mr-4">Agent</span>
      {opts.map(([k, label]) => (
        <button
          key={k}
          type="button"
          disabled={k === "llm" && llmOff}
          title={k === "llm" && llmOff ? "No model key is set: add ANTHROPIC_API_KEY or GEMINI_API_KEY to backend/.env" : undefined}
          onClick={() => set({ agentMode: k })}
          className={`-ml-px whitespace-nowrap border px-3 py-1.5 transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${mode === k ? "relative z-10 border-ink-3 bg-raise text-ink" : "border-rule text-ink-3 hover:text-ink"}`}
        >
          {label}
        </button>
      ))}
      {llmOff && <span className="mt-2 basis-full text-[12px] text-ink-3">No model key set. The Playbook runs the same MCP tools on Relate.</span>}
    </div>
  );
}

const fmtAgentMs = (ms: unknown) =>
  typeof ms === "number" ? (ms >= 2000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`) : null; // keep the unit with its number

/**
 * Incident memory, recalled two ways from the Relate store: this cable's own failures (a graph hop), and
 * the closest past outage on another cable with the same impact profile (vector search over fingerprints).
 */
function Memory({ history, precedents, cable }: { history: any; precedents?: Precedent[]; cable: string }) {
  const like = precedents?.[0];
  if (!history?.failures && !like) return null;
  const last = history?.last;
  const via = last?.via?.length ? last.via.join(", ") : null;
  const ms = fmtAgentMs(last?.agent_ms);
  const likeMs = fmtAgentMs(like?.agent_ms);
  return (
    <div className="mt-4 max-w-[520px] space-y-1.5 border-l border-route/60 pl-3 font-sans text-[13px] leading-[20px] text-ink-2">
      {history?.failures ? (
        <p>
          <span className="label mr-2 text-route">Memory</span>
          {cable} has failed {history.failures === 1 ? "once" : `${history.failures} times`} before
          {via ? `, last fixed via ${via}${ms ? ` in ${ms}` : ""}` : ""}.
        </p>
      ) : null}
      {like ? (
        <p title="Relate vector search over incident impact fingerprints">
          <span className="label mr-2 text-route">Most like</span>
          the {like.cable} outage ({Math.floor(like.similarity * 100)}% match)
          {like.rerouted_via?.length ? `, fixed via ${like.rerouted_via.join(", ")}` : ""}
          {likeMs ? ` in ${likeMs}` : ""}.
        </p>
      ) : null}
    </div>
  );
}

const CLASS_LABEL: Record<string, string> = {
  GRADIENT_SYNC: "gradient sync",
  CHECKPOINT_BURST: "checkpoint traffic",
  BULK_BACKUP: "backup traffic",
};

const TOOL_LABEL: Record<string, string> = {
  trace_severed_blast_radius: "who is hurt",
  compute_optimal_optical_detour: "detour (latency search)",
  audit_secondary_choke_points: "N-1 audit",
  execute_spectrum_reallocation: "move traffic",
};

/** Markdown from the model, as plain readable text. */
const plain = (md: string) =>
  md
    .replace(/\$\\rightarrow\$/g, "→")
    .replace(/^#+\s*/gm, "")
    .replace(/\*\*|`/g, "")
    .replace(/^\s*[*-]\s+/gm, "• ")
    .trim();

/** The tools the agent called, in order, each opening its Cypher; and the model's own summary. */
function AgentTrail({ s }: { s: Story }) {
  const set = useMeshStore((st) => st.set);
  const [open, setOpen] = useState(false);
  const summary = s.result?.summary?.trim();
  if (!s.steps.length) return null;
  return (
    <div className="mt-4 max-w-[500px] font-sans text-[13px] leading-[22px] text-ink-2">
      <span className="label mr-2">{s.result?.mode === "llm" ? "Tools the model chose" : "Tools run"}</span>
      {s.steps.map((step, i) => (
        <span key={step.step}>
          {i > 0 && <span className="text-ink-4"> / </span>}
          <button
            type="button"
            title="open the Cypher"
            onClick={() => set({ drawerOpen: true, selectedTrace: { step: step.step, index: 0 } })}
            className="text-ink-1 underline decoration-ink-4 underline-offset-4 hover:decoration-route"
          >
            {TOOL_LABEL[step.tool] ?? step.tool}
          </button>
          {step.result?.engine_ms != null && <span className="num font-mono text-[11px] text-ink-3"> {step.result.engine_ms.toFixed(1)}</span>}
        </span>
      ))}
      {summary && (
        <div className="relative mt-2">
          <button type="button" onClick={() => setOpen((o) => !o)} className="font-mono text-label uppercase text-ink-2 hover:text-ink">
            {open ? "Hide" : "Read"} the model&apos;s summary
          </button>
          {open && (
            // Floats over the stats instead of pushing the column into the header and engine bar.
            <p className="absolute left-0 top-full z-40 mt-2 max-h-[240px] w-[500px] overflow-y-auto whitespace-pre-wrap border border-ink-4 bg-panel p-4 text-[12px] leading-[18px] text-ink-1">
              {plain(summary)}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

/** Why this route: the decision explained with what the graph returned at each step. */
function why(s: Story): string | null {
  const blast = s.byStep(TOOL_ORDER[0]);
  const detour = s.byStep(TOOL_ORDER[1]);
  const audit = s.byStep(TOOL_ORDER[2]);
  const r = s.result;
  if (!r?.detour || !detour) return null;
  const parts: string[] = [];
  const sib: string[] = blast?.srlg_exposure?.cable_names ?? [];
  if (sib.length) parts.push(`${sib.join(", ")} ${sib.length === 1 ? "shares" : "share"} the damaged trench`);
  const full = detour.masked_spans?.capacity;
  if (full) parts.push(`${full.toLocaleString()} links were too full`);
  if (r.detour_latency_ms != null && r.ceiling_ms != null)
    parts.push(`${r.detour_latency_ms.toFixed(1)} ms fits the ${r.ceiling_ms.toFixed(1)} ms limit`);
  if (audit?.highest_risk_station) {
    const place = placeName(audit.highest_risk_station, s.byCode);
    parts.push(audit.risk_assessment === "CRITICAL"
      ? `losing ${place} as well would leave no route (a single point of failure)`
      : audit.risk_assessment === "ELEVATED"
        ? `losing ${place} as well still leaves a route, with little budget to spare`
        : `any one relay station can fail too and a route survives`);
  }
  if (!parts.length) return null;
  const last = parts.pop();
  return `Why this route: ${parts.length ? `${parts.join(", ")}, and ${last}` : last}.`;
}

/** One-line answer per question; the full result is a click away in the drawer. */
function answer(i: number, s: Story): string {
  const r = s.byStep(TOOL_ORDER[i]);
  if (!r) return "";
  switch (i) {
    case 0:
      if (!r.affected_jobs?.[0]) return "No job affected";
      return r.impact?.servers
        ? `${r.traversal?.hops ?? 11} hops to ${r.impact.servers.toLocaleString()} servers`
        : `${r.traversal?.hops ?? 11}-hop walk, ${s.gpus.toLocaleString()} GPUs`;
    case 1: {
      const x = (r.hops ?? []).find((h: any) => h.medium === "SUBSEA");
      return r.path_found && x ? `${s.cableName(x.cable)}, ${r.total_latency_ms?.toFixed(1)} ms` : "None in budget";
    }
    case 2:
      return r.stations?.length
        ? `${r.stations.length} ${r.stations.length === 1 ? "station" : "stations"}, ${String(r.risk_assessment ?? "NOMINAL").toLowerCase()}`
        : "Nothing to audit";
    case 3:
      return `${r.roadm_configuration_payload?.slice_tbps} Tbps reserved`;
    default:
      return "";
  }
}

function Reasoning({ s }: { s: Story }) {
  const set = useMeshStore((st) => st.set);
  return (
    <ol className="mt-10 w-[460px] border-b border-rule">
      {QUESTIONS.map((q, i) => {
        const step = s.steps.find((x) => x.tool === TOOL_ORDER[i]);
        const r = step?.result;
        const live = !!step && !r;
        return (
          <li
            key={q}
            className={`flex items-baseline justify-between border-t border-rule py-3.5 transition-colors duration-500 ${
              step ? "text-ink" : "text-ink-4"
            }`}
          >
            <span className="flex items-baseline gap-3">
              <span className={`num font-mono text-[10.5px] ${r ? "text-route" : live ? "text-ink-2" : "text-ink-4"}`}>{String(i + 1).padStart(2, "0")}</span>
              <span className="font-sans text-[15px] tracking-[-0.01em]">{q}</span>
            </span>
            <span className="flex items-baseline gap-4">
              <span className="font-sans text-[13px] text-ink-2">{r ? answer(i, s) : ""}</span>
              {r ? (
                <button
                  type="button"
                  title="open the Cypher"
                  onClick={() => set({ drawerOpen: true, selectedTrace: { step: step!.step, index: 0 } })}
                  className="num w-[64px] text-right font-mono text-[11px] text-ink-1 underline decoration-ink-4 underline-offset-4 hover:decoration-route"
                >
                  {r.engine_ms?.toFixed(1)} ms
                </button>
              ) : (
                <span className={`w-[64px] text-right font-mono text-[11px] ${live ? "caret text-route" : ""}`} />
              )}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

export default function Chapter() {
  const s = useStory();
  const st = useMeshStore();
  const { phase, inc, result } = s;

  const guard = async (fn: () => Promise<void>) => {
    try {
      st.set({ notice: null });
      await fn();
    } catch (e) {
      st.set({ notice: (e as Error).message });
    }
  };
  const cut = () =>
    guard(async () => {
      st.clearRun();
      st.setSnapshot(await api.anchorDrag(st.selectedCable));
    });
  const fix = () =>
    guard(async () => {
      // Switch to the reasoning view immediately; the run's own events then fill it in.
      st.set({ agentRunning: true, steps: [], agentResult: null, info: null });
      try {
        const res = await api.runAgent(st.agentMode);
        if ("notice" in res && res.notice) st.set({ info: res.notice });
        if ("server_time" in res) st.setSnapshot(res as Snapshot);
      } catch (e) {
        st.set({ agentRunning: false });
        throw e;
      }
    });

  /** One click: restore the network, then cut the chosen cable. */
  const nextScenario = (id: string) =>
    guard(async () => {
      st.clearRun();
      st.setSnapshot(await api.reset());
      st.set({ selectedCable: id });
      st.setSnapshot(await api.anchorDrag(id));
      const [tunnels, health] = await Promise.all([api.tunnels(), api.health()]);
      st.set({ tunnels, health });
    });

  const target = st.catalog.find((c) => c.id === st.selectedCable) ?? st.faultCables.find((c) => c.id === st.selectedCable);
  const flagship = st.health?.flagship ?? null;
  const syncTunnels = st.tunnels.filter((t) => t.traffic_class === "GRADIENT_SYNC");

  const tryAnother = (
    <div className="gap-section">
      <div>
        <CablePicker value={null} exclude={inc?.cable_id} label="Cut a different cable" onChange={(id) => nextScenario(id)} />
      </div>
    </div>
  );

  let body: ReactNode = null;

  if (phase === "idle") {
    body = (
      <>
        <Status dot="bg-route">All training links healthy</Status>
        <h1 className={`mt-3 ${H1}`}>{flagship?.name ?? "Training job"}</h1>
        <dl className="mt-6 grid grid-cols-[128px_1fr] gap-x-4 gap-y-2.5 font-sans text-[15px]">
          {flagship && <Fact k="GPUs">{flagship.gpus.toLocaleString()} across Ashburn (IAD) and Dublin (DUB)</Fact>}
          {flagship && <Fact k="Gradient sync">every {Math.round(flagship.sync_ms)} ms, {Math.round(flagship.jitter_ms)} ms jitter budget</Fact>}
          {syncTunnels.length > 0 && (
            <Fact k="Sync route">
              {syncTunnels.length} tunnels, {Math.round(syncTunnels[0].current_latency_ms ?? syncTunnels[0].baseline_latency_ms)} ms one way,
              over {new Set(syncTunnels.flatMap((t) => t.carried_by)).size} subsea cables
            </Fact>
          )}
        </dl>
        <p className="mt-4 font-sans text-[13px] text-ink-3">A modelled cluster on the real TeleGeography cable map, held in one embedded Relate graph.</p>

        <div className="gap-section">
          <div>
            <CablePicker value={st.selectedCable} onChange={(id) => st.set({ selectedCable: id })} />
          </div>
          <CableCard id={st.selectedCable} />
        </div>
        <Primary tone="fault" onClick={cut}>
          Cut {target?.name ?? "a cable"}
        </Primary>
      </>
    );
  } else if (phase === "cut" && inc) {
    body = s.stalls ? (
      <>
        <Status dot="bg-fault">{inc.cable_name} is cut. Gradient sync has stalled.</Status>
        <div className="label mt-7">Estimated cost so far</div>
        <div className="display-money num mt-2 font-mono font-medium tracking-[-0.04em] text-fault">
          <Roll text={money(s.lossUsd)} />
        </div>
        <p className={LINE}>
          {s.gpus.toLocaleString()} GPUs frozen.{" "}
          <span className="text-ink-3">Cost at an estimated {money(s.ratePerSec * 3600, 0)} an hour.</span>
        </p>
        <Memory history={inc.blast_radius?.history} precedents={inc.blast_radius?.precedents} cable={inc.cable_name} />
        <Primary tone="amber" onClick={fix}>
          Restore training
        </Primary>
        <AgentPicker />
      </>
    ) : (
      <>
        <Status dot="bg-fault">{inc.cable_name} is cut.</Status>
        <h1 className={`mt-3 ${H1}`}>No GPUs frozen</h1>
        <p className={LINE}>
          {inc.blast_radius?.affected_tunnels?.length
            ? `${[...new Set(inc.blast_radius.affected_tunnels.map((t: any) => CLASS_LABEL[t.traffic_class] ?? t.traffic_class))]
                .join(" and ")
                .replace(/^./, (c: string) => c.toUpperCase())} needs a new path.`
            : (() => {
                const meta = st.catalog.find((c) => c.id === inc.cable_id);
                if (meta?.isolates.length) return `But it isolates stations in ${meta.isolates.join(", ")}.`;
                if (meta?.atlantic_loss_tbps) return `But it removes ${Math.round(meta.atlantic_loss_tbps)} Tbps of transatlantic capacity.`;
                return "None of our workloads depend on it.";
              })()}
        </p>
        {inc.blast_radius?.affected_tunnels?.length ? (
          <>
            <Primary tone="amber" onClick={fix}>
              Reroute the traffic
            </Primary>
            <AgentPicker />
          </>
        ) : (
          tryAnother
        )}
      </>
    );
  } else if (phase === "thinking") {
    const next = TOOL_ORDER.findIndex((t) => !s.byStep(t));
    body = (
      <>
        <Status dot="bg-route animate-pulse">
          {st.agentMode === "llm" ? `${prettyModel(st.health?.llm_model)} · choosing tools over MCP` : "Playbook · running the four tools"}
        </Status>
        <h1 className={`mt-3 min-h-[2.1em] ${H1}`}>{QUESTIONS[next === -1 ? 3 : next]}</h1>
        <Reasoning s={s} />
      </>
    );
  } else if (phase === "fixed" && result) {
    const crossing = result.detour?.hops.find((h) => h.medium === "SUBSEA");
    const delta = result.latency_delta_ms ?? 0;
    // This very cut, measured live in Relate, SQLite and DuckDB (see Proof).
    // Only a report measured for this incident: an older cut of the same cable would show stale numbers.
    const rep = st.proof.report;
    const live = rep && inc && rep.cable_id === inc.cable_id && Date.parse(rep.generated_at) / 1000 >= inc.started_at ? rep : null;
    const measuring = !live && st.proof.running && st.proof.cableId === inc?.cable_id;
    const vsSql: [string, string] = live
      ? [`${leadX(live).lower ? ">" : ""}${leadX(live).n.toLocaleString()}x`, "faster than SQL, this cut"]
      : measuring
        ? ["—", "vs SQL, measuring now"]
        : [String(s.steps.length), s.steps.length === 1 ? "agent tool run" : "agent tools run"];
    const stats: [string, string][] = [
      s.stalls ? [(result.restored_gpus ?? s.gpus).toLocaleString(), "GPUs back"] : [`${result.spectrum_tbps} Tbps`, "rerouted"],
      [`${result.detour_latency_ms?.toFixed(1)} ms`, "new route latency"],
      vsSql,
    ];
    body = (
      <>
        <Status dot="bg-route">{s.stalls ? "Training restored" : "Traffic rerouted"}</Status>
        <h1 className={`mt-3 ${H1}`}>Fixed in {duration(result.agent_wall_ms)}</h1>
        {crossing && (
          <p className={LINE}>
            Now on {s.cableName(crossing.cable)}, {delta <= 0 ? `${Math.abs(delta).toFixed(1)} ms faster` : `+${delta.toFixed(1)} ms`}.
            {result.mode === "llm" && (
              <span className="text-ink-3">
                {" "}Decided by {prettyModel(st.health?.llm_model)} over MCP; Relate did the graph work in {Math.round(result.graph_engine_ms)} ms.
              </span>
            )}
          </p>
        )}
        {why(s) && (
          <p className="mt-3 max-w-[480px] font-sans text-[14px] leading-[21px] text-ink-2">
            {why(s)}
          </p>
        )}
        {!!result.still_down?.length && (
          <p className="mt-3 max-w-[480px] font-sans text-[14px] leading-[21px] text-fault/80">
            Not fixed yet: {[...new Set(result.still_down.map((t) => CLASS_LABEL[t.traffic_class] ?? t.traffic_class))].join(" and ")}{" "}
            {result.still_down.length === 1 ? "is" : "are"} still on the cut cable. The agent moves the most critical traffic first.
          </p>
        )}
        <p className="mt-3 font-sans text-[13px] text-ink-3">Committed to the Relate store on disk: reload the page and the incident is still here.</p>
        <AgentTrail s={s} />
        <div className="gap-section grid w-[500px] grid-cols-3 border-t border-rule">
          {stats.map(([v, k], i) => (
            <div key={k} className={`pt-4 ${i ? "border-l border-rule pl-5" : ""}`}>
              <div className="num font-mono text-[26px] font-medium tracking-[-0.04em] text-ink">{v}</div>
              <div className="label mt-2">{k}</div>
            </div>
          ))}
        </div>
        {tryAnother}
      </>
    );
  } else if (phase === "failed") {
    // Say what actually stopped the fix: only a failed route search means "no safe detour".
    const reason = result?.reason ?? "";
    const noRoute = /^no SRLG-isolated path/.test(reason);
    body = (
      <>
        <Status dot="bg-fault">{noRoute ? "No safe detour" : "Not fixed"}</Status>
        <h1 className={`mt-3 ${H1}`}>{noRoute ? "Nothing fits the budget" : "The agent stopped"}</h1>
        {reason && <p className={LINE}>{reason.charAt(0).toUpperCase() + reason.slice(1)}.</p>}
        {!noRoute && (
          <>
            <Primary tone="amber" onClick={fix}>
              Try again
            </Primary>
            <AgentPicker />
          </>
        )}
        {tryAnother}
      </>
    );
  }

  return (
    <div className="absolute bottom-[clamp(64px,9vh,96px)] left-[64px] top-[clamp(96px,13vh,120px)] z-40 flex w-[520px] flex-col justify-center">
      <div key={phase} className="chapter-in">
        {body}
      </div>
      {st.notice && <div className="mt-4 max-w-[480px] border-l border-fault pl-3 font-mono text-[11px] leading-[17px] text-fault">{st.notice}</div>}
      {st.info && <div className="mt-4 max-w-[480px] font-sans text-[13px] text-ink-3">{st.info}</div>}
    </div>
  );
}
