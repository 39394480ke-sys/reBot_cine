// Keyboard teleop (user doc, 遥控 键盘), in the same terms as the on-screen controls:
//   W / S = translation disc up / down, A / D = left / right, Q / E = forward / back slider.
// A held key is the stick pushed all the way; speed comes from the overall speed only.
// Several keys add up as vectors; the disc part is scaled to length 1 like a full stick, so a
// diagonal is not faster. The remote section must have keyboard focus.
// Losing focus counts as releasing every key, key repeat is ignored, and typing in a
// field or pressing with ⌘ / Ctrl / Alt does not move the arm.

import type { Input } from "./store";

const KEYS = new Set(["w", "a", "s", "d", "q", "e"]);
const held = new Set<string>();

function typing(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
}

const keyOf = (e: KeyboardEvent) => e.key.toLowerCase();

function onDown(e: KeyboardEvent): void {
  const k = keyOf(e);
  if (!(e.target instanceof HTMLElement) || !e.target.closest("[data-teleop-keyboard]")) return;
  if (!KEYS.has(k) || e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
  e.preventDefault();
  if (e.repeat) return; // auto-repeat while held: nothing new
  held.add(k);
}

function onUp(e: KeyboardEvent): void {
  held.delete(keyOf(e));
}

const releaseAll = () => held.clear();

export function startKeyboard(): void {
  addEventListener("keydown", onDown);
  addEventListener("keyup", onUp);
  addEventListener("blur", releaseAll); // switched to another window or app
  addEventListener("focusout", releaseAll);
  addEventListener("pointerdown", releaseAll, true);
  document.addEventListener("visibilitychange", () => { if (document.hidden) releaseAll(); });
}

export interface KeyRead {
  active: boolean;
  input: Partial<Input>;
}

export function readKeys(): KeyRead {
  const k = (c: string) => (held.has(c) ? 1 : 0);
  let x = k("d") - k("a");
  let y = k("w") - k("s");
  const m = Math.hypot(x, y);
  if (m > 1) {
    x /= m;
    y /= m;
  }
  const dist = k("q") - k("e");
  return { active: !!(x || y || dist), input: { pan: [x, y], dist } };
}
