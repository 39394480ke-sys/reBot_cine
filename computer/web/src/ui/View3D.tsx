// 3D view (the 编排 tab adds route, nodes, targets, problems and a ghost arm: compose/Overlay3D.tsx): the arm from the URDF, following the measured joints (smoothed per frame, logic/smooth.ts), plus the camera
// frustum (from RobotStatus.camera_pose) and the target-lock point. The robot works in Z-up
// metres; the scene camera uses Z as up too, so no conversion is needed.
// With a table layout (data/computer/scene.json, ui/Scene3D.tsx) everything is drawn in its world
// frame: the shown arm and all its base-frame overlays sit at that arm's placement, the presets look
// from behind the camera arm towards the turntable, and switching arms does not turn the view.
// Without one (or for an arm not in it) the shown arm's base frame is the view's frame, as before.

import { Grid, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import { shownNow } from "../logic/smooth";
import { pointAhead } from "../logic/teleop";
import { type ViewPreset, useStore, useUrdfUrl } from "../logic/store";
import { ComposeOverlay } from "./compose/Overlay3D";
import { Gripper3D } from "./Gripper3D";
import { placementOf, quatToWorld, SceneLayout, toWorld, useScene } from "./Scene3D";
import type { ArmPlacement } from "../contracts";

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
  return robot ? <><primitive object={robot} /><Gripper3D robot={robot} status={() => useStore.getState().status} /></> : null;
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

type Presets = Record<Exclude<ViewPreset, "follow">, { pos: [number, number, number]; at: [number, number, number] }>;
const PRESETS: Presets = {
  reset: { pos: [0.95, -0.85, 0.6], at: [0.2, 0, 0.2] },
  front: { pos: [1.4, 0, 0.32], at: [0.2, 0, 0.25] },
  top: { pos: [0.25, -0.001, 1.6], at: [0.25, 0, 0] },
};
// World frame (turntable at the origin, camera arm on −Y facing +Y, prop arm on +X): sitting at the
// camera arm, the turntable ahead and the prop arm ahead on the right.
const SCENE_PRESETS: Presets = {
  reset: { pos: [0.05, -1.3, 0.75], at: [0.12, -0.12, 0.1] },
  front: { pos: [0.1, -1.55, 0.3], at: [0.1, 0, 0.15] },
  top: { pos: [0.15, -0.201, 1.7], at: [0.15, -0.2, 0] },
};

function ViewControl({ place }: { place: ArmPlacement | null }) {
  const presets = place ? SCENE_PRESETS : PRESETS;
  const placeRef = useRef(place);
  placeRef.current = place;
  const view = useStore((s) => s.view);
  const camera = useThree((s) => s.camera);
  const controls = useThree((s) => s.controls) as unknown as { target: THREE.Vector3; update: () => void; addEventListener: (e: string, f: () => void) => void; removeEventListener: (e: string, f: () => void) => void } | null;
  const follow = useRef(false);

  useEffect(() => {
    follow.current = view.preset === "follow";
    if (view.preset === "follow" || !controls) return;
    const p = presets[view.preset];
    camera.position.set(...p.pos);
    controls.target.set(...p.at);
    controls.update();
  }, [view, camera, controls, presets]);

  useEffect(() => {
    if (!controls) return;
    const stop = () => { follow.current = false; };
    controls.addEventListener("start", stop);
    return () => controls.removeEventListener("start", stop);
  }, [controls]);

  useFrame(() => {
    const s = shownNow();
    if (!follow.current || !s || !controls) return;
    const pl = placeRef.current;
    const p = pl ? { pos: toWorld(pl, s.pos), quat: quatToWorld(pl, s.quat) } : s;
    const behind = pointAhead(p.pos, p.quat, -0.45);
    camera.position.set(behind[0], behind[1], behind[2] + 0.12);
    controls.target.set(...pointAhead(p.pos, p.quat, 0.5));
    controls.update();
  });
  return null;
}

export function View3D() {
  const frustum = useStore((s) => s.frustum);
  const mode = useStore((s) => s.mode);
  const target = useStore((s) => s.target);
  const tab = useStore((s) => s.tab);
  const set = useStore((s) => s.set);
  const showTarget = mode === "target" && target !== null;
  const scene = useScene();
  const arm = useStore((s) => s.arm);
  const place = placementOf(scene, arm);
  const placed = place !== null;
  const start = placed ? SCENE_PRESETS.reset : PRESETS.reset;
  const preset = (p: ViewPreset) => set({ view: { preset: p, n: useStore.getState().view.n + 1 } });
  return (
    <section className="card" style={{ flex: "1 1 420px", minWidth: 0, height: "100%", display: "flex", flexDirection: "column", overflow: "hidden" }}>
      <div className="cardh">
        <h3>三维视图</h3>
        <button className="btn sm" type="button" onClick={() => preset("reset")}>重置</button>
        <button className="btn sm" type="button" onClick={() => preset("front")}>正视</button>
        <button className="btn sm" type="button" onClick={() => preset("top")}>俯视</button>
        <button className="btn sm" type="button" onClick={() => preset("follow")}>跟随相机</button>
      </div>
      <div style={{ flex: 1, minHeight: 0, position: "relative", background: "radial-gradient(ellipse at 50% 40%, #1a1e22, #131619 75%)" }}>
        <Canvas camera={{ position: PRESETS.reset.pos, up: [0, 0, 1], fov: 40, near: 0.01, far: 50 }} dpr={[1, 2]}>
          <ambientLight intensity={1.2} />
          <directionalLight position={[1, -1, 2]} intensity={1.6} />
          <directionalLight position={[-1, 1, 1]} intensity={0.5} />
          <group rotation={[Math.PI / 2, 0, 0]}>
            <Grid args={[4, 4]} cellSize={0.05} sectionSize={0.25} cellColor="#2c3238" sectionColor="#414952" fadeDistance={4} infiniteGrid />
          </group>
          <group position={place ? (place.pos as [number, number, number]) : [0, 0, 0]} rotation={[0, 0, place?.yaw ?? 0]}>
            <axesHelper args={[0.15]} />
            <Robot />
            <ComposeOverlay />
            {frustum && <Frustum />}
            {showTarget && <TargetPoint at={target!} />}
          </group>
          {placed && <SceneLayout scene={scene!} />}
          <OrbitControls makeDefault target={start.at} />
          <ViewControl place={place} />
        </Canvas>
        <div className="mono" style={{ position: "absolute", left: 12, bottom: 10, display: "flex", gap: 14, fontSize: "var(--fs-xs)", color: "var(--text-dim)", pointerEvents: "none" }}>
          {frustum && <span className="row" style={{ gap: 6 }}><i style={{ width: 12, height: 2, background: "var(--accent)", display: "block" }} />相机视锥</span>}
          {showTarget && <span className="row" style={{ gap: 6 }}><i style={{ width: 8, height: 8, borderRadius: 4, background: "var(--warn)", display: "block" }} />目标点</span>}
          {placed && <span className="row" style={{ gap: 6 }}><i style={{ width: 8, height: 8, borderRadius: 4, background: "var(--ok)", display: "block" }} />拍摄对象（转盘上方）</span>}
          {tab === "compose" && <span className="row" style={{ gap: 6 }}><i style={{ width: 14, height: 3, background: "linear-gradient(90deg,#3f7f8f,#e8b65a)", display: "block" }} />规划路线（慢 → 快）</span>}
        </div>
      </div>
    </section>
  );
}
