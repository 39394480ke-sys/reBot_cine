import type { PlanResult, Project, RobotStatus, Trajectory } from "../contracts";
import { useCompose, validPlan } from "./compose";
import type { DeviceStatus, GripperKey } from "./deviceProtocol";
import { clientIdFor, sendToArm } from "./link";
import { setLiveOpening, useGrippers } from "./gripperData";
import { type Arm, useStore } from "./store";

export function gripperMode(arm: Arm, status: RobotStatus | null): "sim" | "hardware" | null {
  if ((status as DeviceStatus | null)?.gripper_available) return "hardware";
  return arm === 1 && status?.is_sim ? "sim" : null;
}

export function canMoveGripper(arm: Arm, status: RobotStatus | null): boolean {
  const mode = gripperMode(arm, status);
  return mode === "sim" ? !!status && ["DISABLED", "HOLD", "TELEOP"].includes(status.state)
    : mode === "hardware" && status?.state === "HOLD" && status.owner === clientIdFor(arm)
      && !(status as DeviceStatus)?.gripper_busy;
}

export async function moveGripper(arm: Arm, opening: number): Promise<void> {
  const state = useStore.getState();
  const status = state.armStatuses[arm];
  if (state.arm !== arm || !canMoveGripper(arm, status)) return;
  if (gripperMode(arm, status) === "sim") return setLiveOpening(arm, opening);
  const reply = await sendToArm(arm, "gripper_close", { closure: 1 - opening / 100 });
  if (!reply.ok) state.showToast(reply.message || "夹爪指令未执行");
  else setLiveOpening(arm, opening);
}

export function gripperKeys(project: Project, arm: Arm, plan: PlanResult): GripperKey[] {
  const values = useGrippers.getState().projects[project.id]?.[arm];
  const trajectory = plan.trajectory;
  if (!values || !trajectory) return [];
  const keys: GripperKey[] = [];
  for (const { node_id, time } of plan.node_times ?? []) {
    const opening = values[node_id];
    if (opening === undefined) continue;
    const closure = 1 - opening / 100;
    const dwell = trajectory.sections?.find((s) =>
      s.kind === "dwell" && s.start_node === node_id && s.end_node === node_id);
    const last = keys.at(-1);
    if (dwell && last && time > last.time) keys.push({ time, closure: last.closure });
    const at = dwell ? dwell.end_index * trajectory.dt : time;
    if (keys.at(-1)?.time === at) keys.pop();
    keys.push({ time: at, closure });
  }
  return keys;
}

function openingAt(keys: readonly GripperKey[], time: number): number | undefined {
  if (!keys.length || time < keys[0].time) return undefined;
  const index = keys.findIndex((key) => key.time > time);
  if (index < 0) return (1 - keys[keys.length - 1].closure) * 100;
  const left = keys[index - 1], right = keys[index];
  const fraction = (time - left.time) / (right.time - left.time);
  return 100 * (1 - left.closure - (right.closure - left.closure) * fraction);
}

const sent: Partial<Record<Arm, { id: string; keys: GripperKey[] }>> = {};
export function rememberGripperTrack(arm: Arm, trajectory: Trajectory, keys: GripperKey[]): void {
  sent[arm] = { id: trajectory.id, keys };
}

export function visualOpening(arm: Arm, includeEditor = true): number {
  const status = useStore.getState().armStatuses[arm] as DeviceStatus | null;
  const track = sent[arm];
  const live = useGrippers.getState().live[arm];
  if (status?.gripper_available) return status.gripper_closure == null ? live : 100 * (1 - status.gripper_closure);
  if (track && status?.traj_id === track.id && status.traj_time != null && ["RUNNING", "PAUSED"].includes(status.state)) {
    return openingAt(track.keys, status.traj_time) ?? live;
  }
  const editor = useCompose.getState(), plan = validPlan(editor);
  if (includeEditor && editor.editArm === arm && editor.project && plan && editor.playhead != null) {
    return openingAt(gripperKeys(editor.project, arm, plan), editor.playhead - (editor.project.start_offset ?? 0)) ?? live;
  }
  return live;
}

useStore.subscribe((state, previous) => {
  for (const arm of [1, 2] as const) {
    const before = previous.armStatuses[arm], after = state.armStatuses[arm], track = sent[arm];
    if (before?.state !== "RUNNING" || after?.state !== "HOLD" || !track || before.traj_id !== track.id) continue;
    const opening = openingAt(track.keys, after.traj_time ?? before.traj_time ?? 0);
    if (opening !== undefined) setLiveOpening(arm, opening);
  }
});
