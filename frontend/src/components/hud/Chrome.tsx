"use client";

import { api } from "@/lib/api";
import { useMeshStore, type Mode } from "@/store/useMeshStore";

const MODES: { key: Mode; label: string }[] = [
  { key: "incident", label: "Incident" },
  { key: "scan", label: "Planet scan" },
  { key: "ask", label: "Ask" },
  { key: "proof", label: "Proof" },
  { key: "stress", label: "Stress" },
];

/** The mark: seven fibres, one of them lit. */
function Mark() {
  return (
    <svg width="18" height="14" viewBox="0 0 18 14" aria-hidden className="shrink-0">
      {[0, 2, 4, 6, 8, 10, 12].map((y, i) => (
        <rect key={y} x="0" y={y} width={i === 3 ? 18 : 11} height="1" fill={i === 3 ? "#D4F25A" : "#EEF4FB"} opacity={i === 3 ? 1 : 0.55} />
      ))}
    </svg>
  );
}

export function TopBar() {
  const st = useMeshStore();
  const up = st.health?.store === "open";

  const reset = async () => {
    let snap;
    try {
      snap = await api.reset(); // the server refuses while the agent is still working
    } catch (e) {
      st.set({ notice: (e as Error).message });
      return;
    }
    st.clearRun();
    // Back to the start: the Incident tab's "Which cable breaks?" screen, whichever tab Reset was pressed on.
    st.set({ notice: null, mode: "incident", drawerOpen: false });
    st.setSnapshot(snap);
    const [tunnels, health, faultCables] = await Promise.all([api.tunnels(), api.health(), api.cables()]);
    st.set({ tunnels, health, faultCables, askState: { loading: false, result: null, error: null } });
  };

  return (
    <header className="absolute inset-x-0 top-0 z-30 flex items-start justify-between px-16 pt-7">
      <div className="flex items-center gap-3">
        <Mark />
        <span className="font-mono text-[13px] font-medium uppercase tracking-[0.22em] text-ink">Fabric7</span>
        <span className="ml-3 hidden font-mono text-label uppercase text-ink-3 xl:inline">Cross-layer restoration</span>
      </div>

      <nav className="flex items-center gap-8">
        {MODES.map((m, i) => {
          const on = st.mode === m.key;
          return (
            <button
              key={m.key}
              type="button"
              onClick={() => st.set({ mode: m.key })}
              className={`group relative pb-2 text-left transition-colors ${on ? "text-ink" : "text-ink-3 hover:text-ink-1"}`}
            >
              <span className="mr-2 font-mono text-[10.5px] tracking-[0.1em] text-ink-4 group-hover:text-ink-3">{String(i + 1).padStart(2, "0")}</span>
              <span className="font-sans text-[13px] tracking-[-0.005em]">{m.label}</span>
              <span className={`absolute inset-x-0 -bottom-px h-px transition-colors ${on ? "bg-route" : "bg-transparent"}`} />
            </button>
          );
        })}
      </nav>

      <div className="flex items-center gap-6 font-mono text-label uppercase">
        <a
          href="https://www.submarinecablemap.com"
          target="_blank"
          rel="noreferrer"
          className="text-ink-3 transition-colors hover:text-ink-1"
          title="Cable and landing-station data: TeleGeography Submarine Cable Map, CC BY-NC-SA 3.0"
        >
          Data · TeleGeography
        </a>
        <span className="flex items-center gap-2 text-ink-2" title={up ? "The embedded Relate store is open in the backend process" : "The backend is not reachable"}>
          <span className={`h-[6px] w-[6px] rounded-full ${up ? "bg-route" : "bg-fault"}`} />
          {up ? "Relate · open" : "Offline"}
        </span>
        <button type="button" onClick={reset} className="border border-rule px-3 py-1.5 text-ink-2 transition-colors hover:border-ink-3 hover:text-ink">
          Reset
        </button>
      </div>
    </header>
  );
}
