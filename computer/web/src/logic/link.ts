// Each simulation has its own status and management commands. Only the selected link sends teleop.
import type { CommandResult, CommandType, RobotStatus, TeleopCmd } from "../contracts";
import { syncIfStale } from "./local";
import { type Arm, type ArmConnection, useStore, ZERO_INPUT } from "./store";
import { boardName } from "./board";

const STATUS_TIMEOUT = 1000;
const RECONNECT_DELAY = 1000;
const REPLY_TIMEOUT = 5000;

interface Link {
  address: string;
  control: WebSocket | null;
  teleop: WebSocket | null;
  lastStatus: number;
  id: number;
  seq: number;
  retry?: ReturnType<typeof setTimeout>;
  pending: Map<string, (r: CommandResult) => void>;
}

const links: Partial<Record<Arm, Link>> = {};
let linkId = 0;
const primaryClientId = useStore.getState().clientId;
export const clientIdFor = (arm: Arm) => arm === 2 ? primaryClientId + "-sim2" : primaryClientId;
const active = () => links[useStore.getState().arm];
const clientQuery = (arm: Arm) => "client_id=" + encodeURIComponent(clientIdFor(arm));

export function startLink(host: string, port: number, secondary?: number | null): void {
  const dualSim = host === "127.0.0.1" && !!secondary && secondary !== port;
  const arms: Arm[] = dualSim ? [1, 2] : [1];
  useStore.getState().set({ dualSim });
  for (const arm of arms) {
    const address = host + ":" + (arm === 1 ? port : secondary);
    const link: Link = { address, control: null, teleop: null, lastStatus: 0, id: 0, seq: 0, pending: new Map() };
    links[arm] = link;
    connect(arm, link);
  }
  setInterval(() => {
    for (const arm of arms) {
      const link = links[arm]!;
      if (link.lastStatus && statusAge(arm) > STATUS_TIMEOUT) drop(arm, link);
    }
  }, 250);
}

export function reconnect(arm: Arm): void {
  const link = links[arm];
  if (link) drop(arm, link, 0);
}

export function disconnectSimArm(arm: Arm): void {
  const link = links[arm];
  if (link && useStore.getState().dualSim) drop(arm, link, null);
}

function connectionState(arm: Arm, link: Link, state: ArmConnection["state"]) {
  const connections = useStore.getState().armConnections;
  if (connections[arm]?.state === state) return connections;
  return { ...connections, [arm]: { address: link.address, state } };
}

export function currentLink(arm = useStore.getState().arm): number {
  const link = links[arm];
  return link?.control?.readyState === WebSocket.OPEN ? link.id : 0;
}

export function statusAge(arm = useStore.getState().arm): number {
  const last = links[arm]?.lastStatus;
  return last && currentLink(arm) ? Date.now() - last : Infinity;
}

function connect(arm: Arm, link: Link): void {
  const ws = new WebSocket("ws://" + link.address + "/ws/control?" + clientQuery(arm));
  link.control = ws;
  link.id = ++linkId;
  const st = useStore.getState();
  const armConnections = connectionState(arm, link, "connecting");
  st.set(st.arm === arm ? { armConnections, conn: "connecting" } : { armConnections });
  ws.onmessage = (ev) => {
    if (link.control !== ws) return;
    const msg = JSON.parse(ev.data as string);
    if ("request_id" in msg) {
      link.pending.get(msg.request_id)?.(msg as CommandResult);
      link.pending.delete(msg.request_id);
      return;
    }
    const st = useStore.getState();
    if (st.dualSim && msg.is_sim !== true) { drop(arm, link); return; }
    link.lastStatus = Date.now();
    const status = msg as RobotStatus;
    const armStatuses = { ...st.armStatuses, [arm]: status };
    const armConnections = connectionState(arm, link, "online");
    if (st.arm !== arm) { st.set({ armStatuses, armConnections }); return; }
    openTeleop(arm, link);
    st.set({ armStatuses, armConnections, status, conn: "online" });
    syncIfStale();
  };
  ws.onclose = () => { if (link.control === ws) drop(arm, link); };
}

function openTeleop(arm: Arm, link: Link): void {
  if (link.teleop) return;
  const ws = new WebSocket("ws://" + link.address + "/ws/teleop?" + clientQuery(arm));
  link.teleop = ws;
  link.seq = 0;
  ws.onclose = () => { if (link.teleop === ws) link.teleop = null; };
}

function closeTeleop(link: Link): void {
  const socket = link.teleop;
  link.teleop = null;
  socket?.close();
}

function drop(arm: Arm, link: Link, delay: number | null = RECONNECT_DELAY): void {
  const c = link.control;
  link.control = null;
  link.lastStatus = 0;
  closeTeleop(link);
  c?.close();
  for (const done of link.pending.values()) done({ request_id: "", ok: false, message: `和${boardName()}的连接断了` });
  link.pending.clear();
  const st = useStore.getState();
  const armStatuses = { ...st.armStatuses, [arm]: null };
  const conn = delay === null ? "disconnected" : "offline";
  const armConnections = connectionState(arm, link, conn);
  st.set(st.arm === arm ? { armStatuses, armConnections, conn } : { armStatuses, armConnections });
  clearTimeout(link.retry);
  if (delay !== null) link.retry = setTimeout(() => connect(arm, link), delay);
}

export function switchSimArm(arm: Arm): boolean {
  const st = useStore.getState();
  const previous = active(), next = links[arm];
  const status = st.armStatuses[arm];
  if (!st.dualSim || arm === st.arm || !next || !status?.is_sim || statusAge(arm) > 500) return false;
  if (previous?.pending.size || st.changingMotionMode) {
    st.showToast("等当前指令返回后再切换机械臂");
    return false;
  }
  if (previous) {
    sendTeleop({ deadman: false, mode: st.mode === "target" ? "target_lock" : "cartesian", frame: st.frame,
      target_pos: st.mode === "target" ? st.target : null, axes: [0, 0, 0, 0, 0, 0], speed_scale: 1 });
    closeTeleop(previous);
  }
  const cachedConfig = st.armConfigs[arm];
  const robotConfig = cachedConfig?.version === status.robot_config_version ? cachedConfig : null;
  st.set({ arm, clientId: clientIdFor(arm), status, conn: "online", source: null, screenHeld: null, input: ZERO_INPUT,
    target: null, overlay: null, cameras: [], keyposes: [], cachedConfigVersion: null, robotConfig });
  openTeleop(arm, next);
  return true;
}

/** Send one command and wait for its reply. Never throws. */
export function send(type: CommandType, payload?: Record<string, unknown>, request_id: string = crypto.randomUUID()): Promise<CommandResult> {
  return sendToArm(useStore.getState().arm, type, payload, request_id);
}

export function sendToArm(arm: Arm, type: CommandType | "clock" | "gripper_close",
  payload?: Record<string, unknown>, request_id: string = crypto.randomUUID()): Promise<CommandResult> {
  const link = links[arm];
  const ws = link?.control;
  if (!link || !ws || ws.readyState !== WebSocket.OPEN || useStore.getState().armConnections[arm]?.state !== "online") {
    return Promise.resolve({ request_id, ok: false, message: `没有连上${boardName()}` });
  }
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      link.pending.delete(request_id);
      resolve({ request_id, ok: false, message: `${boardName()}没有回复` });
    }, REPLY_TIMEOUT);
    link.pending.set(request_id, (r) => {
      clearTimeout(timer);
      resolve({ ...r, request_id });
    });
    try {
      ws.send(JSON.stringify(payload === undefined ? { request_id, type } : { request_id, type, payload }));
    } catch {
      clearTimeout(timer);
      link.pending.delete(request_id);
      resolve({ request_id, ok: false, message: "发送时连接已断开" });
    }
  });
}

/** Send a command and show a toast when it fails. Returns the reply. */
export async function run(type: CommandType, payload?: Record<string, unknown>, request_id: string = crypto.randomUUID()): Promise<CommandResult> {
  const r = await send(type, payload, request_id);
  if (!r.ok) useStore.getState().showToast(r.message || `${type} 失败（${r.error_code ?? "未知原因"}）`);
  return r;
}

export async function runArmCommand(arm: Arm, type: "acquire_control" | "release_control" | "enable" | "disable" | "pause"): Promise<void> {
  const result = await sendToArm(arm, type, undefined, crypto.randomUUID());
  if (!result.ok) {
    const st = useStore.getState();
    const detail = result.message || result.error_code || "操作失败";
    st.showToast(st.dualSim ? "机械臂 " + arm + "：" + detail : detail);
  }
}

export function sendTeleop(cmd: Omit<TeleopCmd, "seq">): void {
  const link = active();
  const ws = link?.teleop;
  if (!link || !ws || ws.readyState !== WebSocket.OPEN) return;
  ws.send(JSON.stringify({ seq: ++link.seq, ...cmd }));
}
