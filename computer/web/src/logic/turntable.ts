// The turntable channel (independent of the arms): page → Mac /ws/turntable → SSH → the board the
// servo is plugged into. Lives with the page, not with a panel, so switching 找机位 / 编排 keeps it
// turning (user, 2026-12-06). Open while the arm shown is on TURNTABLE_HOST; switching to the other
// arm closes it. Stops the turntable (speed 0) on: window blur, page hidden or left, no status for
// STATUS_TIMEOUT, the socket closing; closes the socket only after DROP_AFTER without any status. The
// board also stops it without a heartbeat for 0.6 s, and keeps the connection (pi/executor/turntable.py).

import { create } from "zustand";
import type { TurntableCommand, TurntableStatus } from "./deviceProtocol";
import { useStore } from "./store";

/** The board the turntable servo is plugged into (B arm); computer/service/turntable.py uses the same. */
export const TURNTABLE_HOST = "192.168.25.202";
const HEARTBEAT = 150; // ms between commands
// The board sends a status about every 0.14 s, but takes up to about 0.5 s to take hold of the servo
// when it starts turning; a network stall can add more.
const STATUS_TIMEOUT = 1000; // ms without a status while turning: ask for speed 0
const DROP_AFTER = 3000; // ms without any status: the channel is dead, close it
const DEAD_BAND = 3; // percent around 0 that counts as stop

interface TurntableState {
  open: boolean; // the arm shown has the turntable: the channel is (being) opened
  speed: number; // percent, −100..100, as last asked by this page
  status: TurntableStatus | null;
}

export const useTurntable = create<TurntableState>(() => ({ open: false, speed: 0, status: null }));

let ws: WebSocket | null = null;
let timer: number | undefined;
let token = "";
let seq = 0;
let heard = 0;
let value = 0;

function send(): void {
  if (ws?.readyState === WebSocket.OPEN && token && ws.bufferedAmount === 0) {
    const command = { seq: ++seq, speed: value / 100, token } satisfies TurntableCommand;
    ws.send(JSON.stringify(command));
  }
}

function setValue(v: number): void {
  value = v;
  useTurntable.setState({ speed: v });
}

/** Speed 0 now. */
export function stopTurntable(): void {
  setValue(0);
  send();
}

/** Slider input, percent; ignored (and stopped) without a live channel. */
export function setTurntableSpeed(n: number): void {
  const s = useTurntable.getState().status;
  if (!s?.connected || performance.now() - heard > DROP_AFTER) return stopTurntable();
  setValue(Math.abs(n) <= DEAD_BAND ? 0 : n);
  send();
}

function connect(): void {
  disconnect();
  token = "";
  heard = 0; // no status yet: the board takes about 5 s to start its turntable program
  setValue(0);
  useTurntable.setState({ status: null });
  const socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/turntable`);
  ws = socket;
  socket.onmessage = (event) => {
    if (ws !== socket) return;
    try {
      const s: TurntableStatus = JSON.parse(event.data);
      heard = performance.now();
      token = s.token ?? "";
      useTurntable.setState({ status: s });
      if (!s.connected) { setValue(0); token = ""; }
    } catch { socket.close(); }
  };
  socket.onclose = () => {
    if (ws !== socket) return;
    setValue(0);
    token = "";
    useTurntable.setState((st) => ({
      status: { ...st.status, connected: false, speed: 0, token: "", host: TURNTABLE_HOST, error: st.status?.error || "连接已断开，已请求转盘停止" },
    }));
  };
  timer = window.setInterval(() => {
    const silent = performance.now() - heard;
    if (heard && silent > DROP_AFTER) {
      stopTurntable();
      socket.close();
      return;
    }
    if (silent > STATUS_TIMEOUT && value !== 0) stopTurntable();
    if (document.hidden) stopTurntable();
    send();
  }, HEARTBEAT);
}

function disconnect(): void {
  if (!ws) return;
  stopTurntable();
  clearInterval(timer);
  const socket = ws;
  ws = null;
  token = "";
  socket.close();
  useTurntable.setState({ status: null });
}

/** The 「重新连接转盘」 button. */
export function reconnectTurntable(): void {
  if (useTurntable.getState().open) connect();
}

// Open while the arm shown is the turntable's board; switching away stops and closes it.
function follow(): void {
  const s = useStore.getState();
  const here = s.status?.is_sim === false && s.armConnections[s.arm]?.address.split(":")[0] === TURNTABLE_HOST;
  if (here === useTurntable.getState().open) return;
  useTurntable.setState({ open: here });
  if (here) connect();
  else disconnect();
}
useStore.subscribe((s, prev) => {
  if (s.arm !== prev.arm || s.armConnections !== prev.armConnections || s.status?.is_sim !== prev.status?.is_sim) follow();
});
follow();

window.addEventListener("blur", stopTurntable);
window.addEventListener("pagehide", stopTurntable);
document.addEventListener("visibilitychange", () => { if (document.hidden) stopTurntable(); });

// The local visual scene uses a simulated rate of one lap per 20 s at 100%.
export const useSimTurntable = create<{ speed: number }>(() => ({ speed: 0 }));
let simAngle = 0;
let simChangedAt = performance.now();

export function simTurntableAngle(): number {
  return simAngle - useSimTurntable.getState().speed / 100 * (performance.now() - simChangedAt) * (2 * Math.PI / 20000);
}

export function setSimTurntableSpeed(speed: number): void {
  simAngle = simTurntableAngle() % (2 * Math.PI);
  simChangedAt = performance.now();
  const value = Math.max(-100, Math.min(100, Number.isFinite(speed) ? speed : 0));
  useSimTurntable.setState({ speed: Math.abs(value) <= DEAD_BAND ? 0 : value });
}

useStore.subscribe((state, previous) => {
  if (state.arm !== previous.arm || (previous.armStatuses[2] && !state.armStatuses[2])) setSimTurntableSpeed(0);
});
window.addEventListener("pagehide", () => setSimTurntableSpeed(0));
