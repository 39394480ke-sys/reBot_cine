// Which arm the page shows (dual-arm design, 四). Switching only changes the page: no command
// to either board, except letting go of teleop on the arm switched away from. Control stays where it
// is: an arm holding stays holding, and this page keeps its control of it.

import type { ArmEntry, TeleopCmd } from "../contracts";
import { setBoard } from "./board";
import { isDirty, openProject, save, schedulePlan, useCompose } from "./compose";
import { loadCache } from "./local";
import { sendTeleopTo, showLink } from "./link";
import { abortTracking } from "./track";
import { type ArmId, useStore, zeroInput } from "./store";

const KEY = "arm"; // sessionStorage: a reload keeps the arm shown

/** The arm to show first: the one shown before a reload of this tab, else the first in the list. */
export function firstArm(arms: ArmEntry[]): ArmEntry {
  const kept = sessionStorage.getItem(KEY);
  return arms.find((a) => a.id === kept) ?? arms[0];
}

let switching = false;

export async function switchArm(next: ArmId): Promise<void> {
  const s = useStore.getState();
  const entry = s.arms.find((a) => a.id === next);
  if (!entry || next === s.arm || switching) return;
  switching = true;
  try {
    // An edit of the open project is saved under the arm it was made on.
    const compose = useCompose.getState();
    if (compose.project && isDirty(compose) && !compose.dragStart && !(await save())) {
      s.showToast("当前工程还没保存好，先不切换");
      return;
    }
    const old = s.arm;
    // Like letting go of the sticks: deadman false to the arm switched away from. Tracking ends too.
    abortTracking(); // its final zero commands would go to the arm switched to
    const n = s.robotConfig?.joint_names.length ?? 0;
    sendTeleopTo(old, {
      deadman: false, mode: s.mode === "joint" ? "joint" : s.mode === "target" ? "target_lock" : "cartesian",
      frame: s.frame, target_pos: s.mode === "target" ? s.target : null,
      axes: (s.mode === "joint" ? Array(n).fill(0) : [0, 0, 0, 0, 0, 0]) as TeleopCmd["axes"], speed_scale: s.speed / 100,
    });
    sessionStorage.setItem(KEY, next);
    setBoard(entry.board);
    // The target-lock point is in the other arm's base frame.
    s.set({ arm: next, cacheArm: null, input: zeroInput(n), source: null, screenHeld: null, target: null, camMenu: false });
    showLink(next);
    try {
      await loadCache();
    } catch {
      s.showToast(`读不到 ${entry.name} 臂的本地缓存，连上后会自动同步`);
    }
    // The open project: planned again with this arm's config, or closed when its joint count differs.
    const p = useCompose.getState().project;
    const joints = useStore.getState().robotConfig?.joint_names.length;
    if (p && joints && (p.tracks[next]?.nodes ?? []).some((node) => node.q.length !== joints)) {
      openProject(null);
      s.showToast(`工程「${p.name}」是别的机型的，${entry.name} 臂打不开，已关闭`);
    } else if (p) {
      schedulePlan();
    }
  } finally {
    switching = false;
  }
}
