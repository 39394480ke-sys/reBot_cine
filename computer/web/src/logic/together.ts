import { create } from "zustand";
import type { PlanResult, Project } from "../contracts";
import { matchingTrackUpload, projectForTrack, rememberTrackUpload, useCompose } from "./compose";
import type { DeviceStatus, StartPayload } from "./deviceProtocol";
import { gripperKeys, rememberGripperTrack } from "./gripper";
import { useGrippers } from "./gripperData";
import { clientIdFor, currentLink, sendToArm, statusAge } from "./link";
import { planProject } from "./local";
import { type Arm, useStore } from "./store";

const ARMS = [1, 2] as const;
const MAX_CLOCK_ERROR = 0.005;
const MAX_RESUME_GAP = 0.010;
type Phase = "idle" | "starting" | "running" | "pausing" | "paused" | "resuming" | "aborting";
export const useTogether = create<{ phase: Phase; preparation: string | null }>(() => ({ phase: "idle", preparation: null }));
const setPhase = (phase: Phase) => useTogether.setState({ phase });
const statusOf = (arm: Arm) => useStore.getState().armStatuses[arm] as DeviceStatus | null;
const toast = (message: string, bad = true) => useStore.getState().showToast(message, bad);
const nowSeconds = () => (performance.timeOrigin + performance.now()) / 1000;
const scheduled = (status: DeviceStatus | null) => status?.state === "HOLD" && status.start_at != null;
let settlingUntil = 0;
let watched = false;
let timedStart = false;
const starting = new Set<Arm>();

function atTrackStart(arm: Arm, status: DeviceStatus, start: number[] | undefined): boolean {
  const config = useStore.getState().armConfigs[arm];
  return !!start && !!config && status.q_cmd.length === start.length &&
    status.q_cmd.every((q, index) => Math.abs(q - start[index]) <= config.start_tolerance);
}

export function togetherBlocker(prepareSimulation = false): string | null {
  const editor = useCompose.getState();
  const state = useStore.getState();
  const tracks = ARMS.map((arm) => projectForTrack(arm, editor));
  if (!tracks.every((track) => (track?.edges?.length ?? 0) > 0)) return "先编排两条轨道";
  if ((tracks[0]?.start_offset ?? 0) !== (tracks[1]?.start_offset ?? 0)) return "两台同时开始时，两条轨道的起始时间需要一致";
  for (const arm of ARMS) {
    const status = statusOf(arm);
    if (!status || statusAge(arm) > 500) return "机械臂 " + arm + " 未连接";
    if (prepareSimulation) {
      if (!state.dualSim || !status.is_sim) return "两台机械臂都需连接本机仿真";
      if (status.owner && status.owner !== clientIdFor(arm)) return "机械臂 " + arm + " 的控制权在另一页面";
      if ((status.state !== "HOLD" && status.state !== "DISABLED") || scheduled(status)) return "机械臂 " + arm + " 需先停止";
      if (!state.armConfigs[arm]) return "正在读取机械臂 " + arm + " 的配置";
      const camera = tracks[arm - 1]?.camera;
      if (camera?.name !== status.camera.name || camera?.version !== status.camera.version) {
        return "机械臂 " + arm + " 的挂载相机与工程不一致";
      }
      continue;
    }
    if (status.owner !== clientIdFor(arm)) return "请先获取机械臂 " + arm + " 的控制权";
    if (status.state !== "HOLD" || scheduled(status)) return "机械臂 " + arm + " 需启用并停稳";
    const upload = editor.uploadedTracks[arm];
    const id = matchingTrackUpload(tracks[arm - 1], upload, arm);
    if (!id || status.traj_id !== id) return "请先给机械臂 " + arm + " 下发当前轨迹";
    if (!atTrackStart(arm, status, upload?.startQ)) {
      return "请先把机械臂 " + arm + " 移到轨迹起点";
    }
  }
  return null;
}

export async function uploadPlannedTrack(arm: Arm, track: Project, plan: PlanResult) {
  const trajectory = plan.trajectory;
  if (!trajectory) throw new Error("当前轨迹尚未通过规划");
  const keys = gripperKeys(track, arm, plan);
  const payload = statusOf(arm)?.gripper_available && keys.length ? { ...trajectory, gripper: keys } : { ...trajectory };
  const reply = await sendToArm(arm, "upload", payload);
  if (reply.ok) {
    rememberTrackUpload(arm, track, trajectory.id, trajectory.q[0]);
    rememberGripperTrack(arm, trajectory, keys);
  }
  return reply;
}

let preparing: AbortController | null = null;

export function cancelTogetherPreparation(): void {
  if (!preparing || preparing.signal.aborted) return;
  preparing.abort();
  useTogether.setState({ preparation: "正在取消双臂准备…" });
}

async function waitForStatus(check: () => boolean, failure: string, timeout = 5000): Promise<void> {
  const until = performance.now() + timeout;
  while (!check()) {
    if (performance.now() >= until) throw new Error(failure);
    await new Promise<void>((resolve) => window.setTimeout(resolve, 50));
  }
}

async function prepareTogetherInSimulation(): Promise<void> {
  const editor = useCompose.getState();
  const project = projectForTrack(1, editor);
  const second = projectForTrack(2, editor);
  if (!project || !second) throw new Error("先编排两条轨道");
  const tracks = { 1: project, 2: second };
  const gripper = useGrippers.getState().projects[project.id];
  const links = { 1: currentLink(1), 2: currentLink(2) };
  const controller = new AbortController();
  preparing = controller;
  let moving: Arm | null = null;
  const show = (preparation: string | null) => useTogether.setState({ preparation });
  const check = () => {
    if (controller.signal.aborted) throw new Error("已取消双臂准备");
    const now = useCompose.getState();
    if (now.rev !== editor.rev || now.project?.id !== project.id ||
        ARMS.some((arm) => projectForTrack(arm, now)?.start_offset !== tracks[arm].start_offset) ||
        useGrippers.getState().projects[project.id] !== gripper) {
      throw new Error("工程已改动，请重新开始");
    }
    for (const arm of ARMS) {
      const status = statusOf(arm);
      if (!status?.is_sim || !links[arm] || currentLink(arm) !== links[arm] || statusAge(arm) > 500) {
        throw new Error("机械臂 " + arm + " 的仿真已断开");
      }
      if (status.owner && status.owner !== clientIdFor(arm)) {
        throw new Error("机械臂 " + arm + " 的控制权在另一页面");
      }
      if (status.state === "FAULT") throw new Error("机械臂 " + arm + " 进入故障状态");
    }
  };
  const command = async (arm: Arm, type: "acquire_control" | "enable" | "move_to_joints", payload?: Record<string, unknown>) => {
    check();
    const result = await sendToArm(arm, type, payload);
    if (!result.ok) throw new Error("机械臂 " + arm + " · " + (result.message || "操作失败"));
  };

  try {
    show("正在检查两条轨迹…");
    const plans = await Promise.all(ARMS.map((arm) => planProject(project, arm)));
    check();
    const prepared = plans.map((plan, index) => {
      if (!plan?.ok || !plan.trajectory) {
        throw new Error("机械臂 " + ARMS[index] + " · " + (plan?.issues?.[0]?.message ?? "轨迹规划未通过"));
      }
      return { plan, trajectory: plan.trajectory };
    });
    for (const arm of ARMS) {
      check();
      const { plan, trajectory } = prepared[arm - 1];
      show("机械臂 " + arm + " 正在准备并下发轨迹…");
      if (statusOf(arm)?.owner !== clientIdFor(arm)) await command(arm, "acquire_control");
      await waitForStatus(() => {
        check();
        return statusOf(arm)?.owner === clientIdFor(arm);
      }, "机械臂 " + arm + " 未确认控制权");
      if (statusOf(arm)?.state === "DISABLED") await command(arm, "enable");
      await waitForStatus(() => {
        check();
        return statusOf(arm)?.state === "HOLD";
      }, "机械臂 " + arm + " 启用后未停稳");
      const reply = await uploadPlannedTrack(arm, tracks[arm], plan);
      if (!reply.ok) throw new Error("机械臂 " + arm + " · " + (reply.message || "下发轨迹失败"));
      await waitForStatus(() => {
        check();
        return statusOf(arm)?.traj_id === trajectory.id;
      }, "机械臂 " + arm + " 未收到当前轨迹");

      const start = trajectory.q[0];
      if (!atTrackStart(arm, statusOf(arm)!, start)) {
        show("机械臂 " + arm + " 正在前往轨迹起点…");
        moving = arm;
        await command(arm, "move_to_joints", { q: start });
        await waitForStatus(() => {
          check();
          const status = statusOf(arm)!;
          return status.state === "HOLD" && atTrackStart(arm, status, start);
        }, "机械臂 " + arm + " 未到达轨迹起点", 45000);
        moving = null;
      }
    }
    check();
  } catch (error) {
    if (moving && currentLink(moving) === links[moving] && statusOf(moving)?.is_sim &&
        statusOf(moving)?.owner === clientIdFor(moving)) await sendToArm(moving, "pause");
    throw error;
  } finally {
    preparing = null;
    show(null);
  }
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
  const sim = useStore.getState().dualSim && ARMS.every((arm) => statusOf(arm)?.is_sim === true);
  const why = togetherBlocker(sim);
  if (why) return toast(why);
  setPhase("starting");
  try {
    if (sim && togetherBlocker()) await prepareTogetherInSimulation();
    const pending = togetherBlocker();
    if (pending) return toast(pending);
    const timed = ARMS.every((arm) => "start_at" in statusOf(arm)!);
    // Legacy first-generation links can start in parallel only in this local simulation.
    if (!timed && !ARMS.every((arm) => statusOf(arm)?.is_sim)) return toast("当前主控板没有提供同步启动接口");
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
  } catch (error) {
    toast(error instanceof Error ? error.message : "双臂准备失败");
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
