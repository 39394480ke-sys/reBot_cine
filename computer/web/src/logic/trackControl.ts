// Pure controller: the .lab simulator's two angular channels, in the robot's Z-up world.
import type { Quat, TrackResult, TeleopCmd } from "../contracts";
export const WIDTH = 640;
// Buffer, per axis and as a fraction of the frame: start turning beyond START, stop inside STOP.
export const START = 0.1,
  STOP = 0.03,
  CENTER_TAU = 0.1,
  RETURN_TAU = 0.6;
export const FF_GAIN = 0, // off: wrongly timed frames made the camera chase its own motion
  FF_TAU = 0.2,
  FF_GATE = (2 * Math.PI) / 180;
export const MAX_SPEED = (30 * Math.PI) / 180,
  MAX_ACC = (60 * Math.PI) / 180;
export const REPLY_TIMEOUT = 0.5;
export type Pair = [number, number];
export type Box = NonNullable<TrackResult["box"]>;
export type V3 = [number, number, number];
export const clamp = (x: number, a: number, b: number) =>
  Math.max(a, Math.min(b, x));
export function rotate(q: Quat, v: V3): V3 {
  const { w, x, y, z } = q;
  return [
    (1 - 2 * (y * y + z * z)) * v[0] +
      2 * (x * y - w * z) * v[1] +
      2 * (x * z + w * y) * v[2],
    2 * (x * y + w * z) * v[0] +
      (1 - 2 * (x * x + z * z)) * v[1] +
      2 * (y * z - w * x) * v[2],
    2 * (x * z - w * y) * v[0] +
      2 * (y * z + w * x) * v[1] +
      (1 - 2 * (x * x + y * y)) * v[2],
  ];
}
export function slerp(a: Quat, b: Quat, t: number): Quat {
  const av = [a.w, a.x, a.y, a.z],
    bv = [b.w, b.x, b.y, b.z];
  let dot = av.reduce((s, v, i) => s + v * bv[i], 0);
  if (dot < 0) {
    dot = -dot;
    for (let i = 0; i < 4; i++) bv[i] = -bv[i];
  }
  const angle = Math.acos(clamp(dot, -1, 1));
  const u = angle < 1e-6 ? 1 - t : Math.sin((1 - t) * angle) / Math.sin(angle);
  const v = angle < 1e-6 ? t : Math.sin(t * angle) / Math.sin(angle);
  const r = av.map((x, i) => u * x + v * bv[i]),
    n = Math.hypot(...r);
  return { w: r[0] / n, x: r[1] / n, y: r[2] / n, z: r[3] / n };
}
export interface ControlState {
  filtered: Pair;
  velocity: Pair;
  world: Pair | null;
  time: number | null;
  turning: [boolean, boolean];
}
export const newControl = (): ControlState => ({
  filtered: [0, 0],
  velocity: [0, 0],
  world: null,
  time: null,
  turning: [false, false],
});
const wrap = (x: number) => Math.atan2(Math.sin(x), Math.cos(x));
export function controlStep(
  s: ControlState,
  center: Pair,
  height: number,
  hfov: number,
  q: Quat,
  time: number,
): { state: ControlState; want: Pair } {
  const dt = s.time === null ? 1 / 30 : time - s.time;
  if (dt <= 0) return { state: s, want: [0, 0] };
  const f = WIDTH / 2 / Math.tan((hfov * Math.PI) / 360);
  const offset: Pair = [center[0] - WIDTH / 2, center[1] - height / 2];
  const filtered = offset.map(
    (x, i) =>
      s.filtered[i] + (1 - Math.exp(-dt / CENTER_TAU)) * (x - s.filtered[i]),
  ) as Pair;
  const ray = rotate(q, [offset[0] / f, offset[1] / f, 1]);
  // Positive yaw means rightward: clockwise about base +Z, matching simulator yaw.
  const world: Pair = [
    -Math.atan2(ray[1], ray[0]),
    Math.atan2(ray[2], Math.hypot(ray[0], ray[1])),
  ];
  // Estimate target motion in world coordinates for feed-forward.
  const velocity = s.world
    ? (world.map(
        (x, i) =>
          s.velocity[i] +
          (1 - Math.exp(-dt / FF_TAU)) *
            (wrap(x - s.world![i]) / dt - s.velocity[i]),
      ) as Pair)
    : s.velocity;
  const moving = Math.hypot(...velocity) >= FF_GATE;
  const angles: Pair = [
    Math.atan(filtered[0] / f),
    -Math.atan(filtered[1] / f),
  ];
  // Buffer: start once the offset leaves START, keep the full offset until it is back inside STOP.
  const turning = filtered.map((x, i) => {
    const size = [WIDTH, height][i];
    return s.turning[i] ? Math.abs(x) > size * STOP : Math.abs(x) > size * START;
  }) as [boolean, boolean];
  const want = angles.map((a, i) =>
    clamp(
      (turning[i] ? a : 0) / RETURN_TAU + FF_GAIN * (moving ? velocity[i] : 0),
      -MAX_SPEED,
      MAX_SPEED,
    ),
  ) as Pair;
  return { state: { filtered, velocity, world, time, turning }, want };
}
export function ramp(current: Pair, want: Pair, dt: number): Pair {
  return current.map(
    (v, i) => v + clamp(want[i] - v, -MAX_ACC * dt, MAX_ACC * dt),
  ) as Pair;
}
export function trackingAxes(speed: Pair, q: Quat): TeleopCmd["axes"] {
  const x = rotate(q, [1, 0, 0]);
  return [
    0,
    0,
    0,
    (x[0] * speed[1]) / 0.6,
    (x[1] * speed[1]) / 0.6,
    (x[2] * speed[1] - speed[0]) / 0.6,
  ];
}
