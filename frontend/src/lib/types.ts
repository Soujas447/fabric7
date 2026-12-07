export type Station = {
  id: string;
  code: string;
  name: string;
  lat: number;
  lon: number;
  country_iso: string;
  kind: "LANDING_STATION" | "DC_GATEWAY";
};

export type Cable = {
  id: string;
  name: string;
  rfs: number | null;
  lines: [number, number][][];
};

export type SpanGeometry = Record<string, [number, number][]>;

export type CypherTrace = {
  label: string;
  cypher: string;
  params: Record<string, unknown>;
  engine_ms: number;
  wall_ms: number;
  rows: number;
  stats: Record<string, number>;
};

export type Hop = {
  from: string;
  to: string;
  cable: string;
  span_id: string;
  medium: "SUBSEA" | "BACKHAUL";
  latency_ms: number;
  srlg_id: string;
  available_capacity_tbps: number;
};

export type Candidate = {
  hop_sequence: string[];
  cables_used: string[];
  total_latency_ms: number | null;
  within_ceiling: boolean;
  srlg_isolation_verified: boolean;
  capacity_verified: boolean;
  hops: Hop[];
};

export type ToolResult = Record<string, any> & {
  cypher_trace?: CypherTrace[];
  engine_ms?: number;
  wall_ms?: number;
};

export type AgentStep = {
  step: number;
  tool: string;
  arguments?: Record<string, unknown>;
  result?: ToolResult;
  tool_wall_ms?: number;
};

export type AgentResult = {
  restored: boolean;
  mode: "playbook" | "llm";
  reason?: string | null;
  summary?: string;
  detour: Candidate | null;
  traffic_class?: string;
  rerouted_tunnels?: string[];
  still_down?: { tunnel_id: string; traffic_class: string }[];
  restored_rings?: string[];
  restored_gpus?: number;
  spectrum_tbps?: number;
  ceiling_ms?: number;
  baseline_latency_ms?: number;
  detour_latency_ms?: number | null;
  latency_delta_ms?: number;
  jitter_budget_ms?: number;
  advisories?: string[];
  graph_engine_ms: number;
  graph_wall_ms: number;
  agent_wall_ms: number;
};

export type Incident = {
  incident_id: string;
  kind: string;
  cable_id: string;
  cable_name: string;
  severed_spans: { span_id: string; geo_id: string; from: string; to: string; srlg_id: string }[];
  fault_coordinate: { lon: number; lat: number } | null;
  started_at: number;
  agent_started_at: number | null;
  resolved_at: number | null;
  stall_active: boolean;
  degraded: boolean;
  blast_radius: ToolResult;
  sever_trace: CypherTrace;
  agent: (AgentResult & { steps?: { tool: string; result: ToolResult }[] }) | null;
};

export type Snapshot = {
  server_time: number;
  incident: Incident | null;
  stall_active: boolean;
  stall_seconds: number;
  loss_rate_usd_s: number;
  loss_usd: number;
  loss_rate_usd_hr: number;
  legacy_reconvergence_s: number;
};

export type FaultCable = { id: string; name: string; tunnels: string[]; traffic_classes: string[] };

export type Tunnel = {
  id: string;
  traffic_class: string;
  state: string;
  required_bandwidth_gbps: number;
  baseline_latency_ms: number;
  current_latency_ms: number;
  route_codes: string[];
  route_span_ids: string[];
  carried_by: string[];
};

export type Health = {
  store: "open" | "unavailable";
  engine?: "relate";
  stations?: number;
  active_spans?: number;
  jobs?: number;
  llm_provider?: string;
  llm_model?: string;
  /** false when no model key is configured: the Playbook agent still works */
  llm_available?: boolean;
  flagship?: { name: string; gpus: number; sync_ms: number; jitter_ms: number } | null;
};

/** GET /api/store: what the embedded Relate store holds. */
export type StoreInfo = {
  engine: "relate";
  version: string | null;
  path: string;
  layout: string;
  bytes_on_disk: number;
  nodes: number;
  relationships: number;
  labels: { label: string; n: number }[];
  relationship_types: { type: string; n: number }[];
  indexes: { name: string; type: string; entityType: string; labelsOrTypes: string[]; properties: string[] }[];
};

/** GET /api/memory: incidents recalled from the full-text index. */
export type MemoryHit = {
  incident: string;
  summary: string | null;
  cable: string | null;
  rerouted_via: string[];
  agent?: string | null;
  gpus_restored?: number | null;
  resolved_at?: number | null;
  fixed_at?: string | null;
  restore_ms?: number | null;
  score?: number;
};
/** Time to restore across every remembered incident: Relate DURATIONs, aggregated with percentileCont. */
export type RestoreStats = {
  incidents: number; mean_ms?: number; p50_ms?: number; p90_ms?: number; last_fixed_at?: string; cables?: number;
};
export type MemoryResult = { query: string; incidents: MemoryHit[]; engine_ms?: number; stats?: RestoreStats };
/** A past outage on another cable with the same impact profile, found by vector search. */
export type Precedent = {
  cable_id: string; cable: string; incident: string; similarity: number; rerouted_via: string[];
  restore_ms: number | null; agent_ms: number | null; fixed_at: string | null; agent: string | null;
  gpus_restored: number | null;
};

export type CableMeta = {
  id: string;
  name: string;
  length_km: number | null;
  capacity_tbps: number;
  capacity_model: string;
  rfs: number | null;
  owners: string;
  risk: number | null;
  risk_rank: number | null;
  isolates: string[];
  atlantic_loss_tbps: number | null;
  gpus_at_risk: number | null;
  stations: string[];
  countries: string[];
  traffic: string[];
};

export type ProofEngine = "relate" | "sqlite" | "duckdb";
export type SqlEngine = Exclude<ProofEngine, "relate">;
export type ProofImpact = { gpus: number; servers: number; racks: number; halls: number; campuses: string[]; rings: number; hops: number };
export type LiveProof = {
  cable_id: string;
  cable_name: string;
  generated_at: string;
  duration_s: number;
  runs: Record<ProofEngine, number>;
  snapshot: { copy_ms: number; severed_spans: number; export_ms: number; edges: number };
  parity: Record<ProofEngine, string> & { verified: boolean };
  questions: {
    hurt: { label: string; answer: Record<ProofEngine, ProofImpact>; agree: Record<SqlEngine, boolean | null> };
    detour: {
      label: string;
      inputs: { src: string; dst: string; srlg: string; req: number; ceiling: number; source: string };
      answer: Record<ProofEngine, number | null> & { hops: number };
      agree: Record<SqlEngine, boolean | null>;
    };
  };
  engines: {
    relate: { hurt_ms: number; detour_ms: number; total_ms: number; hurt_engine_ms: number; detour_engine_ms: number };
    sqlite: {
      hurt_ms: number; detour_ms: number; total_ms: number; timed_out: boolean; hurt_timed_out: boolean;
      detour_timed_out: boolean; detour_hinted_ms: number | null; detour_hinted_hops: number | null; detour_hinted_timed_out?: boolean;
    };
    duckdb: { hurt_ms: number; detour_ms: number; total_ms: number; timed_out: boolean; hurt_timed_out: boolean; detour_timed_out: boolean };
  };
  speedup: {
    vs_sqlite: number; vs_sqlite_is_lower_bound: boolean; vs_duckdb: number; vs_duckdb_is_lower_bound: boolean;
    sql_timeout_s: number;
  };
};
export type ProofState = { running: boolean; stage: string | null; cableId: string | null; report: LiveProof | null; error: string | null };

/** Relate's lead over the faster of the two SQL engines: the conservative headline. */
export function vsSql(r: LiveProof): { x: number; lower: boolean } {
  const sp = r.speedup;
  return sp.vs_duckdb < sp.vs_sqlite
    ? { x: sp.vs_duckdb, lower: sp.vs_duckdb_is_lower_bound }
    : { x: sp.vs_sqlite, lower: sp.vs_sqlite_is_lower_bound };
}

/* The headline multiple. A lower bound (SQL hit its time limit) rounds down, so "over 11x" never means 11.5. */
/** A real cable event replayed on the real map, measured inside a rolled-back Relate transaction. */
export type ReplayRoute = {
  from: string; to: string; from_name: string; to_name: string;
  before: { ms: number; cables: string[]; hops: string[] } | null;
  after: { ms: number; cables: string[]; hops: string[] } | null;
  delta_ms: number | null; used_cut_cables: boolean; after_in_strait: string[];
};
export type Replay = {
  event: { id: string; title: string; summary: string; sources: string[] };
  cables: { id: string; name: string }[];
  spans_cut: number;
  landing_points: number;
  stranded: { code: string; name: string; country: string }[];
  routes: ReplayRoute[];
  strait: { risk_group: string; cables_in_group: number; detour_cables_in_group: { id: string; name: string }[] };
  detour_cables: string[];
  engine_ms: number;
  wall_ms: number;
  written: boolean;
};

export function leadX(r: LiveProof): { n: number; lower: boolean } {
  const { x, lower } = vsSql(r);
  return { n: lower ? Math.floor(x) : Math.round(x), lower };
}

/* Stress test: concurrent cuts, stale plans, a crash mid-change, a cascade, on a cloned store. */
export type StressCheck = { name: string; ok: boolean; detail: string };
export type StressAction = {
  operator: string; attempt: number; cut: string; traffic_class: string; tunnels: string[]; status: string;
  detail: string | null; via: string[]; latency_ms: number | null; ceiling_ms: number; required_tbps: number;
};
export type StressRound = {
  round: number; cut: string[]; status: string; via: string[]; latency_ms: number | null; ceiling_ms: number | null;
  detail: string | null; invariants_held: boolean;
};
export type StressScenario = {
  key: string; title: string; question: string; story: string[]; passed: boolean; checks: StressCheck[];
  actions: StressAction[]; rounds: StressRound[] | null; ms: number; transactions: number; rejected: number;
};
export type StressReport = {
  passed: boolean; scenarios: StressScenario[]; checks: number; checks_passed: number; transactions: number;
  rejected: number; clone_ms: number; total_ms: number; finished_at: number; sandbox: string;
};
export type StressState = { running: boolean; stage: string | null; report: StressReport | null; error: string | null };
