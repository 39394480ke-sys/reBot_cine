// Both arms run their tracks together (dual-arm design, 六): a timed start on each board's clock,
// pause / resume / abort sent to both, and "one stops, both stop" while they run together.

import { create } from "zustand";
import { planTrajId, useCompose } from "./compose";
import { measureClock, nowSeconds, onArmStatus, sendTo, statusOf } from "./link";
import { type ArmId, useStore } from "./store";

const START_AHEAD = 0.5; // s, the start is this far after the click's clock measurement
const MAX_CLOCK_ERROR = 0.005; // s, a board's clock offset must be known to this
const MAX_RESUME_GAP = 0.01; // s, the two trajectory times may differ this much at a resume

interface Together {
  active: boolean; // a synced run is on: pause, resume and abort act on both arms
  busy: boolean; // a command to both is on its way
}
export const useTogether = create<Together>(() => ({ active: false, busy: false }));
const put = (s: Partial<Together>) => useTogether.setState(s);

let arms: ArmId[] = []; // the arms of the synced run
let startedAt = 0; // page clock of the planned start: before it, HOLD is still waiting
let stopping = false; // the others are already being paused
let quietUntil = 0; // page clock: until then a paused arm next to a running one is a resume or start on its way
const QUIET = 1.0; // s

const toast = (m: string, error = true) => useStore.getState().showToast(m, error);
const name = (a: ArmId) => useStore.getState().arms.find((x) => x.id === a)?.name ?? a.toUpperCase();

/** Why "两台同时开始" cannot be clicked now; null when it can. */
export function startBlocker(): string | null {
  const st = useStore.getState();
  const ids = st.arms.map((a) => a.id);
  if (ids.length < 2) return "只有一台臂";
  const p = useCompose.getState().project;
  if (!p) return "没有打开工程";
  for (const a of ids) {
    const s = statusOf(a);
    if (!p.tracks[a]) return `这个工程没有 ${name(a)} 臂的轨`;
    if (!s) return `${name(a)} 臂没有连上`;
    if (s.owner !== st.clientId) return `本页面没有 ${name(a)} 臂的控制权`;
    if (s.state !== "HOLD") return `${name(a)} 臂不在保持状态`;
    const id = planTrajId(a);
    if (!id || s.traj_id !== id) return `${name(a)} 臂还没下发这一版轨迹（切到 ${name(a)} 臂下发）`;
  }
  return null;
}

/** Start both arms at the same moment. Each must already be at its start. */
export async function startTogether(): Promise<void> {
  const why = startBlocker();
  if (why) return toast(why);
  const ids = useStore.getState().arms.map((a) => a.id);
  put({ busy: true });
  try {
    const clocks = await Promise.all(ids.map(measureClock));
    for (const [i, c] of clocks.entries()) {
      if (!c) return toast(`${name(ids[i])} 臂没有回复对时`);
      if (c.error > MAX_CLOCK_ERROR) return toast(`${name(ids[i])} 臂对时误差 ${(c.error * 1000).toFixed(1)} ms，超过 5 ms，再试一次`);
    }
    const at = nowSeconds() + START_AHEAD;
    const replies = await Promise.all(ids.map((a, i) => sendTo(a, "start", { start_at: at + clocks[i]!.offset })));
    const bad = replies.findIndex((r) => !r.ok);
    if (bad >= 0) {
      // the ones that accepted are waiting: cancel them
      await Promise.all(ids.filter((_, i) => replies[i].ok).map((a) => sendTo(a, "abort")));
      return toast(`${name(ids[bad])} 臂：${replies[bad].message || replies[bad].error_code || "拒绝开始"}`);
    }
    arms = ids;
    startedAt = at;
    quietUntil = at + QUIET;
    stopping = false;
    put({ active: true });
    toast(`两台在 ${START_AHEAD} 秒后同时开始（对时误差 ${Math.max(...clocks.map((c) => c!.error * 1000)).toFixed(1)} ms 内）`, false);
  } finally {
    put({ busy: false });
  }
}

/** Pause every arm of the synced run that is running. */
export async function pauseTogether(): Promise<void> {
  stopping = true; // the first one paused is not "one stopped"
  const replies = await Promise.all(arms.filter((a) => statusOf(a)?.state === "RUNNING").map((a) => sendTo(a, "pause")));
  const bad = replies.find((r) => !r.ok);
  if (bad) toast(bad.message || "暂停失败");
}

/** Resume the paused arms, only when their trajectory times agree. An arm that already finished stays. */
export async function resumeTogether(): Promise<void> {
  const st = arms.map((a) => statusOf(a));
  if (st.some((s) => !s)) return toast("有一台臂没有连上，不能继续，请中止");
  if (st.some((s) => s!.state === "FAULT")) return toast("有一台臂故障，不能继续，先确认故障再中止");
  const paused = arms.filter((_, i) => st[i]!.state === "PAUSED");
  if (!paused.length) return;
  const times = paused.map((a) => statusOf(a)!.traj_time ?? 0);
  const gap = Math.max(...times) - Math.min(...times);
  if (gap > MAX_RESUME_GAP) return toast(`两台的轨迹时间差 ${(gap * 1000).toFixed(0)} ms，超过 10 ms，不能一起继续，请中止重来`);
  put({ busy: true });
  try {
    stopping = false;
    quietUntil = nowSeconds() + QUIET;
    const replies = await Promise.all(paused.map((a) => sendTo(a, "resume")));
    const bad = replies.findIndex((r) => !r.ok);
    if (bad >= 0) {
      stopping = true;
      await Promise.all(paused.filter((_, i) => replies[i].ok).map((a) => sendTo(a, "pause")));
      toast(`${name(paused[bad])} 臂：${replies[bad].message || "不能继续"}`);
    }
  } finally {
    put({ busy: false });
  }
}

/** Abort every paused arm of the synced run (and a start still waiting). */
export async function abortTogether(): Promise<void> {
  const replies = await Promise.all(arms.filter((a) => {
    const s = statusOf(a);
    return s?.state === "PAUSED" || (s?.state === "HOLD" && s.start_at != null);
  }).map((a) => sendTo(a, "abort")));
  const bad = replies.find((r) => !r.ok);
  if (bad) toast(bad.message || "中止失败");
}

// The watchdog: one arm stops (paused, fault, offline), the others are paused at once.
onArmStatus(() => {
  if (!useTogether.getState().active) return;
  const st = arms.map((a) => statusOf(a));
  const moving = (s: (typeof st)[number]) => s?.state === "RUNNING" || s?.state === "PAUSED" || (s?.state === "HOLD" && s.start_at != null);
  if (nowSeconds() > startedAt + 1 && !st.some(moving)) {
    arms = [];
    return put({ active: false }); // both finished or aborted
  }
  const broken = arms.filter((_, i) => !st[i] || st[i]!.state === "FAULT");
  const stopped = arms.filter((_, i) => !st[i] || st[i]!.state === "PAUSED" || st[i]!.state === "FAULT");
  const running = arms.filter((_, i) => st[i]?.state === "RUNNING" || (st[i]?.state === "HOLD" && st[i]!.start_at != null));
  if (!stopped.length || !running.length) {
    if (!stopped.length && nowSeconds() >= quietUntil) stopping = false;
    return;
  }
  if (stopping || (!broken.length && nowSeconds() < quietUntil)) return;
  stopping = true;
  for (const a of running) void sendTo(a, statusOf(a)?.state === "HOLD" ? "abort" : "pause");
  toast(`${stopped.map(name).join("、")} 臂停了，另一台也已暂停`);
});
