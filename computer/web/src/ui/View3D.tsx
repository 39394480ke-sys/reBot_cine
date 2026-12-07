// 3D view: the arm from the URDF, following the measured joints (smoothed per frame, logic/smooth.ts), plus the camera
// frustum (from RobotStatus.camera_pose) and the target-lock point. The robot works in Z-up
// metres; the scene camera uses Z as up too, so no conversion is needed.

import { Grid, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import type { ArmPlacement } from "../contracts";
import type { DeviceStatus } from "../logic/deviceProtocol";
import { drawingIsMoving, numbersChanged, shownNow } from "../logic/smooth";
import { useChat } from "../logic/chat";
import { useCompose, validPlan } from "../logic/compose";
import { pickArm, pointAhead } from "../logic/teleop";
import { type Arm, type ViewPreset, useStore } from "../logic/store";
import { ComposeOverlay } from "./compose/Overlay3D";
import { armHasCamera, quatToWorld, sceneArm, scenePlacement, toWorld } from "../logic/tableScene";
import { addP7Gripper } from "./P7Gripper";
import { SceneLayout } from "./Scene3D";
import { visualOpening } from "../logic/gripper";
import { useGrippers } from "../logic/gripperData";
import { useSimTurntable } from "../logic/turntable";

const FRUSTUM_LEN = 0.22; // m
const FRUSTUM_HFOV = 1.2; // rad, just for the picture
const FRUSTUM_ASPECT = 16 / 9;

const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

function styleRobotMeshes(object: THREE.Object3D, active: boolean) {
  object.traverse((part) => {
    const mesh = part as THREE.Mesh;
    if (!mesh.isMesh) return;
    mesh.castShadow = false;
    const materials = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
    for (const material of materials) {
      if ("shininess" in material) material.shininess = 20;
      material.opacity = active ? 1 : 0.55;
      material.transparent = !active;
      material.depthWrite = active;
      material.needsUpdate = true;
    }
  });
}

function Robot({ arm, active, gripper = false }: { arm: Arm; active: boolean; gripper?: boolean }) {
  const [robot, setRobot] = useState<URDFRobot | null>(null);
  const config = useStore((s) => s.armConfigs[arm] ?? (s.arm === arm ? s.robotConfig : null));
  const url = config?.urdf ? "/static/robot/" + config.urdf : null;
  const invalidate = useThree((s) => s.invalidate);
  const activeRef = useRef(active);
  const grip = useRef<((opening: number) => void) | undefined>(undefined);
  activeRef.current = active;
  useEffect(() => {
    setRobot(null);
    grip.current = undefined;
    if (!url) return;
    let alive = true;
    const loader = new URDFLoader();
    // Two arms can load the same STL at once. Style each mesh when its async load completes.
    loader.loadMeshCb = (path, manager, material, complete) => {
      loader.defaultMeshLoader(path, manager, material, (object, error) => {
        if (!alive) return;
        if (object) styleRobotMeshes(object, activeRef.current);
        complete(object, error);
        invalidate();
      });
    };
    loader.load(url, (model) => {
      if (!alive) return;
      if (gripper && url.includes("/p7/")) grip.current = addP7Gripper(model);
      setRobot(model);
    });
    return () => { alive = false; };
  }, [gripper, invalidate, url]);
  useEffect(() => {
    if (!robot) return;
    styleRobotMeshes(robot, active);
    invalidate();
  }, [active, invalidate, robot]);
  useFrame(() => {
    grip.current?.(visualOpening(arm));
    const q = active ? shownNow()?.q : useStore.getState().armStatuses[arm]?.q;
    if (!robot || !config || !q || q.length !== config.joint_names.length) return;
    config.joint_names.forEach((name, i) => robot.setJointValue(name, q[i]));
  });
  return robot ? <primitive object={robot} /> : null;
}

function Frustum({ arm }: { arm: Arm }) {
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
    const state = useStore.getState();
    const p = state.arm === arm ? shownNow() : state.armStatuses[arm]?.camera_pose;
    const g = group.current;
    if (!g) return;
    g.visible = !!p;
    if (!p) return;
    g.position.set(p.pos[0], p.pos[1], p.pos[2]);
    g.quaternion.set(p.quat.x, p.quat.y, p.quat.z, p.quat.w);
  });
  return (
    <group name="camera-frustum" ref={group}>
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

// Look between the two arms so their bodies do not hide the product at reset.
const SCENE_PRESETS: Presets = {
  reset: { pos: [0.96, -1.12, 0.92], at: [0.11, -0.10, 0.10] },
  front: { pos: [0.1, -1.55, 0.3], at: [0.1, 0, 0.15] },
  top: { pos: [0.15, -0.201, 1.7], at: [0.15, -0.2, 0] },
};

function ViewRefresh() {
  const invalidate = useThree((s) => s.invalidate);
  useEffect(() => {
    const offStatus = useStore.subscribe((s, prev) => {
      const now = s.status, before = prev.status;
      const other = s.arm === 1 ? 2 : 1;
      const otherQ = s.armStatuses[other]?.q, previousOtherQ = prev.armStatuses[other]?.q;
      const otherMoved = !!otherQ && (!previousOtherQ || numbersChanged(otherQ, previousOtherQ));
      const gripperMoved = ([1, 2] as const).some((arm) => {
        const current = s.armStatuses[arm] as DeviceStatus | null;
        const previous = prev.armStatuses[arm] as DeviceStatus | null;
        return (current?.gripper_closure !== previous?.gripper_closure ||
          (arm === 1 && current?.state === "RUNNING" && current.traj_time !== previous?.traj_time));
      });
      if (gripperMoved || s.arm !== prev.arm || s.view !== prev.view || s.target !== prev.target || s.simMoving !== prev.simMoving || s.simSource !== prev.simSource || otherMoved ||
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
    const offGripper = useGrippers.subscribe(() => invalidate());
    const offTurntable = useSimTurntable.subscribe(() => invalidate());
    return () => { offStatus(); offCompose(); offChat(); offGripper(); offTurntable(); };
  }, [invalidate]);
  useFrame(() => {
    const { simMoving, simSource, tableScene } = useStore.getState();
    if (drawingIsMoving() || (tableScene && useSimTurntable.getState().speed !== 0) ||
        (tableScene && simMoving && simSource)) invalidate();
  });
  return null;
}

function ViewControl({ place }: { place: ArmPlacement | null }) {
  const presets = place ? SCENE_PRESETS : PRESETS;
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
    const pose = shownNow();
    if (!follow.current || !pose || !controls) return;
    const p = place ? { pos: toWorld(place, pose.pos), quat: quatToWorld(place, pose.quat) } : pose;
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
  const trackPreview = useCompose((s) => (!dualSim || s.editArm === arm) && s.playhead !== null && !!validPlan(s));
  const showRoute = useCompose((s) => (!dualSim || s.editArm === arm) && (s.plan?.preview?.points?.length ?? 0) >= 2);
  const set = useStore((s) => s.set);
  const showTarget = mode === "target" && target !== null;
  const hasCamera = armHasCamera(dualSim, arm);
  const scene = useStore((s) => s.tableScene);
  const place = scenePlacement(scene, arm);
  const start = place ? SCENE_PRESETS.reset : PRESETS.reset;
  const overlays = (
    <>
      <axesHelper args={[0.15]} />
      <ComposeOverlay />
      {showTarget && <TargetPoint at={target!} />}
    </>
  );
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
        {hasCamera && <button className="btn sm" type="button" onClick={() => preset("follow")}>跟随相机</button>}
      </div>
      <div style={{ flex: 1, minHeight: 0, position: "relative", background: "radial-gradient(ellipse at 50% 40%, #1a1e22, #131619 75%)" }}>
        <Canvas frameloop="demand" camera={{ position: start.pos, up: [0, 0, 1], fov: 40, near: 0.01, far: 50 }} dpr={[1, 2]}>
          <ambientLight intensity={1.2} />
          <directionalLight position={[1, -1, 2]} intensity={1.6} />
          <directionalLight position={[-1, 1, 1]} intensity={0.5} />
          <group position={[0, 0, place ? -0.041 : 0]} rotation={[Math.PI / 2, 0, 0]}>
            <Grid args={[4, 4]} cellSize={0.05} sectionSize={0.25} cellColor="#2c3238" sectionColor="#414952" fadeDistance={4} infiniteGrid />
          </group>
          {place && scene ? (
            <>
              <SceneLayout scene={scene} />
              {scene.arms.map((placement) => {
                const placedArm = sceneArm(placement);
                const active = placedArm === arm;
                return (
                  <group key={placedArm} name={"table-arm-" + placedArm} position={placement.pos as [number, number, number]}
                    rotation={[0, 0, placement.yaw]}>
                    <Robot arm={placedArm} active={active} gripper={!armHasCamera(dualSim, placedArm)} />
                    {frustum && armHasCamera(dualSim, placedArm) && <Frustum arm={placedArm} />}
                    {active && overlays}
                  </group>
                );
              })}
            </>
          ) : (
            <>
              <Robot arm={arm} active gripper={!hasCamera} />
              {frustum && hasCamera && <Frustum arm={arm} />}
              {overlays}
            </>
          )}
          <OrbitControls makeDefault target={start.at} />
          <ViewControl place={place} />
          <ViewRefresh />
        </Canvas>
        <div className="mono" style={{ position: "absolute", left: 12, bottom: 10, display: "flex", gap: 14, fontSize: "var(--fs-xs)", color: "var(--text-dim)", pointerEvents: "none" }}>
          {frustum && (hasCamera || !!scenePlacement(scene, 2)) && <span className="row" style={{ gap: 6 }}><i style={{ width: 12, height: 2, background: "var(--accent)", display: "block" }} />相机视锥</span>}
          {showTarget && <span className="row" style={{ gap: 6 }}><i style={{ width: 8, height: 8, borderRadius: 4, background: "var(--warn)", display: "block" }} />目标点</span>}
          {place && <span className="row" style={{ gap: 6 }}><i style={{ width: 8, height: 8, background: "var(--ok)", borderRadius: "50%" }} />拍摄对象（转盘上方）</span>}
          {dualSim && trackPreview && <span>轨迹预览 · 机械臂 {arm}</span>}
          {showRoute && <span className="row" style={{ gap: 6 }}><i style={{ width: 14, height: 3, background: "linear-gradient(90deg,#3f7f8f,#e8b65a)", display: "block" }} />规划路线（慢 → 快）</span>}
        </div>
      </div>
    </section>
  );
}
