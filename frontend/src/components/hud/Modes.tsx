"use client";

import { useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { leadX, type Replay, type StressRound, type StressScenario } from "@/lib/types";
import { engineBase, useMeshStore, type ScanCard } from "@/store/useMeshStore";
import CablePicker from "./CablePicker";

function Kicker({ children, tone = "" }: { children: ReactNode; tone?: string }) {
  return <div className={`label mb-4 ${tone}`}>{children}</div>;
}
function H1({ children }: { children: ReactNode }) {
  return <h1 className="display-h1 font-sans font-medium tracking-[-0.035em] text-ink">{children}</h1>;
}
function Lead({ children }: { children: ReactNode }) {
  return <p className="mt-5 max-w-[460px] font-sans text-[16px] leading-[25px] text-ink-2">{children}</p>;
}
function Action({ children, onClick, disabled }: { children: ReactNode; onClick: () => void; disabled?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className="group mt-10 inline-flex items-center gap-10 bg-route px-5 py-3.5 font-sans text-[14px] font-medium text-ground transition-colors hover:bg-[#e0ff7a] disabled:opacity-40"
    >
      {children}
      <span className="font-mono transition-transform duration-150 group-hover:translate-x-1">→</span>
    </button>
  );
}
/** A small mono fact line: "LABEL value". */
function Meta({ items }: { items: [string, ReactNode][] }) {
  return (
    <div className="mt-6 flex flex-wrap gap-x-7 gap-y-2">
      {items.map(([k, v]) => (
        <span key={k} className="flex items-baseline gap-2">
          <span className="label">{k}</span>
          <span className="num font-mono text-[12px] text-ink-1">{v}</span>
        </span>
      ))}
    </div>
  );
}
/** Safe area between the top bar and the engine bar; content is centred vertically inside it. */
function Shell({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return (
    <div className={`chapter-in absolute bottom-[clamp(72px,10vh,104px)] left-[64px] top-[clamp(96px,13vh,120px)] z-40 flex flex-col justify-center ${wide ? "w-[620px]" : "w-[520px]"}`}>
      <div>{children}</div>
    </div>
  );
}

/* ------------------------------------------------------------------ planet scan */

function Board({ title, cards, line, onPick }: {
  title: string;
  cards: ScanCard[];
  line: (c: ScanCard) => string;
  onPick: (c: ScanCard) => void;
}) {
  if (!cards.length) return null;
  return (
    <div>
      <div className="label mb-2">{title}</div>
      {cards.slice(0, 3).map((c) => (
        <button
          key={c.id}
          type="button"
          onClick={() => onPick(c)}
          className="group flex w-full items-baseline justify-between gap-4 border-t border-rule py-2.5 text-left"
          title={`Cut ${c.name} in Incident mode`}
        >
          <span className="truncate font-sans text-[15px] tracking-[-0.01em] text-ink group-hover:text-route">{c.name}</span>
          <span className="num shrink-0 font-mono text-[12px] text-ink-2">{line(c)}</span>
        </button>
      ))}
    </div>
  );
}

/** The scan never touches the live store: say how, with the real sandbox count. */
function Sandboxes({ n }: { n: number }) {
  return (
    <p className="mt-4 max-w-[480px] font-sans text-[13px] leading-[20px] text-ink-3">
      {n} Relate stores cloned from the live one (a store is one directory), one engine thread each. Every cut is a
      transaction that is measured and rolled back. The live store is never touched.
    </p>
  );
}

/** Replay a real event on the real map: the Red Sea cuts of 24 Feb 2024. */
function ReplayLink() {
  const st = useMeshStore();
  const run = async () => {
    st.set({ replay: { running: true, result: null } });
    try {
      st.set({ replay: { running: false, result: await api.replayRedSea() } });
    } catch (e) {
      st.set({ notice: (e as Error).message, replay: { running: false, result: null } });
    }
  };
  return (
    <button type="button" onClick={run} disabled={st.replay.running}
      className="mt-6 block font-mono text-label uppercase text-route transition-colors hover:text-ink disabled:opacity-50">
      {st.replay.running ? "Replaying the Red Sea cuts …" : "Replay a real event: the Red Sea cuts, 24 Feb 2024 →"}
    </button>
  );
}

function ReplayPanel({ r }: { r: Replay }) {
  const st = useMeshStore();
  const name = (id: string) => st.catalog.find((c) => c.id === id)?.name ?? id;
  const list = (xs: string[]) => (xs.length < 3 ? xs.join(" and ") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);
  const city = (n: string) => n.split(",")[0];
  return (
    <Shell wide>
      <Kicker>02 / Planet scan · a real event, replayed</Kicker>
      <H1>
        Red Sea, 24 Feb 2024
        <br />
        <span className="text-ink-3">three cables, one day</span>
      </H1>
      <Lead>
        {list(r.cables.map((c) => c.name.match(/\(([^)]+)\)$/)?.[1] ?? c.name))} were cut together, most likely by a sinking ship&rsquo;s
        dragged anchor; the last repair took until July. Fabric7 cuts the same three on TeleGeography&rsquo;s map in one
        Relate transaction, measures, and rolls back.
      </Lead>
      <div className="mt-6 max-w-[580px]">
        {r.routes.map((x) => (
          <div key={x.from + x.to} className="border-t border-rule py-2.5">
            <div className="flex items-baseline justify-between gap-4">
              <span className="font-sans text-[15px] text-ink">{city(x.from_name)} → {city(x.to_name)}</span>
              <span className="num shrink-0 font-mono text-[12px] text-ink-2">
                {x.before?.ms.toFixed(1)} → {x.after ? x.after.ms.toFixed(1) : "no route"} ms
                {x.delta_ms !== null ? <span className="text-route"> (+{x.delta_ms.toFixed(1)})</span> : null}
              </span>
            </div>
            {x.after ? (
              <div className="mt-0.5 font-sans text-[12px] text-ink-3">now via {list(x.after.cables.slice(0, 3).map(name))}{x.after.cables.length > 3 ? " …" : ""}</div>
            ) : null}
          </div>
        ))}
      </div>
      <p className="mt-4 max-w-[580px] font-sans text-[14px] leading-[22px] text-ink-2">
        The map routes around it, a few milliseconds slower, as it did in 2024.
        {r.stranded.length ? <> Cut off with no route left: <span className="text-[#FF4F2A]">{list(r.stranded.map((x) => city(x.name)))}</span>.</> : null}
        {r.strait.detour_cables_in_group.length ? (
          <> But the detours lean on {list(r.strait.detour_cables_in_group.map((c) => c.name))}, in the same Bab-el-Mandeb
            risk group as {r.strait.cables_in_group} cables: a second anchor there would hit the detours too.</>
        ) : null}
      </p>
      <Meta items={[
        ["Spans cut", r.spans_cut],
        ["Landing points", r.landing_points],
        ["Relate", `${(r.engine_ms / 1000).toFixed(1)} s, rolled back`],
      ]} />
      <button type="button" onClick={() => st.set({ replay: { running: false, result: null } })}
        className="mt-6 font-mono text-label uppercase text-ink-3 transition-colors hover:text-ink">
        ← Back to the planet scan
      </button>
    </Shell>
  );
}

export function ScanPanel() {
  const st = useMeshStore();
  const { scan } = st;
  const s = scan.summary;

  const start = async () => {
    // Count from the click, so cloning the sandbox stores is included in "this scan".
    st.set({ scan: { ...scan, running: true, done: 0, total: st.catalog.length, elapsedMs: 0, heat: {}, summary: null },
             ...(st.engine ? { engineBase: engineBase(st.engine, "this scan") } : {}) });
    try {
      await api.runScan();
    } catch (e) {
      st.set({ notice: (e as Error).message, scan: { ...scan, running: false } });
    }
  };
  const pick = (c: ScanCard) => st.set({ selectedCable: c.id, mode: "incident" });

  if (st.replay.result) return <ReplayPanel r={st.replay.result} />;

  if (scan.running) {
    return (
      <Shell>
        <Kicker>02 / Planet scan · running</Kicker>
        <div className="num flex items-baseline gap-3 font-mono font-medium tracking-[-0.05em]">
          <span className="text-[96px] leading-none text-ink">{scan.done}</span>
          <span className="text-[28px] text-ink-4">/ {scan.total || st.catalog.length}</span>
        </div>
        <Lead>cables cut, one what-if transaction each.</Lead>
        <div className="mt-6 h-[2px] w-full max-w-[440px] bg-rule">
          <div className="h-full bg-route transition-[width] duration-300" style={{ width: `${(100 * scan.done) / (scan.total || st.catalog.length)}%` }} />
        </div>
        <div className="num mt-3 font-mono text-[12px] text-ink-3">{(scan.elapsedMs / 1000).toFixed(1)} s</div>
        {scan.workers ? <Sandboxes n={scan.workers} /> : null}
      </Shell>
    );
  }

  if (s) {
    return (
      <>
        <div className="chapter-in absolute left-[64px] top-[clamp(100px,14vh,130px)] z-20 w-[560px]">
          <Kicker>02 / Planet scan</Kicker>
          <H1>
            {s.scenarios} cables cut
            <br />
            <span className="text-ink-3">in {(s.duration_ms / 1000).toFixed(0)} s</span>
          </H1>
          <Lead>Every subsea cable on Earth, failed once. Nothing was written to the live store.</Lead>
          <Meta items={[
            ["Strand stations", s.cables_that_island_stations],
            ["Stall training", s.cables_that_stall_training],
            ["Atlantic baseline", `${Math.round(s.baseline_transatlantic_tbps)} Tbps`],
          ]} />
          <Sandboxes n={s.workers} />
          <button type="button" onClick={start} className="mt-5 font-mono text-label uppercase text-ink-3 transition-colors hover:text-ink">
            Run again →
          </button>
          <ReplayLink />
        </div>
        <div className="pointer-events-none absolute inset-x-0 bottom-0 z-10 h-[50vh] bg-gradient-to-t from-ground via-ground/95 to-transparent" />
        <div className="chapter-in-late absolute bottom-[clamp(64px,9vh,96px)] left-[64px] right-[64px] z-20 grid grid-cols-3 gap-12">
        <Board
          title="Strands landing stations"
          cards={s.top_planet}
          line={(c) => `${c.isolated} in ${c.countries.length} ${c.countries.length === 1 ? "country" : "countries"}`}
          onPick={pick}
        />
        <Board
          title="Drains the Atlantic"
          cards={s.top_capacity}
          line={(c) => `-${c.capacity_loss.toFixed(0)} Tbps`}
          onPick={pick}
        />
        <Board
          title="Freezes our GPUs"
          cards={s.top_cluster}
          line={(c) => `${c.gpus.toLocaleString()} GPUs`}
          onPick={pick}
        />
        </div>
      </>
    );
  }

  return (
    <Shell>
      <Kicker>02 / Planet scan</Kicker>
      <H1>
        What if every cable
        <br />
        on Earth failed?
      </H1>
      <Lead>
        Fabric7 cuts all {st.catalog.length ? st.catalog.length.toLocaleString() : "of them"}, one at a time, each inside a Relate
        transaction that measures the damage and rolls back.
      </Lead>
      <Action onClick={start}>Run the planet scan</Action>
      <ReplayLink />
    </Shell>
  );
}

/* ------------------------------------------------------------------ ask the graph */

const SHOWN_ROWS = 6;

const EXAMPLES = [
  "Which training jobs depend on cables landing at Virginia Beach?",
  "Which five landing stations are closest to Virginia Beach, in km?",
  "What is the fewest number of optical spans between the IAD and DUB gateways?",
  "Which past incidents mention Dunant, and which cables took the traffic?",
];

export function AskPanel() {
  const st = useMeshStore();
  const [q, setQ] = useState("");
  const { loading, result, error } = st.askState;

  const submit = async (question: string) => {
    if (!question.trim() || loading) return;
    setQ(question);
    st.set({ askState: { loading: true, result: null, error: null },
             ...(st.engine ? { engineBase: engineBase(st.engine, "this question") } : {}) });
    try {
      const r = await api.ask(question);
      st.set({ askState: { loading: false, result: r, error: r.error ?? null } });
    } catch (e) {
      st.set({ askState: { loading: false, result: null, error: (e as Error).message } });
    }
  };

  const cols = result?.columns ?? [];
  const noKey = st.health?.llm_available === false;
  return (
    <Shell wide>
      {!result && !loading ? (
        <>
          <Kicker>03 / Ask</Kicker>
          <H1>Ask the graph</H1>
          {noKey && (
            <Lead>
              No model key is set, so the examples below run their hand-written Cypher through the same read-only
              EXPLAIN check. To ask your own questions, add GEMINI_API_KEY or ANTHROPIC_API_KEY to backend/.env and
              restart the backend.
            </Lead>
          )}
        </>
      ) : null}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          submit(q);
        }}
        className="mt-7"
      >
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Ask anything about the network"
          className="w-full border-b border-ink-4 bg-transparent pb-3 font-sans text-[19px] tracking-[-0.01em] text-ink placeholder:text-ink-4 focus:border-route focus:outline-none"
        />
      </form>
      {!result && !loading && (
        <div className="mt-5 space-y-2">
          {EXAMPLES.map((e) => (
            <button key={e} type="button" onClick={() => submit(e)} className="group block text-left font-sans text-[14px] text-ink-3 transition-colors hover:text-ink">
              <span className="mr-3 font-mono text-ink-4 group-hover:text-route">→</span>
              {e}
            </button>
          ))}
        </div>
      )}
      {loading && (
        <div className="mt-6 font-mono text-label uppercase text-route">
          <span className="caret">Grounding with full-text search, writing Cypher</span>
        </div>
      )}
      {error && <div className="mt-6 border-l border-fault pl-3 font-mono text-[12px] leading-[18px] text-fault">{error}</div>}
      {result && !result.error && (
        <div className="mt-6">
          <Meta items={[
            ["Relate", `${result.engine_ms?.toFixed(1)} ms`],
            ["Rows", `${result.row_count}${(result.row_count ?? 0) > SHOWN_ROWS ? `, first ${SHOWN_ROWS} shown` : ""}`],
            ["EXPLAIN", result.checked?.query_type === "r" ? "read-only ✓" : "checked"],
            ...(result.reference ? [["Cypher", "hand-written example, no model key"] as [string, ReactNode]] : []),
            ...(result.schema_types ? [["Schema", `live from Relate, ${result.schema_types} types`] as [string, ReactNode]] : []),
            ...(result.grounding && (result.grounding.stations.length || result.grounding.cables.length)
              ? [["Grounded", [...result.grounding.stations.map((x) => x.code), ...result.grounding.cables.map((x) => x.name)].join(", ")] as [string, ReactNode]]
              : []),
          ]} />
          <pre
            title="scroll for the full query"
            className="mt-4 max-h-[112px] overflow-y-auto whitespace-pre-wrap border-l border-ink-4 bg-panel/80 p-3 font-mono text-[11px] leading-[16px] text-code [mask-image:linear-gradient(to_bottom,black_72%,transparent)] hover:[mask-image:none]"
          >
            {result.cypher}
          </pre>
          {result.row_count === 0 && (
            <p className="mt-3 font-sans text-[13px] text-ink-2">
              Nothing in the graph matches right now. The answer reflects the live graph, including any cut or reroute.
            </p>
          )}
          <div className="mt-3 max-h-[150px] overflow-y-auto">
            <table className="w-full text-left font-sans text-[12px]">
              <thead>
                <tr>
                  {cols.slice(0, 4).map((c) => (
                    <th key={c} className="label pb-1.5 pr-3 font-normal">{c.replace(/_/g, " ")}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {(result.rows ?? []).slice(0, SHOWN_ROWS).map((r, i) => (
                  <tr key={i} className="border-t border-rule text-ink-1">
                    {cols.slice(0, 4).map((c) => (
                      <td key={c} className="max-w-[160px] truncate py-1 pr-3">
                        {Array.isArray(r[c]) ? (r[c] as unknown[]).join(", ") : String(r[c] ?? "")}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Shell>
  );
}

/* ------------------------------------------------------------------ proof */

const LOG_MIN = 0.1;
const LOG_MAX = 10_000;
const pct = (ms: number) =>
  Math.max(1.5, Math.min(100, (100 * (Math.log10(Math.max(ms, LOG_MIN)) - Math.log10(LOG_MIN))) / (Math.log10(LOG_MAX) - Math.log10(LOG_MIN))));
const fmt = (ms: number) => (ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : ms >= 100 ? `${Math.round(ms)} ms` : `${ms.toFixed(ms < 10 ? 2 : 1)} ms`);

const STAGES: [string, string][] = [
  ["snapshot", "Clone the store, cut the cable"],
  ["relate", "Relate"],
  ["export", "Same snapshot out"],
  ["sqlite", "SQLite"],
  ["duckdb", "DuckDB"],
];

type Row = { k: string; ms: number; hero?: boolean; timeout?: boolean; agree?: boolean | null };

function Bars({ title, rows, answer, note }: { title: string; rows: Row[]; answer: string; note?: string }) {
  return (
    <div>
      <div className="label">{title}</div>
      {rows.map((row) => (
        <div key={row.k} className="mt-3">
          <div className="num flex justify-between font-mono text-[12px]">
            <span className={row.hero ? "text-route" : "text-ink-1"}>{row.k}</span>
            <span className={row.hero ? "text-route" : row.timeout ? "text-fault" : "text-ink-1"}>
              {row.timeout ? `> ${fmt(row.ms)}, gave up` : fmt(row.ms)}
              {row.agree === false && <span className="text-fault"> / different answer</span>}
            </span>
          </div>
          <div className="mt-1.5 h-[3px] bg-rule">
            <div
              className={`h-full ${row.hero ? "bg-route" : row.timeout ? "bg-fault/70" : "bg-ink-2"}`}
              style={{ width: `${pct(row.ms)}%` }}
            />
          </div>
        </div>
      ))}
      <div className="mt-4 font-sans text-[13px] text-ink-1">{answer}</div>
      {note && <div className="mt-1 font-sans text-[12px] leading-[18px] text-ink-3">{note}</div>}
    </div>
  );
}

export function ProofPanel() {
  const st = useMeshStore();
  const { proof } = st;
  const r = proof.report;
  const incCable = st.snapshot?.incident?.cable_id ?? null;

  const start = async (id?: string) => {
    st.set({ notice: null, proof: { ...proof, running: true, stage: "snapshot", cableId: id ?? incCable, error: null } });
    try {
      await api.runProof(id);
    } catch (e) {
      st.set({ notice: (e as Error).message, proof: { ...useMeshStore.getState().proof, running: false, stage: null } });
    }
  };

  const picker = (
    <div className="mt-8 w-[420px]">
      <CablePicker value={null} label={r ? "Prove it on another cable" : "Pick a cable to prove it on"} onChange={(id) => start(id)} />
    </div>
  );

  if (proof.running) {
    const at = STAGES.findIndex(([k]) => k === proof.stage);
    const name = st.catalog.find((c) => c.id === proof.cableId)?.name ?? proof.cableId;
    return (
      <Shell wide>
        <Kicker>04 / Proof · running</Kicker>
        <H1>
          Measuring the
          <br />
          <span className="text-ink-3">{name} cut</span>
        </H1>
        <ol className="mt-8 w-[420px] border-b border-rule font-sans text-[14px]">
          {STAGES.map(([k, label], i) => (
            <li key={k} className={`flex items-baseline gap-3 border-t border-rule py-2.5 ${i < at ? "text-ink-2" : i === at ? "text-ink" : "text-ink-4"}`}>
              <span className={`num font-mono text-[10.5px] ${i < at ? "text-route" : ""}`}>{String(i + 1).padStart(2, "0")}</span>
              <span className={i === at ? "caret" : ""}>{label}</span>
            </li>
          ))}
        </ol>
      </Shell>
    );
  }

  if (!r) {
    return (
      <Shell>
        <Kicker>04 / Proof</Kicker>
        <H1>Why a graph database</H1>
        <Lead>
          Pick any cable. Fabric7 clones the Relate store, cuts the cable in the clone, then SQLite and DuckDB answer the
          agent&apos;s two questions on the very same snapshot. Same edges, hashed; same answers, checked.
        </Lead>
        {incCable ? <Action onClick={() => start()}>Prove it on this cut</Action> : picker}
      </Shell>
    );
  }

  const e = r.engines;
  const q = r.questions;
  const imp = q.hurt.answer.relate;
  const { n: lead, lower } = leadX(r);
  const hurtRows: Row[] = [
    { k: "Relate", ms: e.relate.hurt_ms, hero: true },
    { k: "SQLite", ms: e.sqlite.hurt_ms, timeout: e.sqlite.hurt_timed_out, agree: q.hurt.agree.sqlite },
    { k: "DuckDB", ms: e.duckdb.hurt_ms, timeout: e.duckdb.hurt_timed_out, agree: q.hurt.agree.duckdb },
  ];
  const detourRows: Row[] = [
    { k: "Relate", ms: e.relate.detour_ms, hero: true },
    { k: "SQLite", ms: e.sqlite.detour_ms, timeout: e.sqlite.detour_timed_out, agree: q.detour.agree.sqlite },
    { k: "DuckDB", ms: e.duckdb.detour_ms, timeout: e.duckdb.detour_timed_out, agree: q.detour.agree.duckdb },
  ];
  const route = q.detour.answer.relate;
  const hinted = e.sqlite.detour_hinted_ms;
  return (
    <Shell wide>
      <Kicker>04 / Proof · {r.cable_name} cut</Kicker>
      <H1>
        {lower ? "Over " : ""}{lead.toLocaleString()}x faster
        <br />
        <span className="text-ink-3">than SQLite or DuckDB on this cut</span>
      </H1>
      <div className="mt-8 grid max-w-[600px] grid-cols-2 gap-10">
        <Bars
          title="Who is hurt"
          rows={hurtRows}
          answer={imp.gpus ? `${imp.gpus.toLocaleString()} GPUs, ${imp.racks.toLocaleString()} racks, ${imp.hops} hops` : "No workload on this cable"}
        />
        <Bars
          title="Safest detour"
          rows={detourRows}
          answer={route != null ? `${q.detour.inputs.src} to ${q.detour.inputs.dst}, ${route.toFixed(1)} ms, ${q.detour.answer.hops} hops` : "No route in budget"}
          note={e.sqlite.detour_timed_out && hinted != null
            ? e.sqlite.detour_hinted_timed_out
              ? `SQLite cannot know the best route is ${e.sqlite.detour_hinted_hops} hops deep. Even told that, it gives up at the limit.`
              : `SQLite cannot know the best route is ${e.sqlite.detour_hinted_hops} hops deep. Told that, it takes ${fmt(hinted)}.`
            : undefined}
        />
      </div>
      <p className="mt-8 max-w-[600px] font-sans text-[13px] leading-[20px] text-ink-3">
        Same snapshot of {r.snapshot.edges.toLocaleString()} edges in all three{r.parity.verified ? `, sha256 ${r.parity.relate.slice(0, 8)} verified` : ""}.
        {" "}Wall-clock, median of {r.runs.relate}. Answers match{lower ? " where SQL finished" : ""}. SQL needs the graph exported into
        tables first ({fmt(r.snapshot.export_ms)}); Relate answers in the store, with transactions.
      </p>
      {picker}
    </Shell>
  );
}

/* ------------------------------------------------------------------ stress */

const STRESS_STAGES = ["Four cuts at once", "Duplicate alarm", "Stale capacity", "Stale topology", "Crash mid-change", "Cascading failures"];

function stressSummary(s: StressScenario): string {
  if (s.rounds?.length) {
    const ok = s.rounds.filter((r) => r.status === "APPLIED").length;
    const last = s.rounds[s.rounds.length - 1];
    return last.status === "APPLIED" ? `${ok} reroutes` : `${ok} reroutes, then refused`;
  }
  const applied = s.actions.filter((a) => a.status === "APPLIED").length;
  return `${applied} applied · ${s.rejected} blocked`;
}

function Rounds({ rounds }: { rounds: StressRound[] }) {
  return (
    <ol className="mt-3 font-mono text-[11.5px] leading-[18px]">
      {rounds.map((r) => {
        const ok = r.status === "APPLIED";
        return (
          <li key={r.round} className="grid grid-cols-[22px_1fr_auto] gap-x-3 border-t border-rule py-1.5">
            <span className="num text-ink-3">{String(r.round).padStart(2, "0")}</span>
            <span className="min-w-0">
              <span className="text-fault">✕ {r.cut.join(", ")}</span>
              <br />
              <span className={ok ? "text-ink-1" : "text-ink-2"}>{ok ? `→ ${r.via.join(" + ")}` : `→ ${(r.detail ?? r.status).replace(/\d+\.\d{2,}/g, (n) => (+n).toFixed(1))}`}</span>
            </span>
            <span className={`num self-end ${ok ? "text-route" : "text-fault"}`}>
              {ok && r.latency_ms != null ? `${r.latency_ms.toFixed(1)} / ${r.ceiling_ms?.toFixed(1)} ms` : "down, reported"}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

export function StressPanel() {
  const st = useMeshStore();
  const { stress } = st;
  const r = stress.report;
  const [open, setOpen] = useState<string | null>("cascade");

  useEffect(() => {
    if (stress.report || stress.running) return;
    api.stress().then((s) => {
      const cur = useMeshStore.getState().stress;
      if (!cur.report && !cur.running) st.set({ stress: { running: s.running, stage: s.stage, report: s.report, error: s.error } });
    }).catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const start = async () => {
    st.set({ notice: null, stress: { ...stress, running: true, stage: STRESS_STAGES[0], error: null } });
    try {
      await api.runStress();
    } catch (e) {
      st.set({ notice: (e as Error).message, stress: { ...useMeshStore.getState().stress, running: false, stage: null } });
    }
  };

  if (stress.running) {
    const at = Math.max(0, STRESS_STAGES.indexOf(stress.stage ?? STRESS_STAGES[0]));
    return (
      <Shell wide>
        <Kicker>05 / Stress · running</Kicker>
        <H1>
          Breaking it
          <br />
          <span className="text-ink-3">on a cloned store</span>
        </H1>
        <ol className="mt-8 w-[420px] border-b border-rule font-sans text-[14px]">
          {STRESS_STAGES.map((label, i) => (
            <li key={label} className={`flex items-baseline gap-3 border-t border-rule py-2.5 ${i < at ? "text-ink-2" : i === at ? "text-ink" : "text-ink-4"}`}>
              <span className={`num font-mono text-[10.5px] ${i < at ? "text-route" : ""}`}>{String(i + 1).padStart(2, "0")}</span>
              <span className={i === at ? "caret" : ""}>{label}</span>
            </li>
          ))}
        </ol>
      </Shell>
    );
  }

  if (!r) {
    return (
      <Shell>
        <Kicker>05 / Stress</Kicker>
        <H1>When everything goes wrong at once</H1>
        <Lead>
          Four cables cut in the same instant. Two operators answering one alarm. A plan that goes stale before it lands. A
          crash half-way through a change. A cascade that keeps cutting whatever the traffic moves onto. Fabric7 runs it all
          on a clone of the Relate store, then audits the books.
        </Lead>
        <Meta items={[["Scenarios", "6"], ["Takes", "under a minute"], ["Live store", "untouched"]]} />
        <Action onClick={start}>Run the stress test</Action>
      </Shell>
    );
  }

  return (
    <Shell wide>
      <Kicker tone={r.passed ? "" : "text-fault"}>05 / Stress · {r.scenarios.length} scenarios on a cloned store</Kicker>
      <H1>
        {r.checks_passed} of {r.checks} checks held
        <br />
        <span className="text-ink-3">{r.passed ? "under failures that pile up" : "some did not: see below"}</span>
      </H1>
      <Meta items={[
        ["Changes", r.transactions.toLocaleString()],
        ["Refused or rolled back", r.rejected.toLocaleString()],
        ["Took", fmt(r.total_ms)],
      ]} />
      <div className="mt-5 max-h-[max(260px,calc(100vh-380px))] max-w-[600px] overflow-y-auto border-b border-rule pr-2">
        {r.scenarios.map((s) => {
          const isOpen = open === s.key;
          return (
            <div key={s.key} className="border-t border-rule">
              <button
                type="button"
                onClick={() => setOpen(isOpen ? null : s.key)}
                className="group flex w-full items-baseline justify-between gap-4 py-2.5 text-left"
              >
                <span className="flex items-baseline gap-3">
                  <span className={`font-mono text-[11px] ${s.passed ? "text-route" : "text-fault"}`}>{s.passed ? "✓" : "✕"}</span>
                  <span className="font-sans text-[15px] tracking-[-0.01em] text-ink group-hover:text-route">{s.title}</span>
                </span>
                <span className="num shrink-0 font-mono text-[12px] text-ink-2">
                  {stressSummary(s)} <span className="text-ink-3">{isOpen ? "−" : "+"}</span>
                </span>
              </button>
              {isOpen && (
                <div className="pb-4 pl-6">
                  <p className="font-sans text-[13px] leading-[20px] text-ink-1">{s.question}</p>
                  <ul className="mt-2 font-sans text-[12.5px] leading-[19px] text-ink-2">
                    {s.story.map((line) => <li key={line}>{line}</li>)}
                  </ul>
                  {s.rounds && <Rounds rounds={s.rounds} />}
                  <ul className="mt-3 font-mono text-[11.5px] leading-[18px]">
                    {s.checks.map((c) => (
                      <li key={c.name} className="flex gap-2" title={c.detail}>
                        <span className={c.ok ? "text-route" : "text-fault"}>{c.ok ? "✓" : "✕"}</span>
                        <span className="text-ink-1">{c.name}</span>
                        <span className="truncate text-ink-3">{c.detail}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          );
        })}
      </div>
      <div className="mt-3 flex max-w-[600px] items-baseline justify-between gap-6">
        <p className="font-sans text-[12px] leading-[18px] text-ink-3" title="No span over-reserved, every reservation backed by a tunnel, every outage reported, latency budgets and trenches respected, and each reset hashes back to the baseline.">
          Audited against the graph, not against what the operators claim.
        </p>
        <button type="button" onClick={start} className="shrink-0 font-mono text-[11px] uppercase tracking-[0.08em] text-ink-3 hover:text-route">
          Run it again →
        </button>
      </div>
    </Shell>
  );
}
