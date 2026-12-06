// Shared tabletop layout for the local P7 simulation.
import { useEffect, useMemo, useState } from "react";
import * as THREE from "three";
import type { ArmPlacement, Scene } from "../contracts";
import { getScene, loadArmConfig } from "../logic/local";
import { type Arm, useStore } from "../logic/store";

const DISC_THICK = 0.006; // m, just for the picture
const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

/** The turntable disc at the world origin. */
function Disc({ diameter }: { diameter: number }) {
  const line = useMemo(
    () => new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(0, 0, DISC_THICK + 0.0005), new THREE.Vector3(diameter / 2, 0, DISC_THICK + 0.0005)]),
    [diameter],
  );
  const color = useMemo(() => css("--text-dim"), []);
  return (
    <group>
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

export function useScene(enabled: boolean): Scene | null {
  const [scene, setScene] = useState<Scene | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    void getScene().then((value) => { if (active) setScene(value); }, () => {});
    for (const arm of [1, 2] as const) {
      if (!useStore.getState().armConfigs[arm]) void loadArmConfig(arm).catch(() => {});
    }
    return () => { active = false; };
  }, [enabled]);
  return enabled ? scene : null;
}

export const sceneArm = (placement: ArmPlacement): Arm => placement.arm === "a" ? 1 : 2;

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

export function SceneLayout({ scene }: { scene: Scene }) {
  return (
    <>
      <Disc diameter={scene.turntable_diameter} />
      <Subject at={scene.target as [number, number, number]} />
    </>
  );
}
