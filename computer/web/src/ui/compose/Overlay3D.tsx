// What the "编排" tab adds to the 3D view (user doc, 三维视图): the planned route of the camera
// optical centre coloured by speed, the nodes, the target points, where the problems are, and a
// see-through ghost arm at the timeline playhead or at a clicked key pose. Preview only: the
// real arm never moves because of any of this.

import { Html, Line } from "@react-three/drei";
import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo, useState } from "react";
import * as THREE from "three";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import { trajectoryAt, useCompose } from "../../logic/compose";
import { proposalGhostQ } from "../../logic/proposals";
import { useStore, useUrdfUrl } from "../../logic/store";

const PREVIEW_STEP = 0.05; // s between preview points (shared/planner)
const SLOW = new THREE.Color("#3f7f8f");
const FAST = new THREE.Color("#e8b65a");

function Ghost() {
  const [robot, setRobot] = useState<URDFRobot | null>(null);
  const url = useUrdfUrl();
  useEffect(() => {
    setRobot(null); // another arm: drop the old model at once
    if (!url) return;
    let alive = true;
    // The meshes arrive one by one after load() calls back (and the main arm loads the same files
    // at the same time), so each mesh is made see-through in the mesh callback as it comes in.
    const glass = new THREE.MeshLambertMaterial({ color: "#7fd3e6", emissive: "#1d4f5a", transparent: true, opacity: 0.4, depthWrite: false });
    const loader = new URDFLoader();
    loader.loadMeshCb = (path, manager, material, done) =>
      loader.defaultMeshLoader(path, manager, material, (obj, err) => {
        obj?.traverse((o) => {
          const m = o as THREE.Mesh;
          if (m.isMesh) m.material = glass;
        });
        done(obj, err);
      });
    loader.load(url, (r) => { if (alive) setRobot(r); });
    return () => { alive = false; };
  }, [url]);
  useFrame(() => {
    if (!robot) return;
    const { ghostQ, playhead } = useCompose.getState();
    const q = proposalGhostQ() ?? ghostQ ?? (playhead !== null && useStore.getState().tab === "compose" ? trajectoryAt(playhead) : null);
    robot.visible = !!q;
    if (q) for (let i = 0; i < q.length; i++) {
      const name = useStore.getState().robotConfig?.joint_names[i];
      if (name) robot.setJointValue(name, q[i]);
    }
  });
  return robot ? <primitive object={robot} /> : null;
}

function Route() {
  const plan = useCompose((s) => s.plan);
  const line = useMemo(() => {
    const pts = plan?.preview?.points ?? [];
    const sp = plan?.preview?.speeds ?? [];
    if (pts.length < 2) return null;
    const vmax = Math.max(1e-6, ...sp);
    const colors = sp.map((v) => SLOW.clone().lerp(FAST, Math.min(1, v / vmax)).toArray() as [number, number, number]);
    return { pts, colors };
  }, [plan]);
  if (!line) return null;
  return <Line points={line.pts} vertexColors={line.colors} lineWidth={2.5} />;
}

function Markers() {
  const project = useCompose((s) => s.project);
  const plan = useCompose((s) => s.plan);
  const selection = useCompose((s) => s.selection);
  if (!project) return null;
  const pts = plan?.preview?.points ?? [];
  const nodePos = new Map((project.nodes ?? []).map((n) => [n.id, n.pose.pos as [number, number, number]]));
  const problems: [number, number, number][] = [];
  for (const i of plan?.issues ?? []) {
    if (i.time != null && pts.length) problems.push(pts[Math.min(pts.length - 1, Math.round(i.time / PREVIEW_STEP))]);
    else if (i.node_id && nodePos.has(i.node_id)) problems.push(nodePos.get(i.node_id)!);
    else if (i.edge_id) {
      const e = project.edges?.find((x) => x.id === i.edge_id);
      if (e && nodePos.has(e.from)) problems.push(nodePos.get(e.from)!);
    }
  }
  return (
    <>
      {(project.nodes ?? []).map((n) => {
        const sel = selection?.kind === "node" && selection.id === n.id;
        return (
          <group key={n.id} position={n.pose.pos as [number, number, number]}>
            <mesh>
              <sphereGeometry args={[sel ? 0.012 : 0.008, 16, 10]} />
              <meshBasicMaterial color={sel ? "#62c6dd" : "#e4e6e8"} />
            </mesh>
            <Html distanceFactor={1.2} style={{ pointerEvents: "none" }}>
              <span style={{ fontSize: 11, color: sel ? "#62c6dd" : "#c3c8cd", whiteSpace: "nowrap", marginLeft: 8 }}>{n.name}</span>
            </Html>
          </group>
        );
      })}
      {(project.targets ?? []).map((t) => (
        <group key={t.id} position={t.pos}>
          <mesh>
            <octahedronGeometry args={[0.014]} />
            <meshBasicMaterial color="#e8b65a" />
          </mesh>
          <Html distanceFactor={1.2} style={{ pointerEvents: "none" }}>
            <span style={{ fontSize: 11, color: "#e8b65a", whiteSpace: "nowrap", marginLeft: 8 }}>{t.name}</span>
          </Html>
        </group>
      ))}
      {problems.map((p, i) => (
        <mesh key={i} position={p}>
          <sphereGeometry args={[0.016, 16, 10]} />
          <meshBasicMaterial color="#e0624f" transparent opacity={0.8} />
        </mesh>
      ))}
    </>
  );
}

export function ComposeOverlay() {
  const tab = useStore((s) => s.tab);
  return (
    <>
      <Ghost />
      {tab === "compose" && <Route />}
      {tab === "compose" && <Markers />}
    </>
  );
}
