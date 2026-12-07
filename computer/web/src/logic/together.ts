import { create } from "zustand";
import { matchingTrackUpload, projectForTrack, useCompose } from "./compose";
import type { DeviceStatus, StartPayload } from "./deviceProtocol";
import { clientIdFor, sendToArm, statusAge } from "./link";
import { type Arm, useStore } from "./store";

const ARMS = [1, 2] as const;
const MAX_CLOCK_ERROR = 0.005;
const MAX_RESUME_GAP = 0.010;
type Phase = "idle" | "starting" | "running" | "pausing" | "paused" | "resuming" | "aborting";
export const useTogether = create<{ phase: Phase }>(() => ({ phase: "idle" }));
const setPhase = (phase: Phase) => useTogether.setState({ phase });
const statusOf = (arm: Arm) => useStore.getState().armStatuses[arm] as DeviceStatus | null;
const toast = (message: string, bad = true) => useStore.getState().showToast(message, bad);
const nowSeconds = () => (performance.timeOrigin + performance.now()) / 1000;
const scheduled = (status: DeviceStatus | null) => status?.state === "HOLD" && status.start_at != null;
let settlingUntil = 0;
let watched = false;
let timedStart = false;
const starting = new Set<Arm>();

export function togetherBlocker(): string | null {
  const editor = useCompose.getState();
  const state = useStore.getState();
  const tracks = ARMS.map((arm) => projectForTrack(arm, editor));
  if (!tracks.every((track) => (track?.edges?.length ?? 0) > 0)) return "先编排两条轨道";
  if ((tracks[0]?.start_offset ?? 0) !== (tracks[1]?.start_offset ?? 0)) return "两台同时开始时，两条轨道的起始时间需要一致";
  for (const arm of ARMS) {
    const status = statusOf(arm);
    if (!status || statusAge(arm) > 500) return "机械臂 " + arm + " 未连接";
    if (status.owner !== clientIdFor(arm)) return "请先获取机械臂 " + arm + " 的控制权";
    if (status.state !== "HOLD" || scheduled(status)) return "机械臂 " + arm + " 需启用并停稳";
    const upload = editor.uploadedTracks[arm];
    const id = matchingTrackUpload(tracks[arm - 1], upload, arm);
    if (!id || status.traj_id !== id) return "请先给机械臂 " + arm + " 下发当前轨迹";
    if (!upload?.startQ || !state.armConfigs[arm] || status.q_cmd.length !== upload.startQ.length ||
      status.q_cmd.some((q, i) => Math.abs(q - upload.startQ![i]) > state.armConfigs[arm]!.start_tolerance)) {
      return "请先把机械臂 " + arm + " 移到轨迹起点";
    }
  }
  return null;
}

async function clockOffset(arm: Arm): Promise<number | null> {
  let best: { offset: number; error: number } | null = null;
  for (let ping = 0; ping < 3; ping++) {
    const start = nowSeconds();
    const result = await sendToArm(arm, "clock");
    const end = nowSeconds();
    const time = result.data?.time;
    if (!result.ok || typeof time !== "number" || !Number.isFinite(time)) return null;
    const error = (end - start) / 2;
    if (!best || error < best.error) best = { error, offset: time - (end + start) / 2 };
  }
  return best && best.error <= MAX_CLOCK_ERROR ? best.offset : null;
}

export async function startTogether(): Promise<void> {
  if (useTogether.getState().phase !== "idle") return;
  const why = togetherBlocker();
  if (why) return toast(why);
  const timed = ARMS.every((arm) => "start_at" in statusOf(arm)!);
  // Legacy first-generation links can start in parallel only in this local simulation.
  if (!timed && !ARMS.every((arm) => statusOf(arm)?.is_sim)) return toast("当前主控板没有提供同步启动接口");
  setPhase("starting");
  try {
    const offsets = timed ? await Promise.all(ARMS.map(clockOffset)) : [0, 0];
    if (offsets.some((offset) => offset === null)) return toast("双臂对时未通过，请重试");
    const changed = togetherBlocker();
    if (changed) return toast(changed);
    settlingUntil = performance.now() + 1250;
    watched = false;
    const at = nowSeconds() + 0.5;
    timedStart = timed;
    for (const arm of ARMS) starting.add(arm);
    const results = await Promise.all(ARMS.map((arm, index) => {
      const payload: StartPayload = { start_at: at + offsets[index]! };
      return sendToArm(arm, "start", timed ? { ...payload } : undefined);
    }));
    const failed = results.find((result) => !result.ok);
    if (failed) {
      await Promise.all(ARMS.map((arm) => sendToArm(arm, timed && statusOf(arm)?.state !== "RUNNING" ? "abort" : "pause")));
      starting.clear();
      return toast(failed.message || "双臂启动失败，已请求停止");
    }
    setPhase("running");
    toast(timed ? "两台机械臂已对时启动" : "两台仿真机械臂已并行启动", false);
  } finally {
    if (useTogether.getState().phase === "starting") setPhase("idle");
  }
}

async function stopStartedArms(): Promise<boolean> {
  const moving = ARMS.filter((arm) => {
    const status = statusOf(arm);
    return status?.state === "RUNNING" || status?.state === "MOVING_TO_START" ||
      scheduled(status) || (status?.state === "HOLD" && starting.has(arm));
  });
  const result = await Promise.all(moving.map((arm) => {
    const status = statusOf(arm);
    const waiting = status?.state === "HOLD" && (scheduled(status) || (timedStart && starting.has(arm)));
    return sendToArm(arm, waiting ? "abort" : "pause");
  }));
  starting.clear();
  const failed = result.find((reply) => !reply.ok);
  if (failed) toast(failed.message || "有一台机械臂未确认暂停");
  return !failed;
}

export async function pauseTogether(): Promise<void> {
  if (useTogether.getState().phase !== "running") return;
  setPhase("pausing");
  const stopped = await stopStartedArms();
  setPhase(stopped ? "paused" : "running");
}

export async function resumeTogether(): Promise<void> {
  if (useTogether.getState().phase !== "paused") return;
  const all = ARMS.map(statusOf);
  if (all.some((status, index) => !status || status.owner !== clientIdFor(ARMS[index]) ||
      status.state === "FAULT" || status.state === "DISABLED")) {
    return toast("请确认两台都在线、已启用且持有控制权");
  }
  const paused = ARMS.filter((arm) => statusOf(arm)?.state === "PAUSED");
  if (!paused.length) return toast("没有可继续的轨迹");
  if (paused.length === 2 && Math.abs((all[0]?.traj_time ?? 0) - (all[1]?.traj_time ?? 0)) > MAX_RESUME_GAP) {
    return toast("两台进度相差超过 10 毫秒，请中止后从起点重来");
  }
  setPhase("resuming");
  settlingUntil = performance.now() + 1000;
  const results = await Promise.all(paused.map((arm) => sendToArm(arm, "resume")));
  if (results.some((result) => !result.ok)) {
    const stopped = await stopStartedArms();
    toast("两台继续未完全成功");
    return setPhase(stopped ? "paused" : "running");
  }
  setPhase("running");
}

export async function abortTogether(): Promise<void> {
  if (useTogether.getState().phase !== "paused") return;
  setPhase("aborting");
  const results = await Promise.all(ARMS.filter((arm) => {
    const status = statusOf(arm);
    return status?.state === "PAUSED" || scheduled(status);
  }).map((arm) => sendToArm(arm, "abort")));
  const failed = results.find((result) => !result.ok);
  if (failed) toast(failed.message || "联动中止失败");
  setPhase(failed ? "paused" : "idle");
}

useStore.subscribe((s, previous) => {
  if (s.armStatuses === previous.armStatuses) return;
  for (const arm of ARMS) {
    const status = statusOf(arm);
    if (status?.state === "RUNNING" || status?.state === "PAUSED") starting.delete(arm);
  }
  if (useTogether.getState().phase !== "running") return;
  const all = ARMS.map(statusOf);
  const broken = all.some((status, index) =>
    !status || status.owner !== clientIdFor(ARMS[index]) || ["FAULT", "DISABLED", "DISCONNECTED"].includes(status.state));
  const moving = all.some((status) => status?.state === "RUNNING" || scheduled(status));
  if (moving) watched = true;
  const settled = performance.now() >= settlingUntil;
  if (broken || (settled && moving && all.some((status) => status?.state === "PAUSED"))) {
    toast("一台机械臂已停止或断开，正在联动暂停");
    void pauseTogether();
  } else if (settled && !moving && (watched || all.every((status) => status?.state === "HOLD"))) {
    starting.clear();
    setPhase(all.some((status) => status?.state === "PAUSED") ? "paused" : "idle");
  }
});
