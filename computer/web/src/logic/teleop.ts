// Turns stick and slider values into TeleopCmd, and sends them 50 times a second.
// Signs follow the table "网页怎么填 deadman 和 axes" in the data doc (checked against
// pi/executor/teleop.py). The gamepad is read in the same loop.

import type { TeleopCmd } from "../contracts";
import { trackCommand } from "./track";
import { readPad } from "./gamepad";
import { readKeys, startKeyboard } from "./keyboard";
import { gates } from "./gating";
import { sendTeleop } from "./link";
import { type Frame, type Input, type Mode, type Vec3, zeroInput, useStore } from "./store";

const SEND_HZ = 50;

type Axes = TeleopCmd["axes"];

export function toAxes(mode: Mode, frame: Frame, i: Input): Axes {
  const [px, py] = i.pan;
  const [rx, ry] = i.rot;
  if (mode === "joint") return i.joints.slice() as Axes;
  if (mode === "target") return [-i.dist, px, py, i.roll, 0, 0];
  if (frame === "camera") return [px, -py, i.dist, ry, rx, i.roll];
  return [i.dist, -px, py, i.roll, -ry, -rx];
}

const isZero = (i: Input) =>
  !i.pan[0] && !i.pan[1] && !i.rot[0] && !i.rot[1] && !i.dist && !i.roll && i.joints.every((v) => !v);

/** Camera pose + dist along its +Z (lens forward). */
export function pointAhead(pos: number[], q: { w: number; x: number; y: number; z: number }, d: number): Vec3 {
  const { w, x, y, z } = q;
  const fz: Vec3 = [2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)];
  return [pos[0] + d * fz[0], pos[1] + d * fz[1], pos[2] + d * fz[2]];
}

function tick(): void {
  const s = useStore.getState();
  const n = s.robotConfig?.joint_names.length ?? 0;
  const zero = zeroInput(n);
  if (s.input.joints.length !== n) s.set({ input: zero, source: null, screenHeld: null });
  const g = gates(s.conn, s.status, s.clientId, s.cameras, s.tab, s.mode, s.target);

  // gamepad: never in joint mode; the first source to start keeps control until it is fully released
  const pad = readPad(false); // detect every physical input, including the target-lock right stick
  const padInput = s.mode === "target" ? { ...pad.input, rot: [0, 0] as [number, number] } : pad.input;
  if (pad.connected !== s.padConnected) s.set({ padConnected: pad.connected });
  // keyboard: only on the "找机位" tab and not in joint mode
  const keysUsable = s.tab === "find" && s.mode !== "joint";
  const keys = keysUsable ? readKeys() : { active: false, input: {} };
  const manual = !!s.screenHeld || pad.active || keys.active || (s.source !== "track" && !isZero(s.input));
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
  if (source === null && s.screenHeld) source = "screen";
  if (source === null && pad.active && s.mode !== "joint" && g.teleop) source = "pad";
  if (source === null && keys.active && g.teleop) source = "keyboard";
  if (source !== s.source) s.set({ source });
  if (source === "pad") s.set({ input: { ...zero, ...padInput } });
  if (source === "keyboard") s.set({ input: { ...zero, ...keys.input } });

  if (!g.mine || !n) return;
  const input = useStore.getState().input;
  const deadman = g.teleop && source !== null;
  const cmd: Omit<TeleopCmd, "seq"> = {
    deadman,
    mode: s.mode === "joint" ? "joint" : s.mode === "target" ? "target_lock" : "cartesian",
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
