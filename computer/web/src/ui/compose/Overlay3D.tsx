// What the workspace adds to the 3D view (user doc, 三维视图): the planned route of the camera
// optical centre coloured by speed, the nodes, the target points, where the problems are, and a
// see-through ghost arm at the timeline playhead or at a clicked key pose. Preview only: the
// real arm never moves because of any of this.

import { Line } from "@react-three/drei";
import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo, useState } from "react";
import * as THREE from "three";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import { trajectoryAt, useCompose, validPlan } from "../../logic/compose";
import { useChat } from "../../logic/chat";
import { loadArmConfig } from "../../logic/local";
import { useStore } from "../../logic/store";
import { proposalGhostQ } from "../../logic/proposals";

const PREVIEW_STEP = 0.05; // s between preview points (shared/planner)
const SLOW = new THREE.Color("#3f7f8f");
const FAST = new THREE.Color("#e8b65a");

function Ghost() {
  const [robot, setRobot] = useState<URDFRobot | null>(null);
  const arm = useStore((s) => s.arm);
  const dualSim = useStore((s) => s.dualSim);
  const editArm = useCompose((s) => s.editArm);
  const playing = useCompose((s) => s.playing !== 0);
  const hasTrackPreview = useCompose((s) => s.playhead !== null && !!validPlan(s));
  const proposal = useChat(() => proposalGhostQ());
  const showTrack = hasTrackPreview && (playing || !proposal);
  const modelArm = dualSim && showTrack ? editArm : arm;
  const config = useStore((s) => s.armConfigs[modelArm] ?? (modelArm === s.arm ? s.robotConfig : null));
  const url = config ? "/static/robot/" + config.urdf : null;
  useEffect(() => {
    if (!config && showTrack) {
      void loadArmConfig(modelArm).catch(() => useStore.getState().showToast("暂时读不到预览机械臂的模型"));
    }
  }, [config, modelArm, showTrack]);
  useEffect(() => {
    setRobot(null); // another model: drop the old one at once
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
    const { project, ghostQ, playhead } = useCompose.getState();
    const t = (playhead ?? 0) - (dualSim ? project?.start_offset ?? 0 : 0);
    const q = showTrack ? trajectoryAt(t) : proposal ?? (!dualSim || arm === editArm ? ghostQ : null);
    robot.visible = !!q && q.length === config?.joint_names.length;
    if (robot.visible && q && config) {
      config.joint_names.forEach((name, i) => robot.setJointValue(name, q[i]));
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

// Keep labels in the WebGL scene. A separate DOM root per label can collide with
// the React unmount when switching projects or hiding the other arm's markers.
function MarkerLabel({ name, color }: { name: string; color: string }) {
  const { texture, width } = useMemo(() => {
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d")!;
    const font = '24px "Microsoft YaHei", system-ui, sans-serif';
    ctx.font = font;
    canvas.width = Math.ceil(Math.min(ctx.measureText(name).width, 360)) + 4;
    canvas.height = 32;
    ctx.font = font;
    ctx.fillStyle = "#fff";
    ctx.textBaseline = "middle";
    ctx.fillText(name, 2, 16, canvas.width - 4);
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    return { texture, width: canvas.width };
  }, [name]);
  useEffect(() => () => texture.dispose(), [texture]);
  return (
    <sprite center={[0, 0.2]} scale={[width * 0.0007, 0.0224, 1]} renderOrder={10}>
      <spriteMaterial map={texture} color={color} transparent depthTest={false} depthWrite={false} />
    </sprite>
  );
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
            <MarkerLabel name={n.name} color={sel ? "#62c6dd" : "#c3c8cd"} />
          </group>
        );
      })}
      {(project.targets ?? []).map((t) => (
        <group key={t.id} position={t.pos}>
          <mesh>
            <octahedronGeometry args={[0.014]} />
            <meshBasicMaterial color="#e8b65a" />
          </mesh>
          <MarkerLabel name={t.name} color="#e8b65a" />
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
  const editArm = useCompose((s) => s.editArm);
  const trackPreview = useCompose((s) => s.playhead !== null && !!validPlan(s));
  const matchingArm = useStore((s) => !s.dualSim || s.arm === editArm);
  return (
    <>
      <Ghost />
      {(matchingArm || trackPreview) && <><Route /><Markers /></>}
    </>
  );
}
