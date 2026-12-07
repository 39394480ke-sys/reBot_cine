// Sim camera (sim mode only): a small scene in front of the arm, seen from RobotStatus.camera_pose.
// The ui/SimCamera.tsx canvas draws it; tracking takes each frame together with the pose it was
// drawn from, so pixels and pose always match (no time lookup, which differs between browsers).
//
// Statuses arrive unevenly and RobotStatus has no sample time, so the picture does not take the
// latest one: it looks up the pose SIM_POSE_DELAY back on the statuses' arrival times, between
// the two statuses around that time (simPoseAt), or the end one outside the kept range. This
// smooths statuses the board sends late, as long as no gap between them is longer than the
// delay. Statuses held up on the way and delivered together still make the picture jump: their
// arrival times do not tell how far apart they were taken.
//
// Usable only while the page is online to a board that says is_sim === true, on the connection
// it was chosen on, with a fresh status. Anything else and the monitor drops it at once.

import type { Pose, Quat, Scene } from "../contracts";
import { currentLink, statusAge } from "./link";
import { type Arm, useStore } from "./store";
import { armHasCamera, scenePlacement } from "./tableScene";
import { clamp, rotate, slerp, type V3 } from "./trackControl";

export const SIM_HFOV_DEG = 60; // render and tracking use the same value; no camera-library entry needed
export const SIM_W = 640;
export const SIM_H = 360;
// s, the picture looks up the pose this far back (arrival times); longer than the longest gap
// between statuses seen from a sim board (59 ms)
export const SIM_POSE_DELAY = 0.06;
const POSE_KEEP = 0.5; // s of status poses kept for that
export const SIM_STATUS_MAX_AGE = 500; // ms without a status: the sim camera quits
export const SIM_FRAME_MAX_AGE = 0.5; // s without a new picture: a tracking run ends

const ROUTE_DIST = 0.6; // m, route centre ahead of the lens when the scene is placed
const START_DEG = 10; // target starts this far right of the picture centre
const ROUTE_DEPTH = 0.08; // m, half the route's extent along the view direction
const LAP = 20; // s per lap
export const TARGET_SIZE = 0.06; // m, cube side

/** Placed once when the sim camera is chosen; fixed in the world afterwards. */
export interface Anchor {
  center: V3; // route centre
  right: V3; // horizontal unit vector, right in the picture at placement
  fwd: V3; // horizontal unit vector, ahead at placement
}

export interface SimFrame {
  id: number;
  canvas: HTMLCanvasElement; // 640×360 copy taken right after the draw
  q: Quat; // optical orientation this frame was drawn from
  time: number; // s, performance.now() / 1000
}

interface Placement {
  anchor: Anchor;
  phase: number;
}

const placements = new Map<string, Placement>();
let anchor: Anchor | null = null;
let activeSceneKey: string | null = null;
let cameraArm: Arm = 1;
let phase = 0; // rad along the route; 0 = start point
let boundLink = 0;
let frame: SimFrame | null = null;
let waiters: ((f: SimFrame) => void)[] = [];
const poses: Record<Arm, { time: number; pose: Pose }[]> = { 1: [], 2: [] };
const arms = [1, 2] as const;

const add = (a: V3, b: V3, k = 1): V3 => [a[0] + k * b[0], a[1] + k * b[1], a[2] + k * b[2]];
const conj = (q: Quat): Quat => ({ w: q.w, x: -q.x, y: -q.y, z: -q.z });
export const vfovDeg = () =>
  (2 * Math.atan(Math.tan((SIM_HFOV_DEG * Math.PI) / 360) / (SIM_W / SIM_H)) * 180) / Math.PI;

useStore.subscribe((s, prev) => {
  if (prev.simMoving && !s.simMoving) rememberSimScene();
  for (const arm of arms) {
    const status = s.armStatuses[arm];
    const history = poses[arm];
    if (!status?.is_sim) history.length = 0;
    else if (status !== prev.armStatuses[arm]) {
      const t = performance.now() / 1000;
      history.push({ time: t, pose: status.camera_pose });
      while (history.length > 1 && history[0].time < t - POSE_KEEP) history.shift();
    }
  }
});

/** Camera pose at time t (s, performance.now() / 1000), between the two statuses around it. */
export function simPoseAt(arm: Arm, t: number): Pose | null {
  const history = poses[arm];
  if (!history.length) return null;
  for (let i = history.length - 1; i > 0; i--) {
    const a = history[i - 1], b = history[i];
    if (t < a.time) continue;
    if (t >= b.time || b.time <= a.time) return b.pose;
    const k = clamp((t - a.time) / (b.time - a.time), 0, 1);
    return {
      pos: add(a.pose.pos, add(b.pose.pos, a.pose.pos, -1), k),
      quat: slerp(a.pose.quat, b.pose.quat, k),
    };
  }
  return history[0].pose; // older than everything kept, or only one status so far
}

/** Online, fresh status, and the board says it is a simulation. */
export function simAllowedNow(arm = cameraArm): boolean {
  const { dualSim, armStatuses } = useStore.getState();
  return armHasCamera(dualSim, arm) && statusAge(arm) <= SIM_STATUS_MAX_AGE && armStatuses[arm]?.is_sim === true;
}

export const simCameraArm = () => cameraArm;
export const simCameraLink = () => currentLink(cameraArm);

/** The chosen sim camera is still on the connection it was chosen on, and still allowed. */
export function simSourceValid(arm = cameraArm): boolean {
  return arm === cameraArm && boundLink !== 0 && boundLink === currentLink(arm) && simAllowedNow(arm);
}

/** Where the target is now (centre of the cube). */
export function targetAt(a: Anchor, p = phase): V3 {
  const r = ROUTE_DIST * Math.tan((START_DEG * Math.PI) / 180);
  return add(add(a.center, a.right, r * Math.cos(p)), a.fwd, ROUTE_DEPTH * Math.sin(p));
}

function sceneKey(arm: Arm): string | null {
  const address = useStore.getState().armConnections[arm]?.address;
  return address ? "rebot-cine.sim-scene.v1:" + arm + ":" + address : null;
}

function isSceneVector(value: unknown): value is V3 {
  return Array.isArray(value) && value.length === 3 && value.every((n) => typeof n === "number" && Number.isFinite(n));
}

function storedScene(key: string | null): Placement | undefined {
  if (!key) return undefined;
  const existing = placements.get(key);
  if (existing) return existing;
  try {
    const saved: Placement | null = JSON.parse(localStorage.getItem(key) ?? "null");
    if (!saved || !saved.anchor || !Number.isFinite(saved.phase)) return undefined;
    const { center, right, fwd } = saved.anchor;
    if (!isSceneVector(center) || !isSceneVector(right) || !isSceneVector(fwd)) return undefined;
    if (Math.hypot(...right) < 0.5 || Math.hypot(...fwd) < 0.5) return undefined;
    placements.set(key, saved);
    return saved;
  } catch {
    return undefined; // The camera can still place a scene if browser storage is unavailable.
  }
}

export function rememberSimScene(): void {
  if (!activeSceneKey || !anchor) return;
  const placement = { anchor, phase };
  placements.set(activeSceneKey, placement);
  try {
    localStorage.setItem(activeSceneKey, JSON.stringify(placement));
  } catch { /* Browser storage is optional. */ }
}

function bindSimScene(arm: Arm, link: number, key: string, placement: Placement): void {
  anchor = placement.anchor;
  phase = placement.phase;
  activeSceneKey = key;
  cameraArm = arm;
  boundLink = link;
  frame = null;
  waiters = [];
  rememberSimScene();
}

/** Keep a single turntable angle for both cameras when they use the shared tabletop. */
function tabletopKey(): string {
  const connections = useStore.getState().armConnections;
  return "rebot-cine.sim-tabletop.v1:" + (connections[1]?.address ?? "") + ":" + (connections[2]?.address ?? "");
}

function tabletopPlacement(scene: Scene): Placement {
  return {
    anchor: { center: scene.target as V3, right: [1, 0, 0], fwd: [0, 1, 0] },
    phase: storedScene(tabletopKey())?.phase ?? 0,
  };
}

/** Restore the selected camera's scene, or place it once for this simulated arm. */
export function placeSimScene(arm: Arm, reference?: Pose): string | null {
  const key = sceneKey(arm);
  if (!key || !simAllowedNow(arm)) return "这台仿真相机还没连上";
  const link = currentLink(arm);
  const table = useStore.getState().tableScene;
  if (table && scenePlacement(table, arm)) {
    bindSimScene(arm, link, tabletopKey(), tabletopPlacement(table));
    return null;
  }
  const initial = storedScene(key) ?? (reference ? { anchor: photoAnchor(reference), phase: 0 } : undefined);
  if (initial) {
    bindSimScene(arm, link, key, initial);
    return null;
  }
  const pose = useStore.getState().armStatuses[arm]!.camera_pose;
  const ahead = rotate(pose.quat, [0, 0, 1]);
  const flat = Math.hypot(ahead[0], ahead[1]);
  if (flat < 0.3) return "镜头太朝上或朝下：先把镜头调到大致水平朝前再选";
  const fwd: V3 = [ahead[0] / flat, ahead[1] / flat, 0];
  const right: V3 = [fwd[1], -fwd[0], 0]; // Z up: right of the horizontal view direction
  const a: Anchor = { center: add(pose.pos as V3, ahead, ROUTE_DIST), right, fwd };
  if (a.center[2] - TARGET_SIZE / 2 < 0.005) return "路线会落到桌面以下：先把镜头调到大致水平朝前再选";
  // the start point must be inside the picture
  const d = rotate(conj(pose.quat), add(targetAt(a, 0), pose.pos as V3, -1));
  const tx = Math.tan((SIM_HFOV_DEG * Math.PI) / 360), ty = tx * (SIM_H / SIM_W);
  if (d[2] <= 0.05 || Math.abs(d[0] / d[2]) > tx * 0.9 || Math.abs(d[1] / d[2]) > ty * 0.9) {
    return "目标物起点不在画面里：先把镜头调到大致水平朝前再选";
  }
  bindSimScene(arm, link, key, { anchor: a, phase: 0 });
  return null;
}

export function releaseSimScene(): void {
  rememberSimScene();
  activeSceneKey = null;
  anchor = null;
  boundLink = 0;
  frame = null;
  waiters = [];
}

export const simAnchor = (arm: Arm) => arm === cameraArm ? anchor : null;
export const simTargetPhase = () => activeSceneKey ? phase : storedScene(tabletopKey())?.phase ?? 0;

/** Use the saved camera scene for reconstructions whenever it is available. */
export function simPhotoPlacement(arm: Arm, reference: Pose): Placement {
  const table = useStore.getState().tableScene;
  if (table && scenePlacement(table, arm)) {
    const placement = tabletopPlacement(table);
    return { ...placement, phase: simTargetPhase() };
  }
  return storedScene(sceneKey(arm)) ?? { anchor: photoAnchor(reference), phase: 0 };
}

function photoAnchor(reference: Pose): Anchor {
  const ahead = rotate(reference.quat, [0, 0, 1]);
  const flat = Math.hypot(ahead[0], ahead[1]);
  const fwd: V3 = flat < 0.3 ? [1, 0, 0] : [ahead[0] / flat, ahead[1] / flat, 0];
  const center = add(reference.pos as V3, flat < 0.3 ? fwd : ahead, ROUTE_DIST);
  center[2] = Math.max(center[2], TARGET_SIZE / 2 + 0.005);
  return { center, fwd, right: [fwd[1], -fwd[0], 0] };
}

/** Advance the target by dt seconds when moving is on. */
export function stepTarget(dt: number): void {
  if (useStore.getState().simMoving) phase = (phase + (dt * 2 * Math.PI) / LAP) % (2 * Math.PI);
}

/** Called by the canvas right after each draw. */
export function publishSimFrame(f: SimFrame): void {
  frame = f;
  const w = waiters;
  waiters = [];
  for (const cb of w) cb(f);
}

export const latestSimFrame = () => frame;

/** A picture newer than SIM_FRAME_MAX_AGE exists. */
export function simFresh(): boolean {
  return !!frame && performance.now() / 1000 - frame.time <= SIM_FRAME_MAX_AGE;
}

/** Call cb once with the first frame newer than `after`. Returns a cancel function. */
export function nextSimFrame(after: number, cb: (f: SimFrame) => void): () => void {
  if (frame && frame.id > after) {
    const f = frame;
    let live = true;
    queueMicrotask(() => { if (live) cb(f); });
    return () => { live = false; };
  }
  waiters.push(cb);
  return () => { waiters = waiters.filter((w) => w !== cb); };
}
