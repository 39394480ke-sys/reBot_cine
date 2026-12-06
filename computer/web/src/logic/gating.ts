// What the page shows and which buttons work, from the Pi's status (data doc, section 五).
// A button only works in the states where the Pi accepts its command.

import type { CameraProfile, RobotState, RobotStatus } from "../contracts";
import type { Conn, Mode, Vec3 } from "./store";
import { boardName } from "./board";

export const NO_CAMERA = "none";

export const STATE_TEXT: Record<RobotState | "OFFLINE", [string, string]> = {
  OFFLINE: ["未连接", "var(--text-faint)"],
  DISCONNECTED: ["驱动未连接", "var(--warn)"],
  DISABLED: ["未使能", "#c3c8cd"],
  HOLD: ["保持", "var(--ok)"],
  TELEOP: ["遥控中", "var(--accent)"],
  GRAVITY_COMP: ["手推", "var(--warn)"],
  PARKING: ["回停放位中", "var(--warn)"],
  MOVING_TO_START: ["移到起点", "var(--warn)"],
  MOVING_TO_POSE: ["前往姿态", "var(--warn)"],
  CALIBRATING: ["负载校准中", "var(--warn)"],
  RUNNING: ["运行中", "var(--accent)"],
  PAUSED: ["暂停", "var(--warn)"],
  FAULT: ["故障", "var(--danger)"],
};

export const cameraLabel = (name: string) => (name === NO_CAMERA ? "无相机" : name);

export const isCalibrated = (cam: CameraProfile | undefined) =>
  !!cam && (cam.name === NO_CAMERA || !!cam.calibrated_at);

export interface Gates {
  online: boolean;
  state: RobotState | "OFFLINE";
  control: "mine" | "none" | "other";
  mine: boolean;
  enable: boolean;
  disable: boolean;
  gripper: boolean;
  gripperHint: string;
  disableHint: string;
  handOn: boolean; // gravity_comp_on
  handOff: boolean; // gravity_comp_off
  handNeedsCalib: boolean;
  setCamera: boolean;
  saveKeypose: boolean;
  gotoKeypose: boolean;
  gotoJoints: boolean;
  calibrate: boolean; // calibrate_payload
  upload: boolean;
  start: boolean;
  stop: string | null; // label of the stop button, when one applies
  ackFault: boolean;
  pause: boolean;
  resume: boolean;
  abort: boolean;
  teleop: boolean; // sticks are live
  lockMsg: string; // why the teleop area is locked, "" when it is not
}

export function gates(
  conn: Conn,
  status: RobotStatus | null,
  clientId: string,
  cameras: CameraProfile[],
  tab: "find" | "compose",
  mode: Mode,
  target: Vec3 | null,
): Gates {
  const online = conn === "online" && !!status;
  const state: Gates["state"] = online ? status!.state : "OFFLINE";
  const owner = online ? status!.owner ?? null : null;
  const control = owner === null ? "none" : owner === clientId ? "mine" : "other";
  const mine = online && control === "mine";
  const s = (...xs: RobotState[]) => mine && !status?.gripper_busy && (xs as string[]).includes(state);
  const calibrated = isCalibrated(cameras.find((c) => c.name === status?.camera.name));

  const lockMsg = !online
    ? conn === "offline" ? `未连接${boardName()} · 正在自动重连` : `正在连接${boardName()}…`
    : state === "DISCONNECTED" ? "电机驱动未连接"
    : control === "none" ? "未持有控制权 · 只能查看"
    : control === "other" ? "只读 · 另一个页面持有控制权"
    : state === "FAULT" ? "故障 · 确认故障后恢复"
    : state === "DISABLED" ? "未使能 · 先在顶部点使能"
    : status?.gripper_busy ? "正在发送夹爪指令，请稍候"
    : state === "GRAVITY_COMP" ? "手推中 · 遥控无效"
    : state === "PARKING" ? "回停放位中 · 遥控无效"
    : state === "MOVING_TO_START" ? "移到起点中 · 遥控无效"
    : state === "MOVING_TO_POSE" ? "前往姿态中 · 遥控无效"
    : state === "CALIBRATING" ? "负载校准中 · 遥控无效"
    : state === "RUNNING" || state === "PAUSED" ? "运镜执行中 · 遥控无效"
    : tab !== "find" ? "切回「找机位」才能遥控"
    : mode === "target" && !target ? "先在左侧设目标点"
    : "";

  return {
    online,
    state,
    control,
    mine,
    enable: s("DISABLED"),
    disable: s("HOLD"),
    gripper: s("HOLD") && !!status?.gripper_available,
    gripperHint: !online ? "连接机械臂后可控制夹爪"
      : !status?.gripper_available ? status?.is_sim ? "仿真没开夹爪（启动加 --sim-gripper）" : "未检测到支持的夹爪"
      : !mine ? "先获取控制权"
      : status?.gripper_busy ? "正在发送夹爪指令，请稍候"
      : state !== "HOLD" ? "使能并回到「保持」状态后可控制夹爪"
      : "手动控制夹爪，请观察实际开合情况",
    disableHint: state === "GRAVITY_COMP" ? "先关掉手推，回到保持再失能" : "只在「保持」时能失能",
    handOn: s("HOLD") && calibrated,
    handOff: s("GRAVITY_COMP"),
    handNeedsCalib: online && !calibrated && (state === "HOLD" || state === "DISABLED"),
    setCamera: s("DISABLED", "HOLD"),
    saveKeypose: s("HOLD", "GRAVITY_COMP"),
    gotoKeypose: s("HOLD"),
    gotoJoints: s("HOLD"),
    calibrate: s("HOLD"),
    upload: s("HOLD"),
    start: s("HOLD") && !!status?.traj_id,
    stop: !mine ? null
      : state === "PARKING" ? "停止回停放位"
      : state === "MOVING_TO_START" ? "停止移动"
      : state === "MOVING_TO_POSE" ? "停止前往"
      : state === "CALIBRATING" ? "停止校准"
      : null,
    ackFault: s("FAULT"),
    pause: s("RUNNING"),
    resume: s("PAUSED"),
    abort: s("PAUSED"),
    teleop: lockMsg === "" && s("HOLD", "TELEOP"),
    lockMsg,
  };
}
