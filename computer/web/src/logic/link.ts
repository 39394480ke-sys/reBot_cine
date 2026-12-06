// Connections to the main controller boards, one Link per arm in arms.json (dual-arm design, 二之二):
// every arm stays connected, so the status of the arm not shown keeps arriving too.
// Each Link is two WebSockets with the same client_id:
// - /ws/control: commands and replies, plus RobotStatus 25 times a second
// - /ws/teleop:  TeleopCmd only
// No separate heartbeat: no status for STATUS_TIMEOUT counts as disconnected. On disconnect
// both sockets are closed and the page reconnects every RECONNECT_DELAY with the same client_id.
// send, run, sendTeleop, currentLink, statusAge and reconnect act on the arm shown (store.arm).

import type { ArmEntry, CommandResult, CommandType, RobotStatus, TeleopCmd } from "../contracts";
import { sync, syncIfStale } from "./local";
import { type ArmId, type Conn, useStore } from "./store";
import { boardName } from "./board";
import { STATE_TEXT } from "./gating";

const STATUS_TIMEOUT = 1000; // ms
const RECONNECT_DELAY = 1000; // ms
const REPLY_TIMEOUT = 5000; // ms
const CLOCK_PINGS = 8;

let nextLinkNo = 0; // every new control socket of any arm gets a new number: the sim camera binds to one

class Link {
  readonly id: ArmId;
  readonly name: string;
  private readonly base: string;
  private control: WebSocket | null = null;
  private teleop: WebSocket | null = null;
  lastStatus = 0;
  linkNo = 0;
  conn: Conn = "connecting";
  status: RobotStatus | null = null;
  private dimensionMismatch = false;
  private seq = 0;
  private retry: ReturnType<typeof setTimeout> | undefined;
  private readonly pending = new Map<string, (r: CommandResult) => void>();

  constructor(arm: ArmEntry) {
    this.id = arm.id;
    this.name = arm.name;
    this.base = `ws://${arm.host}:${arm.port ?? 8000}`;
  }

  private get shown(): boolean {
    return useStore.getState().arm === this.id;
  }

  /** Copy this arm's connection and status into the store's page-wide fields (the arm shown). */
  show(): void {
    useStore.getState().set({ conn: this.conn, status: this.status, piAddress: this.base.slice(5) });
  }

  private setConn(conn: Conn): void {
    this.conn = conn;
    if (conn !== "online") this.status = null;
    this.brief();
    if (this.shown) useStore.getState().set(conn === "online" ? { conn } : { conn, status: null });
  }

  /** The small per-arm summary for the arm switch; written only when it changes. */
  private brief(): void {
    const st = useStore.getState();
    const state = this.conn === "online" ? this.status?.state ?? null : null;
    const old = st.armBrief[this.id];
    if (old && old.conn === this.conn && old.state === state) return;
    st.set({ armBrief: { ...st.armBrief, [this.id]: { conn: this.conn, state } } });
    // The arm not shown went into a fault: say so once (no brake on the motors, nobody may be looking).
    if (state === "FAULT" && old?.state !== "FAULT" && !this.shown) {
      st.showToast(`${this.name} 臂${STATE_TEXT.FAULT[0]}：${this.status?.fault?.message ?? ""}点上方 ${this.name} 切过去处理`);
    }
  }

  connect(): void {
    clearTimeout(this.retry);
    const id = encodeURIComponent(useStore.getState().clientId);
    const ws = new WebSocket(`${this.base}/ws/control?client_id=${id}`);
    this.control = ws;
    this.linkNo = ++nextLinkNo;
    this.lastStatus = 0;
    this.setConn("connecting");
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data as string);
      if ("request_id" in msg) {
        this.pending.get(msg.request_id)?.(msg as CommandResult);
        this.pending.delete(msg.request_id);
        return;
      }
      this.lastStatus = Date.now();
      this.status = msg as RobotStatus;
      if (this.conn !== "online") this.setConn("online");
      else this.brief();
      statusListener?.(this.id);
      if (!this.shown) return;
      const st = useStore.getState();
      const n = st.cacheArm === this.id ? st.robotConfig?.joint_names.length : undefined; // not yet loaded for this arm: no check
      if (n && (msg.q?.length !== n || msg.q_cmd?.length !== n)) {
        st.set({ status: null, conn: "online" });
        if (!this.dimensionMismatch) st.showToast("VERSION_MISMATCH：状态关节数与当前配置不一致");
        this.dimensionMismatch = true;
        void sync();
        return;
      }
      this.dimensionMismatch = false;
      st.set({ status: msg as RobotStatus, conn: "online" });
      syncIfStale();
    };
    ws.onopen = () => {
      const t = new WebSocket(`${this.base}/ws/teleop?client_id=${id}`);
      this.teleop = t;
      t.onopen = () => {
        this.seq = 0; // counted per teleop connection
      };
    };
    ws.onclose = () => {
      if (this.control === ws) this.drop();
    };
  }

  drop(delay = RECONNECT_DELAY): void {
    const c = this.control;
    const t = this.teleop;
    this.control = this.teleop = null;
    c?.close();
    t?.close();
    for (const done of this.pending.values()) done({ request_id: "", ok: false, message: `和 ${this.name} 臂的${boardName()}的连接断了` });
    this.pending.clear();
    this.setConn("offline");
    statusListener?.(this.id);
    clearTimeout(this.retry);
    this.retry = setTimeout(() => this.connect(), delay);
  }

  /** The open control connection's number; 0 when none. */
  current(): number {
    return this.control && this.control.readyState === WebSocket.OPEN ? this.linkNo : 0;
  }

  send(type: CommandType, payload: Record<string, unknown> | undefined, request_id: string): Promise<CommandResult> {
    const ws = this.control;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      return Promise.resolve({ request_id, ok: false, message: `没有连上 ${this.name} 臂的${boardName()}` });
    }
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.pending.delete(request_id);
        resolve({ request_id, ok: false, message: `${this.name} 臂的${boardName()}没有回复` });
      }, REPLY_TIMEOUT);
      this.pending.set(request_id, (r) => {
        clearTimeout(timer);
        resolve({ ...r, request_id });
      });
      ws.send(JSON.stringify(payload === undefined ? { request_id, type } : { request_id, type, payload }));
    });
  }

  sendTeleop(cmd: Omit<TeleopCmd, "seq">): void {
    if (!this.teleop || this.teleop.readyState !== WebSocket.OPEN) return;
    this.seq += 1;
    this.teleop.send(JSON.stringify({ seq: this.seq, ...cmd }));
  }
}

const links = new Map<ArmId, Link>();
let statusListener: ((arm: ArmId) => void) | null = null;

/** Called on every RobotStatus of any arm and when an arm goes offline (the synced run's watchdog). */
export function onArmStatus(fn: (arm: ArmId) => void): void {
  statusListener = fn;
}

/** The latest status of an arm, shown or not; null when it is not online. */
export function statusOf(arm: ArmId): RobotStatus | null {
  const l = links.get(arm);
  return l && l.conn === "online" ? l.status : null;
}

/** Send one command to a given arm, shown or not, and wait for its reply. Never throws. */
export function sendTo(arm: ArmId, type: CommandType, payload?: Record<string, unknown>): Promise<CommandResult> {
  const request_id = crypto.randomUUID();
  const l = links.get(arm);
  return l ? l.send(type, payload, request_id) : Promise.resolve({ request_id, ok: false, message: `没有 ${arm.toUpperCase()} 臂` });
}

/** This page's clock, Unix seconds, sub-millisecond. */
export const nowSeconds = () => (performance.timeOrigin + performance.now()) / 1000;

/** The board's clock minus this page's, from CLOCK_PINGS clock commands: the one with the shortest
 *  round trip counts (dual-arm design, 六之一). Seconds; null when the board did not answer. */
export async function measureClock(arm: ArmId): Promise<{ offset: number; error: number } | null> {
  let best: { offset: number; error: number } | null = null;
  for (let i = 0; i < CLOCK_PINGS; i++) {
    const t0 = nowSeconds();
    const r = await sendTo(arm, "clock");
    const t1 = nowSeconds();
    const board = (r.data as { time?: number } | null | undefined)?.time;
    if (!r.ok || typeof board !== "number") return null;
    const error = (t1 - t0) / 2;
    if (!best || error < best.error) best = { offset: board - (t0 + t1) / 2, error };
  }
  return best;
}
const shownLink = (): Link | undefined => links.get(useStore.getState().arm);

export function startLinks(arms: ArmEntry[]): void {
  for (const arm of arms) links.set(arm.id, new Link(arm));
  setInterval(() => {
    for (const l of links.values()) {
      if (l.conn === "online" && Date.now() - l.lastStatus > STATUS_TIMEOUT) l.drop();
    }
  }, 250);
  for (const l of links.values()) l.connect();
  shownLink()?.show();
}

/** Put the arm's connection and status into the page-wide store fields (after store.arm changed). */
export function showLink(arm: ArmId): void {
  links.get(arm)?.show();
}

/** Close and connect again now (settings drawer "重新连接"), the arm shown. */
export function reconnect(): void {
  shownLink()?.drop(0);
}

/** Which control connection of the arm shown is open now; 0 when none. A new connection gets a new number. */
export function currentLink(): number {
  return shownLink()?.current() ?? 0;
}

/** Milliseconds since the last RobotStatus on the current connection of the arm shown. */
export function statusAge(): number {
  const l = shownLink();
  return l && l.current() && l.lastStatus ? Date.now() - l.lastStatus : Infinity;
}

/** Send one command to the arm shown and wait for its reply. Never throws. */
export function send(type: CommandType, payload?: Record<string, unknown>, request_id: string = crypto.randomUUID()): Promise<CommandResult> {
  const l = shownLink();
  return l ? l.send(type, payload, request_id) : Promise.resolve({ request_id, ok: false, message: `没有连上${boardName()}` });
}

/** Send a command to the arm shown and show a toast when it fails. Returns the reply. */
export async function run(type: CommandType, payload?: Record<string, unknown>, request_id: string = crypto.randomUUID()): Promise<CommandResult> {
  const r = await send(type, payload, request_id);
  if (!r.ok) useStore.getState().showToast(r.message || `${type} 失败（${r.error_code ?? "未知原因"}）`);
  return r;
}

export function sendTeleop(cmd: Omit<TeleopCmd, "seq">): void {
  shownLink()?.sendTeleop(cmd);
}

/** Teleop to a given arm, also when it is not shown (the release when switching away from it). */
export function sendTeleopTo(arm: ArmId, cmd: Omit<TeleopCmd, "seq">): void {
  links.get(arm)?.sendTeleop(cmd);
}
