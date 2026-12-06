"use client";

import { useEffect, useState } from "react";
import { useMeshStore } from "@/store/useMeshStore";

const HOT_S = 1.6;

/** Short names for what Relate did; the full description lives in the tooltip. */
const LABEL: Record<string, string> = {
  traversal: "Multi-hop",
  shortest: "SHORTEST",
  weighted: "Latency search",
  whatif: "Rolled back",
  clone: "Store clones",
  mutation: "ACID writes",
  search: "Full-text",
  vector: "Vector",
  temporal: "Temporal",
  geo: "Geo",
  text2cypher: "Text→Cypher",
};

const fmtCount = (n: number) => (n >= 10_000 ? `${(n / 1000).toFixed(1)}k` : n.toLocaleString());

/** The Relate engine in one line: what this run has asked of it, each kind lit while it runs. */
export default function EngineBar() {
  const engine = useMeshStore((s) => s.engine);
  const base = useMeshStore((s) => s.engineBase);
  const receivedAt = useMeshStore((s) => s.engineReceivedAt);
  const set = useMeshStore((s) => s.set);
  const [, tick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => tick((t) => t + 1), 250);
    return () => clearInterval(id);
  }, []);
  const since = receivedAt ? (performance.now() - receivedAt) / 1000 : 0;
  const sessionTotal = engine?.total_calls ?? 0;
  const runTotal = Math.max(0, sessionTotal - (base?.total ?? 0));
  const scope = base?.scope ?? "idle";
  const idle = scope === "idle";

  return (
    <footer className="absolute inset-x-0 bottom-0 z-30 px-16 pb-[clamp(14px,2.6vh,22px)]">
      <button
        type="button"
        onClick={() => set({ drawerOpen: true })}
        title="Left: every statement Fabric7 has sent to its embedded Relate store since the backend started. Right: the current run (this incident, scan, proof or question), by kind of work. The screen's own refresh queries are not counted. Click to open the queries and the store."
        className="flex w-full flex-wrap items-baseline gap-x-6 gap-y-1 border-t border-rule pt-3 text-left font-mono text-[11px] uppercase tracking-[0.08em] text-ink-3 transition-colors hover:text-ink-2"
      >
        <span className="text-ink">Relate</span>
        <span className="text-ink-3">embedded</span>
        <span className="num">{sessionTotal.toLocaleString()} statements</span>
        {!idle && (
          <span className="num">
            <span className="text-ink-1">{scope}</span> {runTotal.toLocaleString()}
          </span>
        )}
        {!idle && (engine?.capabilities ?? []).map((c) => {
          const n = Math.max(0, c.calls - (base?.by[c.key] ?? 0));
          // Only the work that actually ran; index lookups overlap the other counts, so they are not listed.
          if (!n || c.key === "index") return null;
          const hot = c.age_s !== null && c.age_s + since < HOT_S && n > 0;
          return (
            <span key={c.key} title={`${c.name}: ${c.does}`} className={`transition-colors duration-300 ${hot ? "text-signal" : "text-ink-2"}`}>
              {LABEL[c.key] ?? c.name} <span className="num">{fmtCount(n)}</span>
            </span>
          );
        })}
        <span className="ml-auto text-ink-3">Under the hood ↑</span>
      </button>
    </footer>
  );
}
