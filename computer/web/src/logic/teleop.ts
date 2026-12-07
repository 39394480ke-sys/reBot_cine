// Turns stick and slider values into TeleopCmd, and sends them 50 times a second.
// Signs follow the table "网页怎么填 deadman 和 axes" in the data doc (checked against
// pi/executor/teleop.py). The gamepad is read in the same loop.

import type { TeleopCmd } from "../contracts";
import { clearPlayback } from "./compose";
import { abortTracking, trackCommand } from "./track";
import { readPad } from "./gamepad";
import { readKeys, startKeyboard } from "./keyboard";
import { sync } from "./local";
import { armHasCamera } from "./tableScene";
import { gates } from "./gating";
import { run, sendTeleop, switchSimArm } from "./link";
import { type Arm, type Frame, type Input, type Mode, type Vec3, ZERO_INPUT, useStore } from "./store";

const SEND_HZ = 50;

type Axes = TeleopCmd["axes"];

export function toAxes(mode: Mode, frame: Frame, i: Input): Axes {
  const [px, py] = i.pan;
  const [rx, ry] = i.rot;
  if (mode === "target") return [-i.dist, px, py, i.roll, 0, 0];
  if (frame === "camera") return [px, -py, i.dist, ry, rx, i.roll];
  return [i.dist, -px, py, i.roll, -ry, -rx];
}

const isZero = (i: Input) =>
  !i.pan[0] && !i.pan[1] && !i.rot[0] && !i.rot[1] && !i.dist && !i.roll;

let waitForNeutral = false;

export function pickArm(arm: Arm): void {
  if (!switchSimArm(arm)) return;
  const state = useStore.getState();
  if (!armHasCamera(state.dualSim, arm)) {
    if (state.view.preset === "follow") state.set({ view: { preset: "reset", n: state.view.n + 1 } });
    if (state.targetHow === "views") state.set({ targetHow: "manual" });
  }
  clearPlayback();
  waitForNeutral = true;
  abortTracking();
  void sync(true);
}

/** Hand guiding is a board state. Only change the remote mode after the board accepts leaving it. */
export async function pickMotionMode(mode: Mode | "hand"): Promise<void> {
  const s = useStore.getState();
  if (s.changingMotionMode) return;
  const g = gates(s.conn, s.status, s.clientId, s.cameras, s.mode, s.target);
  const hand = g.state === "GRAVITY_COMP";
  if (mode === "hand" ? !g.handOn : hand ? !g.handOff : mode === s.mode) return;
  waitForNeutral = true;
  s.set({ source: null, screenHeld: null, input: ZERO_INPUT });
  if (!hand && mode !== "hand") { s.set({ mode }); return; }
  s.set({ changingMotionMode: true });
  try {
    const result = await run(hand ? "gravity_comp_off" : "gravity_comp_on");
    if (result.ok && mode !== "hand") s.set({ mode });
  } finally {
    s.set({ changingMotionMode: false });
  }
}

/** Camera pose + dist along its +Z (lens forward). */
export function pointAhead(pos: number[], q: { w: number; x: number; y: number; z: number }, d: number): Vec3 {
  const { w, x, y, z } = q;
  const fz: Vec3 = [2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)];
  return [pos[0] + d * fz[0], pos[1] + d * fz[1], pos[2] + d * fz[2]];
}

function tick(): void {
  const s = useStore.getState();
  const zero = ZERO_INPUT;
  const g = gates(s.conn, s.status, s.clientId, s.cameras, s.mode, s.target);

  // The first source to start keeps control until it is fully released.
  const pad = readPad(false); // detect every physical input, including the target-lock right stick
  const padInput = s.mode === "target" ? { ...pad.input, rot: [0, 0] as [number, number] } : pad.input;
  const keys = readKeys();
  // Input held before control becomes available must return to neutral first.
  if (!g.teleop) waitForNeutral = true;
  if (waitForNeutral && !s.changingMotionMode && !s.screenHeld && !pad.active && !keys.active) waitForNeutral = false;
  const switching = s.changingMotionMode || waitForNeutral;
  const manual = switching || !!s.screenHeld || pad.active || keys.active || (s.source !== "track" && !isZero(s.input));
  const tracked = trackCommand(manual);
  if (tracked && g.mine) {
    s.set({ source: tracked.deadman ? "track" : null });
    sendTeleop(tracked);
    if (!manual) return;
  }
  let source = s.source === "track" ? null : s.source;
  if ((source === "pad" && !pad.active) || (source === "keyboard" && !keys.active)) {
    source = null;
    s.set({ source: null, input: zero });
  }
  if (!switching && source === null && s.screenHeld) source = "screen";
  if (!switching && source === null && pad.active && g.teleop) source = "pad";
  if (!switching && source === null && keys.active && g.teleop) source = "keyboard";
  if (source !== s.source) s.set({ source });
  if (source === "pad") s.set({ input: { ...zero, ...padInput } });
  if (source === "keyboard") s.set({ input: { ...zero, ...keys.input } });

  if (!g.mine) return;
  const input = useStore.getState().input;
  const deadman = !switching && g.teleop && source !== null;
  const cmd: Omit<TeleopCmd, "seq"> = {
    deadman,
    mode: s.mode === "target" ? "target_lock" : "cartesian",
    frame: s.frame,
    target_pos: s.mode === "target" ? s.target : null,
    axes: deadman ? toAxes(s.mode, s.frame, input) : toAxes(s.mode, s.frame, zero),
    speed_scale: s.speed / 100,
  };
  sendTeleop(cmd);
  if (!deadman && source === null && !isZero(input)) s.set({ input: zero });
}

export function startTeleopLoop(): void {
  startKeyboard();
  setInterval(tick, 1000 / SEND_HZ);
}
