// Connection to the Raspberry Pi: two WebSockets with the same client_id.
// - /ws/control: commands and replies, plus RobotStatus 50 times a second
// - /ws/teleop:  TeleopCmd only
// No separate heartbeat: no status for STATUS_TIMEOUT counts as disconnected. On disconnect
// both sockets are closed and the page reconnects every RECONNECT_DELAY with the same client_id.

import type { CommandResult, CommandType, RobotStatus, TeleopCmd } from "../contracts";
import { sync, syncIfStale } from "./local";
import { useStore } from "./store";
import { boardName } from "./board";

const STATUS_TIMEOUT = 1000; // ms
const RECONNECT_DELAY = 1000; // ms
const REPLY_TIMEOUT = 5000; // ms

let base = "";
let control: WebSocket | null = null;
let teleop: WebSocket | null = null;
let lastStatus = 0;
let dimensionMismatch = false;
let linkId = 0; // bumped for every new control socket: the sim camera binds to one connection
let seq = 0;
let retry: ReturnType<typeof setTimeout> | undefined;
const pending = new Map<string, (r: CommandResult) => void>();

export function startLink(host: string, port: number): void {
  base = `ws://${host}:${port}`;
  useStore.getState().set({ piAddress: `${host}:${port}` });
  setInterval(() => {
    if (useStore.getState().conn === "online" && Date.now() - lastStatus > STATUS_TIMEOUT) drop();
  }, 250);
  connect();
}

/** Close and connect again now (settings drawer "重新连接"). */
export function reconnect(): void {
  drop(0);
}

/** Which control connection is open now; 0 when none. A new connection gets a new number. */
export function currentLink(): number {
  return control && control.readyState === WebSocket.OPEN ? linkId : 0;
}

/** Milliseconds since the last RobotStatus on the current connection. */
export function statusAge(): number {
  return currentLink() && lastStatus ? Date.now() - lastStatus : Infinity;
}

function connect(): void {
  clearTimeout(retry);
  const id = encodeURIComponent(useStore.getState().clientId);
  const ws = new WebSocket(`${base}/ws/control?client_id=${id}`);
  control = ws;
  linkId += 1;
  lastStatus = 0;
  useStore.getState().set({ conn: "connecting" });
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data as string);
    if ("request_id" in msg) {
      pending.get(msg.request_id)?.(msg as CommandResult);
      pending.delete(msg.request_id);
      return;
    }
    lastStatus = Date.now();
    const st = useStore.getState();
    const n = st.robotConfig?.joint_names.length;
    if (n && (msg.q?.length !== n || msg.q_cmd?.length !== n)) {
      st.set({ status: null, conn: "online" });
      if (!dimensionMismatch) st.showToast("VERSION_MISMATCH：状态关节数与当前配置不一致");
      dimensionMismatch = true;
      void sync();
      return;
    }
    dimensionMismatch = false;
    st.set({ status: msg as RobotStatus, conn: "online" });
    syncIfStale();
  };
  ws.onopen = () => {
    const t = new WebSocket(`${base}/ws/teleop?client_id=${id}`);
    teleop = t;
    t.onopen = () => {
      seq = 0; // counted per teleop connection
    };
  };
  ws.onclose = () => {
    if (control === ws) drop();
  };
}

function drop(delay = RECONNECT_DELAY): void {
  const c = control;
  const t = teleop;
  control = teleop = null;
  c?.close();
  t?.close();
  for (const done of pending.values()) done({ request_id: "", ok: false, message: `和${boardName()}的连接断了` });
  pending.clear();
  useStore.getState().set({ conn: "offline" });
  clearTimeout(retry);
  retry = setTimeout(connect, delay);
}

/** Send one command and wait for its reply. Never throws. */
export function send(type: CommandType, payload?: Record<string, unknown>, request_id: string = crypto.randomUUID()): Promise<CommandResult> {
  const ws = control;
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    return Promise.resolve({ request_id, ok: false, message: `没有连上${boardName()}` });
  }
  return new Promise((resolve) => {
    const timer = setTimeout(() => {
      pending.delete(request_id);
      resolve({ request_id, ok: false, message: `${boardName()}没有回复` });
    }, REPLY_TIMEOUT);
    pending.set(request_id, (r) => {
      clearTimeout(timer);
      resolve({ ...r, request_id });
    });
    ws.send(JSON.stringify(payload === undefined ? { request_id, type } : { request_id, type, payload }));
  });
}

/** Send a command and show a toast when it fails. Returns the reply. */
export async function run(type: CommandType, payload?: Record<string, unknown>, request_id: string = crypto.randomUUID()): Promise<CommandResult> {
  const r = await send(type, payload, request_id);
  if (!r.ok) useStore.getState().showToast(r.message || `${type} 失败（${r.error_code ?? "未知原因"}）`);
  return r;
}

export function sendTeleop(cmd: Omit<TeleopCmd, "seq">): void {
  if (!teleop || teleop.readyState !== WebSocket.OPEN) return;
  seq += 1;
  teleop.send(JSON.stringify({ seq, ...cmd }));
}
