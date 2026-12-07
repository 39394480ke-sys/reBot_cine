import type { ArmPlacement, Pose, Scene } from "../contracts";
import type { Arm } from "./store";

/** In the dual tabletop setup, A carries the gripper and B carries the camera. */
export const armHasCamera = (dual: boolean, arm: Arm): boolean => !dual || arm === 2;

export const sceneArm = (placement: ArmPlacement): Arm => placement.arm === "a" ? 1 : 2;

export function scenePlacement(scene: Scene | null, arm: Arm): ArmPlacement | null {
  return scene?.arms.find((placement) => sceneArm(placement) === arm) ?? null;
}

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

/** Convert the arm-local optical pose for rendering in the shared simulation. */
export function sceneCameraPose(scene: Scene | null, arm: Arm, pose: Pose): Pose {
  const placement = scenePlacement(scene, arm);
  return placement ? { pos: toWorld(placement, pose.pos), quat: quatToWorld(placement, pose.quat) } : pose;
}
