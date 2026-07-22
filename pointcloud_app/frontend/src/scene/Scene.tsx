import { useLayoutEffect, useMemo, useRef } from "react";
import { Canvas } from "@react-three/fiber";
import { OrbitControls } from "@react-three/drei";
import * as THREE from "three";
import type { AnchorDTO, CandidateDTO, CoveragePoint, ScanSummary } from "@/lib/api";

interface Props {
  points: Float32Array | null;
  summary: ScanSummary;
  anchors: AnchorDTO[];
  candidates: CandidateDTO[];
  coverage: CoveragePoint[];
  showCloud: boolean;
  dotSize: number;
  showCandidates: boolean;
  showCoverage: boolean;
  showRoof: boolean;
}

const GOLD = new THREE.Color("#fdaf07");
const SKY = new THREE.Color("#5a96f0");
const PASS = new THREE.Color("#3cc882");
const FAIL = new THREE.Color("#f05a54");
const LOW = new THREE.Color("#218c9e"); // floor height — deep saturated teal
const HIGH = new THREE.Color("#facc66"); // ceiling height — warm amber

/** Point cloud, vertex-coloured by height (floor → ceiling). */
function PointCloud({ points, floor, ceiling, dotSize }: { points: Float32Array; floor: number; ceiling: number; dotSize: number }) {
  const geom = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(points, 3));
    const n = points.length / 3;
    const colors = new Float32Array(points.length);
    const span = Math.max(0.1, ceiling - floor);
    const c = new THREE.Color();
    for (let i = 0; i < n; i++) {
      const t = Math.min(1, Math.max(0, (points[i * 3 + 2] - floor) / span));
      c.copy(LOW).lerp(HIGH, t);
      colors[i * 3] = c.r;
      colors[i * 3 + 1] = c.g;
      colors[i * 3 + 2] = c.b;
    }
    g.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    return g;
  }, [points, floor, ceiling]);

  return (
    <points geometry={geom}>
      <pointsMaterial size={dotSize} sizeAttenuation vertexColors />
    </points>
  );
}

/** Anchors as emissive spheres — gold = ceiling mount, sky = wall mount. */
function Anchors({ anchors }: { anchors: AnchorDTO[] }) {
  return (
    <group>
      {anchors.map((a) => (
        <mesh key={a.id} position={[a.x, a.y, a.z]}>
          <sphereGeometry args={[0.32, 16, 16]} />
          <meshStandardMaterial
            color={a.mount_type === "ceiling" ? GOLD : SKY}
            emissive={a.mount_type === "ceiling" ? GOLD : SKY}
            emissiveIntensity={0.6}
          />
        </mesh>
      ))}
    </group>
  );
}

/** Faint markers for unselected mount candidates. */
function Candidates({ candidates }: { candidates: CandidateDTO[] }) {
  const geom = useMemo(() => {
    const arr = new Float32Array(candidates.length * 3);
    candidates.forEach((c, i) => {
      arr[i * 3] = c.x;
      arr[i * 3 + 1] = c.y;
      arr[i * 3 + 2] = c.z;
    });
    const g = new THREE.BufferGeometry();
    g.setAttribute("position", new THREE.BufferAttribute(arr, 3));
    return g;
  }, [candidates]);
  return (
    <points geometry={geom}>
      <pointsMaterial size={0.16} sizeAttenuation color="#6b6b72" transparent opacity={0.55} />
    </points>
  );
}

/** Coverage volume — instanced spheres, green where the point passes, red where it fails. */
function Coverage({ coverage }: { coverage: CoveragePoint[] }) {
  const ref = useRef<THREE.InstancedMesh>(null);
  useLayoutEffect(() => {
    const mesh = ref.current;
    if (!mesh) return;
    const m = new THREE.Matrix4();
    const c = new THREE.Color();
    coverage.forEach((p, i) => {
      m.setPosition(p.x, p.y, p.z);
      mesh.setMatrixAt(i, m);
      mesh.setColorAt(i, c.copy(p.pass ? PASS : FAIL));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  }, [coverage]);

  return (
    <instancedMesh ref={ref} args={[undefined, undefined, Math.max(1, coverage.length)]}>
      <sphereGeometry args={[0.13, 8, 8]} />
      <meshBasicMaterial toneMapped={false} transparent opacity={0.85} />
    </instancedMesh>
  );
}

/** Floor and the synthesized roof, drawn as thin translucent slabs. */
function Shell({ summary, showRoof }: { summary: ScanSummary; showRoof: boolean }) {
  const [minx, miny] = summary.bounds.min;
  const [maxx, maxy] = summary.bounds.max;
  const w = maxx - minx;
  const d = maxy - miny;
  const cx = (minx + maxx) / 2;
  const cy = (miny + maxy) / 2;
  return (
    <group>
      <mesh position={[cx, cy, summary.floor_z - 0.01]}>
        <boxGeometry args={[w, d, 0.02]} />
        <meshStandardMaterial color="#1a1a1d" transparent opacity={0.65} />
      </mesh>
      {showRoof && (
        <mesh position={[cx, cy, summary.ceiling_z]}>
          <boxGeometry args={[w, d, 0.04]} />
          <meshStandardMaterial color="#3a3320" transparent opacity={0.28} side={THREE.DoubleSide} />
        </mesh>
      )}
    </group>
  );
}

export function Scene(props: Props) {
  const { summary } = props;
  const [minx, miny, minz] = summary.bounds.min;
  const [maxx, maxy, maxz] = summary.bounds.max;
  const cx = (minx + maxx) / 2;
  const cy = (miny + maxy) / 2;
  const cz = (minz + maxz) / 2;
  const dim = Math.max(maxx - minx, maxy - miny, 4);

  return (
    <Canvas
      dpr={[1, 2]}
      camera={{ position: [dim * 0.75, dim * 0.95, dim * 0.85], fov: 48, near: 0.1, far: dim * 12 }}
      gl={{ antialias: true }}
    >
      <color attach="background" args={["#0b0b0c"]} />
      <ambientLight intensity={0.65} />
      <directionalLight position={[dim, dim * 1.5, dim]} intensity={0.7} />
      <directionalLight position={[-dim, dim, -dim]} intensity={0.25} />

      {/* Data is z-up & in metres. Rotate so z maps to world-up, and centre the
          building at the origin so OrbitControls orbits its middle. */}
      <group rotation={[-Math.PI / 2, 0, 0]}>
        <group position={[-cx, -cy, -cz]}>
          <Shell summary={summary} showRoof={props.showRoof} />
          {props.showCloud && props.points && (
            <PointCloud points={props.points} floor={summary.floor_z} ceiling={summary.ceiling_z} dotSize={props.dotSize} />
          )}
          {props.showCandidates && props.anchors.length === 0 && (
            <Candidates candidates={props.candidates} />
          )}
          {props.showCoverage && props.coverage.length > 0 && <Coverage coverage={props.coverage} />}
          <Anchors anchors={props.anchors} />
        </group>
      </group>

      <OrbitControls makeDefault enableDamping dampingFactor={0.1} target={[0, 0, 0]} />
    </Canvas>
  );
}
