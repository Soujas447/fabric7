"use client";

import { useMemo } from "react";
import { useFrame, useThree } from "@react-three/fiber";
import * as THREE from "three";
import { GLOBE_RADIUS, haversineKm, lonLatToVec3 } from "@/lib/geo";
import type { Station } from "@/lib/types";
import { useMeshStore } from "@/store/useMeshStore";

const PIN_ALTITUDE = 0.003;

const vertexShader = /* glsl */ `
  attribute float aKind;
  varying float vKind;
  varying float vFacing;
  void main() {
    vKind = aKind;
    vec4 world = modelMatrix * vec4(position, 1.0);
    vFacing = dot(normalize(world.xyz), normalize(cameraPosition - world.xyz));
    vec4 mv = viewMatrix * world;
    gl_PointSize = (aKind > 0.5 ? 9.0 : 3.2) * (2.2 / -mv.z);
    gl_Position = projectionMatrix * mv;
  }
`;

const fragmentShader = /* glsl */ `
  varying float vKind;
  varying float vFacing;
  void main() {
    vec2 c = gl_PointCoord - 0.5;
    float r = length(c);
    if (r > 0.5) discard;
    float alpha;
    vec3 col;
    if (vKind > 0.5) {
      // Data-centre gateway: thin pale ring with a chartreuse core.
      float ring = smoothstep(0.5, 0.42, r) * smoothstep(0.30, 0.38, r);
      float core = smoothstep(0.16, 0.0, r);
      col = mix(vec3(0.933, 0.957, 0.984), vec3(0.831, 0.949, 0.353), core);
      alpha = max(ring, core);
    } else {
      col = vec3(0.882, 0.929, 0.984);
      alpha = smoothstep(0.5, 0.1, r) * 0.55;
    }
    alpha *= smoothstep(0.0, 0.2, vFacing);
    gl_FragColor = vec4(col, alpha);
  }
`;

type Tone = "silica" | "amber" | "fault";

/** Leader-line placements tried in order when labels would collide. */
const PLACEMENTS = [
  { up: true, right: true, len: 28 },
  { up: false, right: true, len: 26 },
  { up: true, right: false, len: 54 },
] as const;
const COLLISION_KM = 650;

type Placed = { station: Station; tone: Tone; placement: number };

// Label elements live in a plain DOM overlay beside the canvas (LandingLabels). The projector inside the
// canvas moves them every frame. No nested React roots, so nothing to tear down when labels change.
const labelEls = new Map<string, HTMLDivElement>();

function LabelProjector({ labels }: { labels: Placed[] }) {
  const { camera, size } = useThree();
  const anchors = useMemo(
    () => labels.map((l) => [l.station.code, lonLatToVec3(l.station.lon, l.station.lat, GLOBE_RADIUS + PIN_ALTITUDE)] as const),
    [labels],
  );
  const tmp = useMemo(() => new THREE.Vector3(), []);
  const dir = useMemo(() => new THREE.Vector3(), []);
  useFrame(() => {
    for (const [code, anchor] of anchors) {
      const el = labelEls.get(code);
      if (!el) continue;
      const facing = dir.copy(camera.position).sub(anchor).normalize().dot(tmp.copy(anchor).normalize());
      tmp.copy(anchor).project(camera);
      const x = (tmp.x * 0.5 + 0.5) * size.width;
      const y = (-tmp.y * 0.5 + 0.5) * size.height;
      el.style.transform = `translate3d(${x}px, ${y}px, 0)`;
      el.style.opacity = String(THREE.MathUtils.smoothstep(facing, 0.05, 0.3));
    }
  });
  return null;
}

function Label({ station, tone, placement }: Placed) {
  const color = tone === "amber" ? "text-route" : tone === "fault" ? "text-fault" : "text-ink";
  const rule = tone === "amber" ? "bg-route/60" : tone === "fault" ? "bg-fault/70" : "bg-ink/40";
  const p = PLACEMENTS[placement];
  const elbowY = p.up ? -p.len : p.len;
  return (
    <div
      ref={(el) => {
        if (el) labelEls.set(station.code, el);
        return () => {
          if (labelEls.get(station.code) === el) labelEls.delete(station.code);
        };
      }}
      className="absolute left-0 top-0 h-0 w-0 select-none"
      style={{ opacity: 0, zIndex: 5 }}
    >
      <div className={`absolute w-px ${rule}`} style={{ left: 0, top: p.up ? -p.len : 0, height: p.len }} />
      <div className={`absolute h-px w-3 ${rule}`} style={{ top: elbowY, left: p.right ? 0 : -12 }} />
      <div
        className={`absolute whitespace-nowrap font-mono text-hud ${color}`}
        style={{ top: elbowY - 7, left: p.right ? 16 : -16, transform: p.right ? undefined : "translateX(-100%)" }}
      >
        <span className="tracking-[0.14em]">{station.code}</span>
      </div>
    </div>
  );
}

/** Station labels, drawn as ordinary DOM over the globe. Render next to the <Canvas>, not inside it. */
export function LandingLabels() {
  const labels = useLabels();
  return (
    <div className="pointer-events-none absolute inset-0 overflow-hidden">
      {labels.map((l) => (
        <Label key={l.station.code} {...l} />
      ))}
    </div>
  );
}

/**
 * Diegetic labels in priority order: gateways, then detour landfalls. Nothing else is labelled.
 * Nearby labels take alternate leader placements; a label with no free placement is dropped.
 */
function useLabels(): Placed[] {
  const stations = useMeshStore((s) => s.stations);
  const detour = useMeshStore((s) => s.detour);
  const mode = useMeshStore((s) => s.mode);
  const askStations = useMeshStore((s) => s.askState.result?.highlight?.stations);
  const replay = useMeshStore((s) => s.replay.result);
  const byCode = useMemo(() => new Map(stations.map((s) => [s.code, s])), [stations]);
  return useMemo(() => {
    const wanted = new Map<string, Tone>();
    if (mode === "ask") for (const code of (askStations ?? []).slice(0, 10)) wanted.set(code, "amber");
    if (mode === "scan" && replay) {
      // A replayed event: the headline route ends in amber, stranded stations in red.
      for (const r of replay.routes.slice(0, 1)) for (const code of [r.from, r.to]) wanted.set(code, "amber");
      for (const st of replay.stranded) wanted.set(st.code, "fault");
    } else if (mode === "scan") return [];
    if (!(mode === "scan" && replay))
      for (const st of stations) if (st.kind === "DC_GATEWAY" && !wanted.has(st.code)) wanted.set(st.code, "silica");
    for (const hop of mode === "incident" ? (detour?.hops ?? []) : []) {
      if (hop.medium !== "SUBSEA") continue;
      if (!wanted.has(hop.from)) wanted.set(hop.from, "amber");
      if (!wanted.has(hop.to)) wanted.set(hop.to, "amber");
    }
    const placed: Placed[] = [];
    for (const [code, tone] of wanted) {
      const station = byCode.get(code);
      if (!station) continue;
      const taken = new Set(
        placed
          .filter((p) => haversineKm([p.station.lon, p.station.lat], [station.lon, station.lat]) < COLLISION_KM)
          .map((p) => p.placement),
      );
      const placement = PLACEMENTS.findIndex((_, i) => !taken.has(i));
      if (placement >= 0) placed.push({ station, tone, placement });
    }
    return placed;
  }, [stations, detour, byCode, mode, askStations, replay]);
}

export default function LandingPins() {
  const stations = useMeshStore((s) => s.stations);

  const geometry = useMemo(() => {
    const pos: number[] = [];
    const kind: number[] = [];
    const v = new THREE.Vector3();
    for (const st of stations) {
      lonLatToVec3(st.lon, st.lat, GLOBE_RADIUS + PIN_ALTITUDE, v);
      pos.push(v.x, v.y, v.z);
      kind.push(st.kind === "DC_GATEWAY" ? 1 : 0);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
    g.setAttribute("aKind", new THREE.Float32BufferAttribute(kind, 1));
    return g;
  }, [stations]);

  const material = useMemo(
    () => new THREE.ShaderMaterial({ vertexShader, fragmentShader, transparent: true, depthWrite: false }),
    [],
  );

  const labels = useLabels();

  if (!stations.length) return null;
  return (
    <group>
      <points geometry={geometry} material={material} renderOrder={4} />
      <LabelProjector labels={labels} />
    </group>
  );
}
