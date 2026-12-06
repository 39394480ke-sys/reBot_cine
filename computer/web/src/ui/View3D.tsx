// 3D view: the arm from the URDF, following the measured joints (smoothed per frame, logic/smooth.ts), plus the camera
// frustum (from RobotStatus.camera_pose) and the target-lock point. The robot works in Z-up
// metres; the scene camera uses Z as up too, so no conversion is needed.

import { Grid, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import { drawingIsMoving, shownNow } from "../logic/smooth";
import { useChat } from "../logic/chat";
import { useCompose, validPlan } from "../logic/compose";
import { pickArm, pointAhead } from "../logic/teleop";
import { type ViewPreset, useStore, useUrdfUrl } from "../logic/store";
import { ComposeOverlay } from "./compose/Overlay3D";

const FRUSTUM_LEN = 0.22; // m
const FRUSTUM_HFOV = 1.2; // rad, just for the picture
const FRUSTUM_ASPECT = 16 / 9;

const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function Robot() {
  const [robot, setRobot] = useState<URDFRobot | null>(null);
  const url = useUrdfUrl();
  useEffect(() => {
    setRobot(null); // another arm: drop the old model at once
    if (!url) return;
    let alive = true;
    new URDFLoader().load(url, (r) => {
      r.traverse((o) => {
        const m = o as THREE.Mesh;
        if (m.isMesh) {
          m.castShadow = false;
          const mat = m.material as THREE.MeshPhongMaterial;
          if (mat && "shininess" in mat) mat.shininess = 20;
        }
      });
      if (alive) setRobot(r);
    });
    return () => { alive = false; };
  }, [url]);
  useFrame(() => {
    const q = shownNow()?.q;
    if (!robot || !q) return;
    for (let i = 0; i < q.length; i++) {
      const name = useStore.getState().robotConfig?.joint_names[i];
      if (name) robot.setJointValue(name, q[i]);
    }
  });
  return robot ? <primitive object={robot} /> : null;
}

function Frustum() {
  const group = useRef<THREE.Group>(null);
  const geometry = useMemo(() => {
    const hw = Math.tan(FRUSTUM_HFOV / 2) * FRUSTUM_LEN;
    const hh = hw / FRUSTUM_ASPECT;
    // camera frame: +Z forward, +X right, +Y down
    const c = [[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]].map(([x, y]) => new THREE.Vector3(x, y, FRUSTUM_LEN));
    const o = new THREE.Vector3();
    const pts = [o, c[0], o, c[1], o, c[2], o, c[3], c[0], c[1], c[1], c[2], c[2], c[3], c[3], c[0],
      // a small triangle on the top edge marks "up" in the picture
      new THREE.Vector3(-0.02, -hh, FRUSTUM_LEN), new THREE.Vector3(0, -hh - 0.025, FRUSTUM_LEN),
      new THREE.Vector3(0, -hh - 0.025, FRUSTUM_LEN), new THREE.Vector3(0.02, -hh, FRUSTUM_LEN)];
    return new THREE.BufferGeometry().setFromPoints(pts);
  }, []);
  const color = useMemo(() => css("--accent"), []);
  useFrame(() => {
    const p = shownNow();
    const g = group.current;
    if (!p || !g) return;
    g.position.set(p.pos[0], p.pos[1], p.pos[2]);
    g.quaternion.set(p.quat.x, p.quat.y, p.quat.z, p.quat.w);
  });
  return (
    <group ref={group}>
      <lineSegments geometry={geometry}>
        <lineBasicMaterial color={color} />
      </lineSegments>
    </group>
  );
}

function TargetPoint({ at }: { at: [number, number, number] }) {
  const color = useMemo(() => css("--warn"), []);
  const drop = useMemo(
    () => new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(...at), new THREE.Vector3(at[0], at[1], 0)]),
    [at],
  );
  return (
    <>
      <mesh position={at}>
        <sphereGeometry args={[0.012, 20, 12]} />
        <meshBasicMaterial color={color} />
      </mesh>
      <lineSegments geometry={drop}>
        <lineBasicMaterial color={color} transparent opacity={0.45} />
      </lineSegments>
    </>
  );
}

const PRESETS: Record<Exclude<ViewPreset, "follow">, { pos: [number, number, number]; at: [number, number, number] }> = {
  reset: { pos: [0.95, -0.85, 0.6], at: [0.2, 0, 0.2] },
  front: { pos: [1.4, 0, 0.32], at: [0.2, 0, 0.25] },
  top: { pos: [0.25, -0.001, 1.6], at: [0.25, 0, 0] },
};

function ViewRefresh() {
  const invalidate = useThree((s) => s.invalidate);
  useEffect(() => {
    const offStatus = useStore.subscribe((s, prev) => {
      const now = s.status, before = prev.status;
      if (s.arm !== prev.arm || s.view !== prev.view || s.target !== prev.target ||
          (now && (!before || (now !== before && drawingIsMoving())))) invalidate();
    });
    const offCompose = useCompose.subscribe((s, prev) => {
      if (s.project !== prev.project || s.plan !== prev.plan || s.selection !== prev.selection ||
          s.playhead !== prev.playhead || s.ghostQ !== prev.ghostQ ||
          s.editArm !== prev.editArm || s.playing !== prev.playing || s.planning !== prev.planning) invalidate();
    });
    const offChat = useChat.subscribe((s, prev) => {
      if (s.history.proposals !== prev.history.proposals) invalidate();
    });
    return () => { offStatus(); offCompose(); offChat(); };
  }, [invalidate]);
  useFrame(() => { if (drawingIsMoving()) invalidate(); });
  return null;
}

function ViewControl() {
  const view = useStore((s) => s.view);
  const camera = useThree((s) => s.camera);
  const controls = useThree((s) => s.controls) as unknown as { target: THREE.Vector3; update: () => void; addEventListener: (e: string, f: () => void) => void; removeEventListener: (e: string, f: () => void) => void } | null;
  const follow = useRef(false);

  useEffect(() => {
    follow.current = view.preset === "follow";
    if (view.preset === "follow" || !controls) return;
    const p = PRESETS[view.preset];
    camera.position.set(...p.pos);
    controls.target.set(...p.at);
    controls.update();
  }, [view, camera, controls]);

  useEffect(() => {
    if (!controls) return;
    const stop = () => { follow.current = false; };
    controls.addEventListener("start", stop);
    return () => controls.removeEventListener("start", stop);
  }, [controls]);

  useFrame(() => {
    const p = shownNow();
    if (!follow.current || !p || !controls) return;
    const behind = pointAhead(p.pos, p.quat, -0.45);
    camera.position.set(behind[0], behind[1], behind[2] + 0.12);
    controls.target.set(...pointAhead(p.pos, p.quat, 0.5));
    controls.update();
  });
  return null;
}

export function View3D() {
  const arm = useStore((s) => s.arm);
  const dualSim = useStore((s) => s.dualSim);
  const arm1Ready = useStore((s) => s.armStatuses[1]?.is_sim === true);
  const arm2Ready = useStore((s) => s.armStatuses[2]?.is_sim === true);
  const frustum = useStore((s) => s.frustum);
  const mode = useStore((s) => s.mode);
  const target = useStore((s) => s.target);
  const previewArm = useCompose((s) => s.playhead !== null && validPlan(s) ? s.editArm : null);
  const showRoute = useCompose((s) => (!dualSim || s.editArm === arm || previewArm !== null) && (s.plan?.preview?.points?.length ?? 0) >= 2);
  const set = useStore((s) => s.set);
  const showTarget = mode === "target" && target !== null;
  const preset = (p: ViewPreset) => set({ view: { preset: p, n: useStore.getState().view.n + 1 } });
  return (
    <section className="card" style={{ flex: "1 1 420px", minWidth: 0, height: "100%", display: "flex", flexDirection: "column", overflow: "hidden" }}>
      <div className="cardh">
        <h3>三维视图预览</h3>
        {dualSim && (
          <select aria-label="控制机械臂" title="控制机械臂" value={arm}
            onChange={(e) => pickArm(e.target.value === "2" ? 2 : 1)}>
            <option value={1} disabled={arm !== 1 && !arm1Ready}>机械臂 1</option>
            <option value={2} disabled={arm !== 2 && !arm2Ready}>机械臂 2</option>
          </select>
        )}
        <button className="btn sm" type="button" onClick={() => preset("reset")}>重置</button>
        <button className="btn sm" type="button" onClick={() => preset("front")}>正视</button>
        <button className="btn sm" type="button" onClick={() => preset("top")}>俯视</button>
        <button className="btn sm" type="button" onClick={() => preset("follow")}>跟随相机</button>
      </div>
      <div style={{ flex: 1, minHeight: 0, position: "relative", background: "radial-gradient(ellipse at 50% 40%, #1a1e22, #131619 75%)" }}>
        <Canvas frameloop="demand" camera={{ position: PRESETS.reset.pos, up: [0, 0, 1], fov: 40, near: 0.01, far: 50 }} dpr={[1, 2]}>
          <ambientLight intensity={1.2} />
          <directionalLight position={[1, -1, 2]} intensity={1.6} />
          <directionalLight position={[-1, 1, 1]} intensity={0.5} />
          <group rotation={[Math.PI / 2, 0, 0]}>
            <Grid args={[4, 4]} cellSize={0.05} sectionSize={0.25} cellColor="#2c3238" sectionColor="#414952" fadeDistance={4} infiniteGrid />
          </group>
          <axesHelper args={[0.15]} />
          <Robot />
          <ComposeOverlay />
          {frustum && <Frustum />}
          {showTarget && <TargetPoint at={target!} />}
          <OrbitControls makeDefault target={PRESETS.reset.at} />
          <ViewControl />
          <ViewRefresh />
        </Canvas>
        <div className="mono" style={{ position: "absolute", left: 12, bottom: 10, display: "flex", gap: 14, fontSize: "var(--fs-xs)", color: "var(--text-dim)", pointerEvents: "none" }}>
          {frustum && <span className="row" style={{ gap: 6 }}><i style={{ width: 12, height: 2, background: "var(--accent)", display: "block" }} />相机视锥</span>}
          {showTarget && <span className="row" style={{ gap: 6 }}><i style={{ width: 8, height: 8, borderRadius: 4, background: "var(--warn)", display: "block" }} />目标点</span>}
          {dualSim && previewArm !== null && <span>轨迹预览 · 机械臂 {previewArm}</span>}
          {showRoute && <span className="row" style={{ gap: 6 }}><i style={{ width: 14, height: 3, background: "linear-gradient(90deg,#3f7f8f,#e8b65a)", display: "block" }} />规划路线（慢 → 快）</span>}
        </div>
      </div>
    </section>
  );
}
