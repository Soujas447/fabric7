"use client";

import { useEffect, useMemo, useState } from "react";
import { API_URL, api } from "@/lib/api";
import type { CypherTrace, MemoryResult, StoreInfo } from "@/lib/types";
import { segments } from "@/lib/route";
import { useAgentView } from "@/store/useAgentView";
import { useMeshStore, type Mode } from "@/store/useMeshStore";

/* ------------------------------------------------------------------ hop diagram */

function HopDiagram() {
  const detour = useMeshStore((s) => s.detour);
  const incident = useMeshStore((s) => s.snapshot?.incident ?? null);
  const blast = incident?.blast_radius;

  if (detour) {
    const segs = segments(detour);
    return (
      <div>
        <div className="mb-3 text-muted">DETOUR · {detour.hop_sequence.length - 1} SPANS · SRLG-ISOLATED · LATENCY SEARCH IN A ROLLED-BACK TRANSACTION</div>
        <div className="flex flex-wrap items-center gap-y-4">
          {segs.map((s, i) => (
            <div key={i} className="flex items-center">
              {i === 0 && <span className="text-ink">{s.from}</span>}
              <div className="mx-2 flex flex-col items-center">
                <span className={s.subsea ? "text-route" : "text-muted"}>{s.label}</span>
                <span className={`my-1 h-px w-24 ${s.subsea ? "bg-route" : "bg-ink-4"}`} />
                <span className="text-muted">{s.latency.toFixed(2)} ms</span>
              </div>
              <span className="text-ink">{s.to}</span>
            </div>
          ))}
        </div>
        <div className="mt-4 text-ink">
          {detour.total_latency_ms?.toFixed(4)} ms one-way ·{" "}
          <span className="text-muted">τ = n/c = 4.897 µs/km</span>
        </div>
      </div>
    );
  }

  if (blast?.affected_tunnels) {
    const layers = [
      { k: "L1 CABLE", v: `${blast.cable_name} [${blast.srlg_violation_id}]` },
      { k: "L1 SPANS", v: (incident?.severed_spans ?? []).map((s) => s.span_id).join("  ") },
      { k: "L3 TUNNEL", v: blast.affected_tunnels.map((t: any) => t.tunnel_id).join("  ") || "none" },
      { k: "NCCL RING", v: blast.affected_rings.join("  ") || "none" },
      { k: "L7 JOB", v: blast.affected_jobs.map((j: any) => j.job_id).join("  ") || "none" },
    ];
    return (
      <div>
        <div className="mb-3 text-muted">UPWARD BLAST RADIUS · LAYER 1 TO LAYER 7 · ONE 11-HOP PATTERN</div>
        <div className="space-y-2">
          {layers.map((l, i) => (
            <div key={l.k} className="flex items-start gap-3">
              <span className="w-20 shrink-0 text-muted">{l.k}</span>
              <span className={`mt-[7px] h-px w-6 shrink-0 ${i === 0 ? "bg-fault" : "bg-ink-4"}`} />
              <span className={i === 0 ? "text-fault" : "text-ink"}>{l.v}</span>
            </div>
          ))}
        </div>
      </div>
    );
  }
  return <div className="text-muted">No incident. Cut a cable to trace a blast radius.</div>;
}

/* ------------------------------------------------------------------ cypher trace */

function CypherPanel() {
  const { steps } = useAgentView();
  const incident = useMeshStore((s) => s.snapshot?.incident ?? null);
  const selected = useMeshStore((s) => s.selectedTrace);
  const set = useMeshStore((s) => s.set);

  const groups = useMemo(() => {
    const g: { step: number; tool: string; traces: CypherTrace[] }[] = [];
    if (incident?.sever_trace) g.push({ step: 0, tool: "chaos_engine.sever", traces: [incident.sever_trace] });
    for (const s of steps) if (s.result?.cypher_trace) g.push({ step: s.step, tool: s.tool, traces: s.result.cypher_trace });
    return g;
  }, [steps, incident]);

  const current =
    groups.find((g) => g.step === selected?.step)?.traces[selected?.index ?? 0] ??
    groups[groups.length - 1]?.traces[0] ??
    null;

  return (
    <div className="flex h-full min-h-0 gap-4">
      <div className="w-56 shrink-0 space-y-2 overflow-y-auto pr-1">
        {groups.map((g) => (
          <div key={g.step}>
            <div className="text-muted">
              {String(g.step).padStart(2, "0")} {g.tool}
            </div>
            {g.traces.map((t, i) => {
              const active = t === current;
              return (
                <button
                  key={t.label}
                  type="button"
                  onClick={() => set({ selectedTrace: { step: g.step, index: i } })}
                  className={`flex w-full justify-between border-l pl-3 text-left ${active ? "border-route text-ink" : "border-transparent text-ink-2 hover:text-ink"}`}
                >
                  <span>{t.label}</span>
                  <span className="num">{t.engine_ms.toFixed(3)}</span>
                </button>
              );
            })}
          </div>
        ))}
        {!groups.length && <div className="text-muted">Queries appear here as the agent executes.</div>}
      </div>
      <div className="min-w-0 flex-1 overflow-y-auto">
        {current && (
          <>
            <div className="mb-2 flex flex-wrap gap-x-5 text-muted">
              <span>
                ENGINE <span className="num text-route">{current.engine_ms.toFixed(4)} ms</span>
              </span>
              <span>
                WALL <span className="num text-ink">{current.wall_ms.toFixed(4)} ms</span>
              </span>
              <span>ROWS {current.rows}</span>
              {Object.entries(current.stats).map(([k, v]) => (
                <span key={k}>
                  {k.replace(/_/g, " ").toUpperCase()} {v}
                </span>
              ))}
            </div>
            <pre className="whitespace-pre-wrap break-words text-[11px] leading-[16px] text-code">{current.cypher}</pre>
            <pre className="mt-3 whitespace-pre-wrap break-words text-[10px] leading-[14px] text-muted">
              {JSON.stringify(current.params, null, 1)}
            </pre>
          </>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ the Relate store */

const fmtBytes = (b: number) => (b >= 1 << 20 ? `${(b / (1 << 20)).toFixed(1)} MB` : `${Math.round(b / 1024)} KB`);
const ago = (t?: number | null) => {
  if (!t) return "";
  const s = Date.now() / 1000 - t;
  return s < 90 ? "just now" : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 129600 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
};

const fmtMs = (ms: number | null | undefined) =>
  ms == null ? "" : ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;

/** What the embedded store holds, read from Relate itself, and a full-text search over incident memory. */
function StorePanel() {
  const open = useMeshStore((s) => s.drawerOpen);
  const incidentId = useMeshStore((s) => s.snapshot?.incident?.incident_id ?? null);
  const resolved = useMeshStore((s) => s.snapshot?.incident?.resolved_at ?? null);
  const [info, setInfo] = useState<StoreInfo | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [mem, setMem] = useState<MemoryResult | null>(null);

  useEffect(() => {
    if (!open) return;
    api.store().then(setInfo).catch((e) => setErr((e as Error).message));
    api.memory("").then(setMem).catch(() => undefined);
  }, [open, incidentId, resolved]);

  const search = async (text: string) => {
    try {
      setMem(await api.memory(text));
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  if (err) return <div className="text-fault">{err}</div>;
  if (!info) return <div className="text-muted">Reading the store...</div>;
  const byType = info.indexes.reduce<Record<string, number>>((acc, x) => ({ ...acc, [x.type]: (acc[x.type] ?? 0) + 1 }), {});
  return (
    <div className="space-y-5">
      <div>
        <div className="mb-2 flex items-baseline justify-between">
          <span className="text-ink">RELATE {info.version ?? ""}</span>
          <span className="text-muted">EMBEDDED · IN-PROCESS · {info.layout.toUpperCase()}</span>
        </div>
        <div className="grid grid-cols-3 border-y border-rule">
          {([
            ["NODES", info.nodes.toLocaleString()],
            ["RELATIONSHIPS", info.relationships.toLocaleString()],
            ["ON DISK", fmtBytes(info.bytes_on_disk)],
          ] as const).map(([k, v], i) => (
            <div key={k} className={`py-2.5 ${i ? "border-l border-rule pl-3" : ""}`}>
              <div className="num text-[15px] text-ink">{v}</div>
              <div className="text-muted">{k}</div>
            </div>
          ))}
        </div>
        <div className="mt-2 text-muted">{info.path}</div>
      </div>

      <div>
        <div className="mb-1.5 text-muted">LABELS</div>
        <div className="grid grid-cols-2 gap-x-5">
          {info.labels.slice(0, 12).map((l) => (
            <div key={l.label} className="flex justify-between border-t border-rule py-[3px]">
              <span className="text-ink-1">{l.label}</span>
              <span className="num text-ink-2">{l.n.toLocaleString()}</span>
            </div>
          ))}
        </div>
      </div>

      <div>
        <div className="mb-1.5 flex justify-between text-muted">
          <span>INDEXES · {info.indexes.length}</span>
          <span>{Object.entries(byType).map(([k, n]) => `${n} ${k}`).join(" · ")}</span>
        </div>
        {info.indexes.filter((x) => x.type !== "RANGE" && x.type !== "LOOKUP").map((x) => (
          <div key={x.name} className="flex justify-between gap-3 border-t border-rule py-[3px]">
            <span className="text-ink-1">{x.name}</span>
            <span className="truncate text-ink-2">
              <span className="text-route">{x.type}</span> {(x.labelsOrTypes ?? []).join(",")}({(x.properties ?? []).join(", ")})
            </span>
          </div>
        ))}
      </div>

      <div>
        <div className="mb-1.5 flex justify-between text-muted">
          <span>INCIDENT MEMORY · FULL-TEXT + VECTOR</span>
          {mem?.stats?.incidents ? <span>{mem.stats.incidents} REMEMBERED</span> : null}
        </div>
        {mem?.stats?.incidents ? (
          <div className="mb-3 grid grid-cols-3 border-y border-rule" title="Time from cut to fix: a Relate DURATION per incident, aggregated with avg() and percentileCont()">
            {([
              ["MEDIAN RESTORE", fmtMs(mem.stats.p50_ms)],
              ["P90 RESTORE", fmtMs(mem.stats.p90_ms)],
              ["MEAN RESTORE", fmtMs(mem.stats.mean_ms)],
            ] as const).map(([k, v], i) => (
              <div key={k} className={`py-2 ${i ? "border-l border-rule pl-3" : ""}`}>
                <div className="num text-[13px] text-ink">{v}</div>
                <div className="text-muted">{k}</div>
              </div>
            ))}
          </div>
        ) : null}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            search(q);
          }}
        >
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="dunant, anchor drag, havfrue..."
            className="w-full border-b border-ink-4 bg-transparent pb-1.5 text-[11px] text-ink placeholder:text-ink-4 focus:border-route focus:outline-none"
          />
        </form>
        <div className="mt-2 space-y-2">
          {(mem?.incidents ?? []).slice(0, 6).map((m) => (
            <div key={m.incident} className="border-l border-ink-4 pl-2.5">
              <div className="flex justify-between gap-3">
                <span className="text-ink">{m.cable ?? m.incident}</span>
                <span className="num text-muted">
                  {m.restore_ms != null ? `fixed in ${fmtMs(m.restore_ms)} · ` : ""}
                  {m.score != null ? `score ${m.score.toFixed(2)}` : ago(m.resolved_at)}
                </span>
              </div>
              {m.summary && <div className="font-sans text-[11.5px] leading-[16px] text-ink-2">{m.summary}</div>}
            </div>
          ))}
          {mem && !mem.incidents.length && (
            <div className="text-muted">{mem.query ? "No incident matches." : "No resolved incidents yet. Cut a cable and fix it."}</div>
          )}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------- other tabs: their own queries */

type TabQuery = { name: string; does: string; language: string; text: string };

/** The planet scan's or the proof's queries, as the backend runs them. */
function TabQueries({ tab }: { tab: "scan" | "proof" | "stress" }) {
  const [queries, setQueries] = useState<TabQuery[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setQueries(null);
    api.tabQueries(tab).then((r) => setQueries(r.queries)).catch((e) => setError((e as Error).message));
  }, [tab]);
  if (error) return <div className="text-fault">{error}</div>;
  if (!queries) return <div className="text-muted">Loading the queries...</div>;
  return (
    <div className="space-y-5">
      {queries.map((q) => (
        <div key={q.name}>
          <div className="flex items-baseline gap-3">
            <span className="text-ink">{q.name}</span>
            <span className="font-sans text-[12px] text-ink-3">{q.does}</span>
            {q.language === "sql" && <span className="text-fault/80">SQL</span>}
          </div>
          <pre className="mt-1.5 whitespace-pre-wrap border-l border-ink-4 bg-raise/60 p-3 text-[11px] leading-[16px] text-code">{q.text}</pre>
        </div>
      ))}
    </div>
  );
}

/** Ask the graph: the Cypher the model wrote for the last question. */
function AskQuery() {
  const result = useMeshStore((s) => s.askState.result);
  if (!result?.cypher) return <div className="text-muted">Ask a question; the Cypher the model writes for it appears here.</div>;
  return (
    <div>
      <div className="flex gap-6 font-sans text-[12px] text-ink-3 tabular-nums">
        <span className="text-route">RELATE {result.engine_ms?.toFixed(1)} ms</span>
        <span>{result.row_count} {result.row_count === 1 ? "row" : "rows"}</span>
        <span>EXPLAIN query_type &apos;{result.checked?.query_type ?? "r"}&apos;: read-only</span>
        {result.model && <span>{result.model}</span>}
      </div>
      <pre className="mt-3 whitespace-pre-wrap border-l border-ink-4 bg-raise/60 p-3 text-[11px] leading-[16px] text-code">{result.cypher}</pre>
    </div>
  );
}

const SUBTITLE: Record<Mode, string> = {
  incident: "the exact Cypher each step ran, with Relate's own engine time",
  scan: "the queries the planet scan runs for every one of the 603 cables",
  ask: "the read-only Cypher the model wrote for your question",
  proof: "the queries each engine runs on the same snapshot",
  stress: "the guards inside each reallocation, and the audit run after every scenario",
};

/* ------------------------------------------------------------------ drawer */

export default function CuratorsDrawer() {
  const open = useMeshStore((s) => s.drawerOpen);
  const set = useMeshStore((s) => s.set);
  const mode = useMeshStore((s) => s.mode);
  return (
    <section
      className={`absolute inset-x-0 bottom-0 z-40 h-[54vh] border-t border-ink-4 bg-panel font-mono text-hud transition-transform duration-500 ease-[cubic-bezier(0.2,0.8,0.2,1)] ${open ? "translate-y-0" : "translate-y-full"}`}
      aria-hidden={!open}
    >
      <div className="flex items-center justify-between border-b border-rule px-16 py-3">
        <span className="flex items-baseline gap-4">
          <span className="text-[11px] uppercase tracking-[0.14em] text-ink">Under the hood</span>
          <span className="text-muted">{SUBTITLE[mode]}</span>
        </span>
        <span className="flex items-baseline gap-6">
          <span className="text-muted" title="The same six tools the agents use, over the Model Context Protocol (streamable HTTP)">
            MCP <span className="text-ink-1">{(API_URL || "") + "/mcp"}</span>
          </span>
          <button type="button" className="uppercase tracking-[0.14em] text-ink-2 hover:text-ink" onClick={() => set({ drawerOpen: false })}>
            Close ↓
          </button>
        </span>
      </div>
      {mode === "incident" ? (
        <div className="grid h-[calc(100%-41px)] grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)_minmax(0,1.1fr)] divide-x divide-rule">
          <div className="overflow-y-auto px-6 py-5 pl-16">
            <HopDiagram />
          </div>
          <div className="min-h-0 px-6 py-5">
            <CypherPanel />
          </div>
          <div className="overflow-y-auto px-6 py-5 pr-16">
            <StorePanel />
          </div>
        </div>
      ) : (
        <div className="grid h-[calc(100%-41px)] grid-cols-[minmax(0,2.2fr)_minmax(0,1.1fr)] divide-x divide-rule">
          <div className="overflow-y-auto px-6 py-5 pl-16">{mode === "ask" ? <AskQuery /> : <TabQueries tab={mode} />}</div>
          <div className="overflow-y-auto px-6 py-5 pr-16">
            <StorePanel />
          </div>
        </div>
      )}
    </section>
  );
}
