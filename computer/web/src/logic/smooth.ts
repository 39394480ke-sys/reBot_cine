// Display smoothing for the 3D view. Status arrives about 50 times a second; the view redraws
// on every animation frame (requestAnimationFrame, through react-three-fiber). Each frame the
// shown arm moves part of the way towards the newest status: shown += (latest − shown) · k,
// with k = 1 − e^(−dt/TAU) so it behaves the same at 60 and 120 Hz.
// Display only: control runs on the Pi and is not affected.

import type { Pose, Quat } from "../contracts";
import { useStore } from "./store";

const EPSILON = 1e-6;
export function numbersChanged(a: readonly number[], b: readonly number[]): boolean {
  return a.length !== b.length || a.some((value, i) => Math.abs(value - b[i]) > EPSILON);
}

function rotationChanged(a: Quat, b: Quat): boolean {
  const dot = a.w * b.w + a.x * b.x + a.y * b.y + a.z * b.z;
  return 1 - Math.abs(dot) > EPSILON * EPSILON;
}

export function poseChanged(a: Pose, b: Pose): boolean {
  return numbersChanged(a.pos, b.pos) || rotationChanged(a.quat, b.quat);
}

export function drawingIsMoving(): boolean {
  const status = useStore.getState().status;
  return !!(status && shown && (numbersChanged(status.q, shown.q) ||
    numbersChanged(status.camera_pose.pos, shown.pos) || rotationChanged(status.camera_pose.quat, shown.quat)));
}

const TAU = 0.03; // s; how quickly the shown arm catches up with the newest status

export interface Shown {
  q: number[];
  pos: number[];
  quat: { w: number; x: number; y: number; z: number };
}

let shown: Shown | null = null;
let lastFrame = 0;
let shownArm = 1;

/** The arm to draw this frame. Several components may call it in one frame; it moves once. */
export function shownNow(): Shown | null {
  const { arm, status: s } = useStore.getState();
  if (arm !== shownArm) {
    shownArm = arm;
    shown = null;
  }
  if (!s) return shown;
  const now = performance.now();
  const target: Shown = { q: s.q, pos: s.camera_pose.pos, quat: s.camera_pose.quat };
  if (!shown || shown.q.length !== target.q.length) {
    shown = structuredClone(target);
    lastFrame = now;
    return shown;
  }
  const dt = (now - lastFrame) / 1000;
  if (dt < 0.001) return shown; // already moved this frame
  lastFrame = now;
  const k = 1 - Math.exp(-Math.min(dt, 0.1) / TAU);
  const step = (a: number[], b: number[]) => a.map((x, i) => x + (b[i] - x) * k);
  const a = shown.quat, b = target.quat;
  const sign = a.w * b.w + a.x * b.x + a.y * b.y + a.z * b.z < 0 ? -1 : 1; // short way round
  const [w, x, y, z] = step([a.w, a.x, a.y, a.z], [sign * b.w, sign * b.x, sign * b.y, sign * b.z]);
  const n = Math.hypot(w, x, y, z) || 1;
  shown = { q: step(shown.q, target.q), pos: step(shown.pos, target.pos), quat: { w: w / n, x: x / n, y: y / n, z: z / n } };
  return shown;
}
