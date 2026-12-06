"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { CableMeta } from "@/lib/types";
import { useMeshStore } from "@/store/useMeshStore";

const CARRIES: Record<string, string> = {
  GRADIENT_SYNC: "live training",
  CHECKPOINT_BURST: "checkpoints",
  BULK_BACKUP: "backups",
};

export function carries(c: CableMeta) {
  return c.traffic.length ? c.traffic.map((t) => CARRIES[t] ?? t).join(", ") : null;
}

function facts(c: CableMeta) {
  return [c.rfs ? `${c.rfs}` : null, c.length_km ? `${Math.round(c.length_km).toLocaleString()} km` : null, `${c.capacity_tbps} Tbps`]
    .filter(Boolean)
    .join("  ·  ");
}

/** Loads the full cable catalog once per session. */
export function useCatalog() {
  const catalog = useMeshStore((s) => s.catalog);
  const set = useMeshStore((s) => s.set);
  useEffect(() => {
    if (!catalog.length) api.catalog().then((c) => set({ catalog: c })).catch(() => undefined);
  }, [catalog.length, set]);
  return catalog;
}

/** Searchable dropdown of every subsea cable, with metadata. */
const FOOTER_PX = 100;

export default function CablePicker({
  value,
  onChange,
  exclude,
  label = "Which cable breaks?",
}: {
  value: string | null;
  onChange: (id: string) => void;
  exclude?: string | null;
  label?: string;
}) {
  const catalog = useCatalog();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  // Open toward the side with room, and size the list to fit: the picker can sit near the bottom of the screen.
  const [place, setPlace] = useState<{ up: boolean; listMax: number }>({ up: false, listMax: 300 });
  const box = useRef<HTMLDivElement>(null);

  const toggle = () => {
    if (!open && box.current) {
      const r = box.current.getBoundingClientRect();
      const below = window.innerHeight - r.bottom - FOOTER_PX; // the engine bar owns the bottom of the screen
      const above = r.top - 24;
      const up = below < 360 && above > below;
      setPlace({ up, listMax: Math.max(160, Math.min(300, (up ? above - 70 : below - 70))) });
    }
    setOpen((o) => !o);
  };
  const selected = catalog.find((c) => c.id === value) ?? null;

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, []);

  const list = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return catalog.filter(
      (c) =>
        c.id !== exclude &&
        (!needle ||
          c.name.toLowerCase().includes(needle) ||
          c.owners.toLowerCase().includes(needle) ||
          c.countries.some((x) => x.toLowerCase().includes(needle)) ||
          c.stations.some((x) => x.toLowerCase().includes(needle))),
    );
  }, [catalog, q, exclude]);

  return (
    <div ref={box} className="relative w-[460px]">
      <div className="label">{label}</div>
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        aria-haspopup="listbox"
        className={`mt-2.5 flex w-full items-center justify-between border bg-panel px-4 py-3 text-left transition-colors ${
          open ? "border-ink-3" : "border-rule hover:border-ink-4"
        }`}
      >
        <span className="min-w-0">
          <span className="block truncate font-sans text-[16px] tracking-[-0.01em] text-ink">{selected?.name ?? "Choose a cable"}</span>
          {selected && <span className="num mt-0.5 block truncate font-mono text-[11px] text-ink-3">{facts(selected)}</span>}
        </span>
        <span className="num ml-4 shrink-0 font-mono text-[11px] text-ink-3">{catalog.length} ▾</span>
      </button>

      {open && (
        <div className={`absolute left-0 z-50 w-[520px] overflow-hidden ${place.up ? "bottom-full mb-1" : "top-full mt-1"} border border-ink-4 bg-panel`}>
          <input
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search cable, owner, country or landing station"
            className="w-full border-b border-rule bg-raise px-4 py-3 font-sans text-[14px] text-ink placeholder:text-ink-3 focus:outline-none"
          />
          <div className="overflow-y-auto py-1" style={{ maxHeight: place.listMax }}>
            {list.slice(0, 120).map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => {
                  onChange(c.id);
                  setOpen(false);
                  setQ("");
                }}
                className={`block w-full border-l-2 px-4 py-2 text-left transition-colors hover:bg-raise ${c.id === value ? "border-route bg-raise" : "border-transparent"}`}
              >
                <span className="flex items-baseline justify-between gap-3">
                  <span className="truncate font-sans text-[14px] text-ink">{c.name}</span>
                  <span className="num shrink-0 font-mono text-[11px] text-ink-3">{facts(c)}</span>
                </span>
                <span className="flex items-baseline justify-between gap-3">
                  <span className="truncate font-sans text-[12px] text-ink-3">{c.countries.join(", ")}</span>
                  {carries(c) ? (
                    <span className="shrink-0 font-mono text-[11px] uppercase tracking-[0.06em] text-route">{carries(c)}</span>
                  ) : c.isolates.length ? (
                    <span className="shrink-0 font-mono text-[11px] uppercase tracking-[0.06em] text-fault">isolates {c.isolates.length} countries</span>
                  ) : null}
                </span>
              </button>
            ))}
            {!list.length && <div className="px-4 py-3 font-sans text-[13px] text-ink-3">No cable matches.</div>}
            {list.length > 120 && (
              <div className="px-4 py-2 font-sans text-[12px] text-ink-3">{list.length - 120} more, refine the search</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

/** Compact metadata card for the chosen cable. */
export function CableCard({ id }: { id: string | null }) {
  const catalog = useCatalog();
  const c = catalog.find((x) => x.id === id);
  if (!c) return null;
  // Two lines at most: what it carries, and what its failure does. The rest lives in the dropdown.
  const rows: [string, string][] = [["Carries", carries(c) ?? "none of our workloads"]];
  if (c.isolates.length) rows.push(["If it fails", `isolates ${c.isolates.slice(0, 3).join(", ")}${c.isolates.length > 3 ? ` +${c.isolates.length - 3}` : ""}`]);
  else if (c.atlantic_loss_tbps) rows.push(["If it fails", `-${Math.round(c.atlantic_loss_tbps)} Tbps across the Atlantic`]);
  return (
    <div className="mt-4 w-[460px] space-y-1.5 text-[13px]">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[96px_1fr] gap-3">
          <span className="label pt-[2px]">{k}</span>
          <span className="truncate font-sans text-ink-1" title={v}>
            {v}
          </span>
        </div>
      ))}
    </div>
  );
}
