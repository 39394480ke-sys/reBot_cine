import { create } from "zustand";
import { useEffect, type PointerEvent, type RefObject } from "react";
import type { Quat, TrackFrame, TrackResult, TeleopCmd } from "../contracts";
import {
  SIM_H, SIM_HFOV_DEG, SIM_W, latestSimFrame, nextSimFrame, simCameraArm, simCameraLink, simFresh, simSourceValid, type SimFrame,
} from "./simScene";
import { useStore, type Arm } from "./store";
import { armHasCamera } from "./tableScene";
import { WIDTH, REPLY_TIMEOUT, clamp, controlStep, newControl, ramp, slerp, trackingAxes, type Box, type Pair } from "./trackControl";

const FALLBACK_CAPTURE_DELAY = 0.12;
const MIN_BOX_SIDE = 16;
type State = TrackResult["state"];
interface View {
  active: boolean;
  state: State;
  box: Box | null;
  selection: Box | null;
  /** Fixed when the box is drawn: true turns the camera, false only shows the box. */
  drive: boolean;
  height: number;
  ready: boolean;
  modelReady: boolean;
}
export const useTrack = create<View>(() => ({
  active: false, state: "LOST", box: null, selection: null, drive: false,
  height: 360, ready: false, modelReady: false,
}));
let video: HTMLVideoElement | null = null;
let ws: WebSocket | null = null;
let generation = 0, seq = 0;
let pending: { seq: number; time: number; height: number; q: Quat | null; sim: boolean } | null = null;
// Sim camera session (logic/simScene.ts): bound to the connection it started on. Its frames carry
// the pose they were drawn from. If that connection goes, goes stale or is not a sim, the session
// ends at once and sends nothing more, not even braking commands.
let sessionSim = false, sessionLink = 0, lastSimId = 0;
let initFrame: SimFrame | null = null; // the picture shown when the box was released
let simCancel: (() => void) | null = null;
let control = newControl(), want: Pair = [0, 0], speed: Pair = [0, 0];
// True while this page still sends tracking commands: a turning session, or one that just
// became view-only and is braking to zero. A view-only session never sets it again.
let commanding = false;
let ending = false, lastReply = 0, lastTick = 0, cameraKey = "";
let callback: number | null = null;
let fallback: ReturnType<typeof setTimeout> | null = null;
let drag: Pair | null = null;
const history: { time: number; q: Quat }[] = [];
const now = () => performance.now() / 1000;

useStore.subscribe((s, prev) => {
  if (s.arm !== prev.arm) history.length = 0;
  if (s.status !== prev.status && s.status) {
    history.push({ time: now(), q: s.status.camera_pose.quat });
    while (history.length > 1 && history[0].time < now() - 3) history.shift();
  }
  if (s.conn !== "online") history.length = 0;
});
function poseAt(t: number): Quat | null {
  if (!history.length) return null;
  for (let i = 1; i < history.length; i++) {
    if (history[i].time >= t) {
      const a = history[i - 1], b = history[i];
      return slerp(a.q, b.q, clamp((t - a.time) / (b.time - a.time), 0, 1));
    }
  }
  return history[history.length - 1].q;
}
/** The running session's source, or the monitor's source when idle. */
function usingSim(): boolean {
  return useTrack.getState().active ? sessionSim : useStore.getState().simSource;
}
function hfov() {
  if (usingSim()) return SIM_HFOV_DEG;
  const s = useStore.getState();
  return s.cameras.find((c) => c.name === s.status?.camera.name)?.hfov_deg;
}
/** A sim session may still send: same connection, fresh status, board in sim mode. */
function sessionValid(): boolean {
  return !sessionSim || (sessionLink !== 0 && sessionLink === simCameraLink() && simSourceValid());
}
function frameHeight(): number {
  if (useStore.getState().simSource) return Math.round(WIDTH * SIM_H / SIM_W);
  return video?.videoWidth ? Math.round(WIDTH * video.videoHeight / video.videoWidth) : 360;
}
function scaledFrame(source: HTMLVideoElement | HTMLCanvasElement, width: number): HTMLCanvasElement {
  const isVideo = source instanceof HTMLVideoElement;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = Math.round(width * (isVideo ? source.videoHeight / source.videoWidth : source.height / source.width));
  canvas.getContext("2d")!.drawImage(source, 0, 0, width, canvas.height);
  return canvas;
}

export function captureThumbnail(arm: Arm = useStore.getState().arm): string | null {
  const { dualSim, simSource } = useStore.getState();
  // A gripper node can record what the independent camera monitor sees at that instant.
  const cameraArm = armHasCamera(dualSim, arm) ? arm : 2;
  const source = simSource
    ? simSourceValid(cameraArm) && simFresh() && latestSimFrame()?.canvas
    : useTrack.getState().ready && video?.srcObject instanceof MediaStream && video.srcObject.active && video;
  if (!source || (source instanceof HTMLVideoElement &&
    (source.readyState < 2 || !source.videoWidth || source.paused || source.ended))) return null;

  try {
    const canvas = scaledFrame(source, 240);
    for (const quality of [0.8, 0.6, 0.4, 0.2, 0.05]) {
      const url = canvas.toDataURL("image/jpeg", quality);
      if (url.startsWith("data:image/jpeg;base64,") && url.length <= 65536) return url;
    }
  } catch { /* A source can disappear while recording the pose. */ }
  return null;
}

function copyFrame(f: SimFrame | null): SimFrame | null {
  if (!f) return null;
  const c = document.createElement("canvas");
  c.width = f.canvas.width;
  c.height = f.canvas.height;
  c.getContext("2d")!.drawImage(f.canvas, 0, 0);
  return { ...f, canvas: c };
}
function currentCamera() {
  const c = useStore.getState().status?.camera;
  return [c?.name, c?.version].join(":");
}
/** A box can be drawn and followed: picture on the monitor and the model loaded. No Pi needed. */
export function canSelect(): boolean {
  const v = useTrack.getState();
  // sim: also still on the connection it was chosen on, so a box never starts on an old picture
  if (useStore.getState().simSource) return !!(v.modelReady && simFresh() && simSourceValid());
  return !!(v.ready && v.modelReady && video && video.readyState >= 2 &&
    video.videoWidth && !video.paused && !video.ended);
}
/** The box may also turn the camera. Checked when the box is drawn, and while turning. */
function canDrive(): boolean {
  const s = useStore.getState(), f = hfov();
  return !!(f && Number.isFinite(f) && f > 0 && f < 180 &&
    s.conn === "online" && s.status?.owner === s.clientId &&
    (s.status.state === "HOLD" || s.status.state === "TELEOP") && s.status.camera_pose &&
    (!usingSim() || (simCameraArm() === s.arm && sessionValid())));
}
/** A turning session lost its conditions: brake to zero, keep the box as view-only. */
function becomeViewOnly() {
  want = [0, 0];
  if (useTrack.getState().drive) useTrack.setState({ drive: false });
}
function cancelCapture() {
  if (callback !== null) video?.cancelVideoFrameCallback(callback);
  callback = null;
  simCancel?.();
  simCancel = null;
  if (fallback !== null) clearTimeout(fallback);
  fallback = null;
}
function closeFrames() {
  generation++;
  cancelCapture();
  const old = ws;
  ws = null;
  old?.close();
  pending = null;
}
function finish() {
  closeFrames();
  ending = false;
  commanding = false;
  control = newControl();
  speed = want = [0, 0];
  sessionSim = false;
  sessionLink = 0;
  initFrame = null;
  useTrack.setState({ active: false, box: null, selection: null });
}
/** End now without braking: the sim camera's connection is gone or no longer a sim. */
export function abortTracking() {
  drag = null;
  finish();
}
/** Stop requesting frames now; close and clear after the final zero command. */
export function stopTracking() {
  drag = null;
  cancelCapture();
  want = [0, 0];
  useTrack.setState({ selection: null });
  if (useTrack.getState().active && commanding) ending = true;
  else finish();
}
function changeState(state: State) {
  const previous = useTrack.getState().state;
  if (state === "TRACKING" && previous !== "TRACKING") {
    // No old feed-forward, filtered centre, or residual speed on reacquisition.
    control = newControl();
    speed = want = [0, 0];
  } else if (state !== "TRACKING") {
    want = [0, 0];
  }
  if (state === "LOST") { cancelCapture(); pending = null; }
  useTrack.setState({ state });
}
function start(box: Box) {
  if (!canSelect()) return;
  closeFrames();
  const sim = useStore.getState().simSource;
  const first = sim ? copyFrame(latestSimFrame()) : null;
  if (sim && !first) return;
  sessionLink = sim ? simCameraLink() : 0;
  sessionSim = sim;
  initFrame = first;
  lastSimId = first?.id ?? 0;
  const drive = canDrive();
  control = newControl();
  want = [0, 0];
  ending = false;
  // A view-only box drawn while still braking keeps sending until the camera has stopped.
  commanding = commanding || drive;
  cameraKey = currentCamera();
  lastReply = now();
  useTrack.setState({ active: true, state: "TRACKING", selection: null, box, drive });
  const scheme = location.protocol === "https:" ? "wss:" : "ws:";
  const socket = new WebSocket(scheme + "//" + location.host + "/ws/track");
  ws = socket;
  socket.onopen = () => { if (ws === socket && !ending) schedule(box); };
  socket.onerror = socket.onclose = () => {
    if (ws === socket && !ending) changeState("LOST");
  };
  socket.onmessage = (e) => {
    if (ws !== socket || !pending || ending || !useTrack.getState().active) return;
    if (!sessionValid()) { finish(); return; }
    let result: TrackResult;
    try { result = JSON.parse(e.data); } catch { changeState("LOST"); return; }
    if (result.seq !== pending.seq || !["TRACKING", "SEARCHING", "LOST"].includes(result.state)) {
      changeState("LOST"); return;
    }
    const frame = pending;
    pending = null;
    lastReply = now();
    if (result.state === "TRACKING") {
      const b = result.box, f = hfov();
      if (!b || b.length !== 4 || !b.every(Number.isFinite)) { changeState("LOST"); return; }
      if (!canSelect()) { stopTracking(); return; }
      changeState("TRACKING");
      useTrack.setState({ box: b, height: frame.height });
      if (useTrack.getState().drive) {
        // A sim frame carries the exact pose it was drawn from; a camera frame is matched by time.
        const q = frame.sim ? frame.q : poseAt(frame.time) ?? frame.q;
        if (!canDrive() || !f || !q || currentCamera() !== cameraKey) becomeViewOnly();
        else {
          const next = controlStep(control, [b[0] + b[2] / 2, b[1] + b[3] / 2], frame.height, f, q, frame.time);
          control = next.state;
          want = next.want;
        }
      }
    } else {
      // Keep the last TRACKING box unchanged for either red state.
      changeState(result.state);
    }
    if (result.state !== "LOST") schedule(null);
  };
}
/** Exactly one JPEG in flight; the next capture follows its reply. */
function schedule(init: Box | null) {
  if (sessionSim) { scheduleSim(init); return; }
  const v = video, token = generation;
  if (!v || ending || useTrack.getState().state === "LOST") return;
  const capture = (time: number) => {
    callback = fallback = null;
    if (token !== generation || ending || !ws || ws.readyState !== WebSocket.OPEN || pending) return;
    if (!v.videoWidth || v.readyState < 2 || v.paused || v.ended) { stopTracking(); return; }
    // Only a turning session needs the pose; view-only boxes work with no Pi at all.
    const q = poseAt(time) ?? useStore.getState().status?.camera_pose.quat ?? null;
    if (!q && useTrack.getState().drive) becomeViewOnly();
    const canvas = scaledFrame(v, WIDTH);
    const frame: TrackFrame = { seq: ++seq, jpeg: canvas.toDataURL("image/jpeg", 0.7).split(",")[1], init_box: init };
    pending = { seq: frame.seq, time, height: canvas.height, q, sim: false };
    useTrack.setState({ height: canvas.height });
    ws.send(JSON.stringify(frame));
  };
  if (typeof v.requestVideoFrameCallback === "function") {
    callback = v.requestVideoFrameCallback((_t, meta) => {
      const m = meta as VideoFrameCallbackMetadata & { captureTime?: number };
      capture(m.captureTime !== undefined ? m.captureTime / 1000 : m.presentationTime / 1000 - FALLBACK_CAPTURE_DELAY);
    });
  } else fallback = setTimeout(() => capture(now() - FALLBACK_CAPTURE_DELAY), 1000 / 30);
}
/** Sim camera: the box's own picture first, then each newer drawn frame with its pose. */
function scheduleSim(init: Box | null) {
  const token = generation;
  if (ending || useTrack.getState().state === "LOST") return;
  const send = (f: SimFrame) => {
    simCancel = null;
    if (token !== generation || ending || !ws || ws.readyState !== WebSocket.OPEN || pending) return;
    if (!sessionValid()) { finish(); return; }
    lastSimId = f.id;
    const frame: TrackFrame = { seq: ++seq, jpeg: f.canvas.toDataURL("image/jpeg", 0.7).split(",")[1], init_box: init };
    pending = { seq: frame.seq, time: f.time, height: f.canvas.height, q: f.q, sim: true };
    useTrack.setState({ height: f.canvas.height });
    ws.send(JSON.stringify(frame));
  };
  if (init && initFrame) {
    const f = initFrame;
    initFrame = null;
    send(f);
  } else simCancel = nextSimFrame(lastSimId, send);
}
/** Called by the 50 Hz teleop sender. Physical/manual input wins immediately. */
export function trackCommand(manual: boolean): Omit<TeleopCmd, "seq"> | null {
  const t = now(), dt = lastTick ? Math.min(t - lastTick, 0.04) : 0.02;
  lastTick = t;
  const view = useTrack.getState();
  // Sim session off its connection, stale, or not a sim any more: end now, send nothing.
  if (view.active && sessionSim && !sessionValid()) { finish(); return null; }
  if (manual) {
    drag = null;
    if (view.active && commanding) {
      // Release automatic control before this same tick's manual command. A box that already
      // became view-only (still braking) stays on screen; a turning one ends.
      if (view.drive) finish();
      else { commanding = false; speed = want = [0, 0]; }
      return { mode: "cartesian", frame: "base", axes: [0, 0, 0, 0, 0, 0],
        speed_scale: 1, deadman: false, target_pos: null };
    }
    // A view-only box moves nothing, so manual input leaves it running; only a drag is dropped.
    if (view.selection) {
      if (view.active) useTrack.setState({ selection: null });
      else finish();
    }
    return null;
  }
  if (!view.active) return null;
  if (!ending) {
    // Sim picture stopped (e.g. background tab) while the connection is fine: end this run normally.
    if (sessionSim && !simFresh()) stopTracking();
    if (view.drive && (currentCamera() !== cameraKey || (view.state === "TRACKING" && !canDrive()))) becomeViewOnly();
    if (view.state !== "LOST" && t - lastReply > REPLY_TIMEOUT) changeState("LOST");
  }
  if (!commanding) return null;
  const tracking = !ending && useTrack.getState().drive && useTrack.getState().state === "TRACKING";
  speed = ramp(speed, tracking ? want : [0, 0], dt);
  const deadman = tracking || speed.some((v) => Math.abs(v) > 1e-12);
  const q = useStore.getState().status?.camera_pose.quat;
  const cmd: Omit<TeleopCmd, "seq"> = {
    mode: "cartesian", frame: "base", axes: q ? trackingAxes(speed, q) : [0, 0, 0, 0, 0, 0],
    speed_scale: 1, deadman: deadman && !!q, target_pos: null,
  };
  if (ending && !deadman) queueMicrotask(() => { if (ending) finish(); });
  // Braked to zero after becoming view-only: this zero command is the last one.
  else if (!ending && !useTrack.getState().drive && !cmd.deadman) commanding = false;
  return cmd;
}

export function useTrackingMonitor(ref: RefObject<HTMLVideoElement | null>) {
  const view = useTrack();
  useStore((s) => s.status); useStore((s) => s.cameras); useStore((s) => s.conn);
  useEffect(() => {
    video = ref.current;
    const v = video!;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    let request: AbortController | null = null;
    const poll = async () => {
      request = new AbortController();
      const timeout = setTimeout(() => request?.abort(), 2000);
      try {
        const response = await fetch("/api/track/status", { signal: request.signal });
        const status = response.ok ? await response.json() : null;
        if (!disposed) useTrack.setState({ modelReady: status?.ready === true });
      } catch { if (!disposed) useTrack.setState({ modelReady: false }); }
      finally { clearTimeout(timeout); if (!disposed) timer = setTimeout(poll, 1000); }
    };
    void poll();
    const ready = () => useTrack.setState({ ready: !!v.srcObject && v.readyState >= 2 && !v.paused && !v.ended });
    const ended = () => { useTrack.setState({ ready: false }); stopTracking(); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") stopTracking(); };
    v.addEventListener("playing", ready);
    for (const event of ["emptied", "pause", "ended"]) v.addEventListener(event, ended);
    window.addEventListener("keydown", esc);
    return () => {
      disposed = true; clearTimeout(timer); request?.abort();
      stopTracking(); video = null; useTrack.setState({ ready: false, modelReady: false });
      v.removeEventListener("playing", ready);
      for (const event of ["emptied", "pause", "ended"]) v.removeEventListener(event, ended);
      window.removeEventListener("keydown", esc);
    };
  }, [ref]);
  return { ...view, canSelect: canSelect(), pointerDown, pointerMove, pointerUp, pointerCancel };
}
function coordinates(e: PointerEvent<HTMLDivElement>): Pair {
  const r = e.currentTarget.getBoundingClientRect();
  const h = frameHeight();
  return [clamp((e.clientX - r.left) / r.width * WIDTH, 0, WIDTH), clamp((e.clientY - r.top) / r.height * h, 0, h)];
}
function pointerDown(e: PointerEvent<HTMLDivElement>) {
  if (!canSelect() || e.button !== 0) return;
  drag = coordinates(e);
  e.currentTarget.setPointerCapture(e.pointerId);
  useTrack.setState({ selection: [...drag, 0, 0], height: frameHeight() });
}
function pointerMove(e: PointerEvent<HTMLDivElement>) {
  if (!drag) return;
  if (!canSelect()) { pointerCancel(); return; }
  const p = coordinates(e);
  useTrack.setState({ selection: [Math.min(p[0], drag[0]), Math.min(p[1], drag[1]), Math.abs(p[0] - drag[0]), Math.abs(p[1] - drag[1])] });
}
function pointerUp(e: PointerEvent<HTMLDivElement>) {
  if (!drag) return;
  pointerMove(e);
  const b = useTrack.getState().selection;
  pointerCancel();
  if (b && Math.min(b[2], b[3]) >= MIN_BOX_SIDE && canSelect()) {
    const x = Math.round(b[0]), y = Math.round(b[1]);
    start([x, y, Math.round(b[0] + b[2]) - x, Math.round(b[1] + b[3]) - y]);
  }
}
function pointerCancel() { drag = null; useTrack.setState({ selection: null }); }
