// The table layout in the 3D view (data/computer/scene.json, shared/contracts/scene.py): the other arm,
// the turntable disc and the subject point, in the world frame (origin at the turntable centre). The 3D
// view draws in that frame whichever arm is shown (View3D puts the shown arm and its overlays at its
// placement), so switching arms does not turn the view. Display only: nothing here is planned,
// checked for collisions or sent.

import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import type { ArmPlacement, RobotConfig, Scene } from "../contracts";
import { statusOf } from "../logic/link";
import { getRobotConfigOf, getScene } from "../logic/local";
import { type ArmId, useStore } from "../logic/store";
import { Gripper3D } from "./Gripper3D";

const DISC_THICK = 0.006; // m, just for the picture
const TAU = 0.03; // s, display smoothing of the other arm, like logic/smooth.ts

const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** The arm not shown, from its own cached config, following its latest status. */
function OtherArm({ arm }: { arm: ArmId }) {
  const [config, setConfig] = useState<RobotConfig | null>(null);
  const [robot, setRobot] = useState<URDFRobot | null>(null);
  const shown = useRef<number[] | null>(null);
  useEffect(() => {
    let alive = true;
    getRobotConfigOf(arm).then((c) => { if (alive) setConfig(c); }, () => {});
    return () => { alive = false; };
  }, [arm]);
  useEffect(() => {
    setRobot(null);
    if (!config) return;
    let alive = true;
    new URDFLoader().load(`/static/robot/${config.urdf}`, (r) => {
      r.traverse((o) => {
        const m = o as THREE.Mesh;
        if (!m.isMesh) return;
        const mat = (m.material as THREE.MeshPhongMaterial).clone();
        mat.transparent = true;
        mat.opacity = 0.55; // the arm not shown: dimmer
        m.material = mat;
      });
      if (alive) setRobot(r);
    });
    return () => { alive = false; };
  }, [config]);
  useFrame((_, dt) => {
    const q = statusOf(arm)?.q;
    if (!robot || !config || !q || q.length !== config.joint_names.length) return;
    const k = 1 - Math.exp(-Math.min(dt, 0.1) / TAU);
    shown.current = shown.current && shown.current.length === q.length ? shown.current.map((x, i) => x + (q[i] - x) * k) : [...q];
    shown.current.forEach((v, i) => robot.setJointValue(config.joint_names[i], v));
  });
  return robot ? <><primitive object={robot} /><Gripper3D robot={robot} status={() => statusOf(arm)} opacity={0.55} /></> : null;
}

/** The turntable disc at the world origin, turning with the turntable's feedback when connected. */
function Disc({ diameter }: { diameter: number }) {
  const turn = useRef<THREE.Group>(null);
  const line = useMemo(
    () => new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, DISC_THICK + 0.0005), new THREE.Vector3(diameter / 2, 0, DISC_THICK + 0.0005)]),
    [diameter],
  );
  const color = useMemo(() => css("--text-dim"), []);
  useFrame(() => {
    const a = useStore.getState().turntableAngle;
    if (turn.current && a !== null) turn.current.rotation.z = -a; // positive is clockwise seen from above
  });
  return (
    <group ref={turn}>
      <mesh position={[0, 0, DISC_THICK / 2]} rotation={[Math.PI / 2, 0, 0]}>
        <cylinderGeometry args={[diameter / 2, diameter / 2, DISC_THICK, 48]} />
        <meshStandardMaterial color="#5b6470" roughness={0.8} />
      </mesh>
      <lineSegments geometry={line}>
        <lineBasicMaterial color={color} />
      </lineSegments>
    </group>
  );
}

function Subject({ at }: { at: [number, number, number] }) {
  const color = useMemo(() => css("--ok"), []);
  const drop = useMemo(
    () => new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(...at), new THREE.Vector3(at[0], at[1], 0)]),
    [at],
  );
  return (
    <>
      <mesh position={at}>
        <sphereGeometry args={[0.01, 20, 12]} />
        <meshBasicMaterial color={color} />
      </mesh>
      <lineSegments geometry={drop}>
        <lineBasicMaterial color={color} transparent opacity={0.45} />
      </lineSegments>
    </>
  );
}

export function useScene(): Scene | null {
  const [scene, setScene] = useState<Scene | null>(null);
  useEffect(() => {
    getScene().then(setScene, () => {});
  }, []);
  return scene;
}

/** Where an arm stands in the scene; null without a scene or when it is not listed. */
export const placementOf = (scene: Scene | null, arm: ArmId): ArmPlacement | null =>
  scene?.arms.find((p) => p.arm === arm) ?? null;

/** Shown-arm base-frame point → world. */
export function toWorld(p: ArmPlacement, v: number[]): [number, number, number] {
  const c = Math.cos(p.yaw), s = Math.sin(p.yaw);
  return [p.pos[0] + c * v[0] - s * v[1], p.pos[1] + s * v[0] + c * v[1], p.pos[2] + v[2]];
}

/** Shown-arm base-frame orientation → world (turned by yaw about Z). */
export function quatToWorld(p: ArmPlacement, q: { w: number; x: number; y: number; z: number }) {
  const w = Math.cos(p.yaw / 2), z = Math.sin(p.yaw / 2); // (w, 0, 0, z) ⊗ q
  return { w: w * q.w - z * q.z, x: w * q.x - z * q.y, y: w * q.y + z * q.x, z: w * q.z + z * q.w };
}

/** The disc, the subject point and the arms other than the one shown, in the world frame. */
export function SceneLayout({ scene }: { scene: Scene }) {
  const arm = useStore((s) => s.arm);
  const arms = useStore((s) => s.arms);
  const others = scene.arms.filter((p) => p.arm !== arm && arms.some((a) => a.id === p.arm));
  return (
    <>
      <Disc diameter={scene.turntable_diameter} />
      <Subject at={scene.target as [number, number, number]} />
      {others.map((p) => (
        <group key={p.arm} position={p.pos as [number, number, number]} rotation={[0, 0, p.yaw]}>
          <OtherArm arm={p.arm} />
        </group>
      ))}
    </>
  );
}
