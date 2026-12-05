// Xbox gamepad through the browser's Gamepad API (standard mapping), read every send cycle.
// The result is in the same terms as the on-screen controls (data doc, section 7):
//   left stick = translation disc, right stick = rotation disc, RT − LT = forward/back slider,
//   RB / LB = roll slider at ±ROLL_BUTTON. Target lock ignores the right stick.

import type { Input } from "./store";

const DEADZONE = 0.1;
// RB / LB turn at a fixed rate; the value is to be tuned on the real arm.
export const ROLL_BUTTON = 0.5;

const LX = 0, LY = 1, RX = 2, RY = 3; // axes
const LB = 4, RB = 5, LT = 6, RT = 7; // buttons

function stick(x: number, y: number): [number, number] {
  const m = Math.hypot(x, y);
  if (m < DEADZONE) return [0, 0];
  const k = Math.min(1, (m - DEADZONE) / (1 - DEADZONE)) / m; // rescale so it starts from 0 at the deadzone
  return [x * k, -y * k]; // the API's y points down
}

function trigger(v: number): number {
  return v < DEADZONE ? 0 : (v - DEADZONE) / (1 - DEADZONE);
}

export interface PadRead {
  active: boolean; // any stick out of the deadzone, a trigger pressed or a bumper held
  input: Partial<Input>;
}

export function readPad(targetLock: boolean): PadRead {
  let pad: Gamepad | null = null;
  for (const g of navigator.getGamepads?.() ?? []) {
    if (g) {
      pad = g;
      break;
    }
  }
  if (!pad) return { active: false, input: {} };
  const ax = (i: number) => pad!.axes[i] ?? 0;
  const btn = (i: number) => pad!.buttons[i];
  const pan = stick(ax(LX), ax(LY));
  const rot = targetLock ? ([0, 0] as [number, number]) : stick(ax(RX), ax(RY));
  const rt = trigger(btn(RT)?.value ?? 0);
  const lt = trigger(btn(LT)?.value ?? 0);
  const rb = !!btn(RB)?.pressed;
  const lb = !!btn(LB)?.pressed;
  const roll = (rb ? ROLL_BUTTON : 0) - (lb ? ROLL_BUTTON : 0);
  const active = !!(pan[0] || pan[1] || rot[0] || rot[1] || rt || lt || rb || lb);
  return { active, input: { pan, rot, dist: rt - lt, roll } };
}
