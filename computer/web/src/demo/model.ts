// Browser-only choreography. No transport imports, robot connections or physical planner.
// SI units internally; this state is never uploaded to the real console.
import { create } from "zustand";
import { CatmullRomCurve3, MathUtils, Vector3 } from "three";
import type { CommandType, Edge, RobotState } from "../contracts";

export interface CameraView {
  az: number;
  el: number;
  distance: number;
  x: number;
  y: number;
  roll: number;
}
export interface Shot {
  id: string;
  name: string;
  view: CameraView;
  seconds: number;
  dwell: number;
  route: Edge["type"];
  image?: string;
}
export interface DemoProject {
  id: string;
  name: string;
  shots: Shot[];
  updated: string;
}
export interface Message {
  role: "user" | "assistant";
  text: string;
}
type Power = "off" | "starting" | "on" | "closing";
type Motion = {
  from: CameraView;
  to: CameraView;
  elapsed: number;
  duration: number;
  finish: "start" | "pose" | "park";
};
export const rad = MathUtils.degToRad;
export const deg = MathUtils.radToDeg;
export const HOME: CameraView = {
  az: rad(-26),
  el: rad(13),
  distance: 0.84,
  x: 0,
  y: 0,
  roll: 0,
};
const PARK: CameraView = { ...HOME, az: 0, el: rad(40), distance: 1.05 };
const KEY = "rebot-cine:offline-studio:v1";
const id = () => crypto.randomUUID();
const clone = <T>(value: T): T => structuredClone(value);
const now = () => new Date().toISOString();
export const clampView = (v: CameraView): CameraView => ({
  az: MathUtils.clamp(v.az, rad(-85), rad(85)),
  el: MathUtils.clamp(v.el, rad(3), rad(68)),
  distance: MathUtils.clamp(v.distance, 0.48, 1.5),
  x: MathUtils.clamp(v.x, -0.2, 0.2),
  y: MathUtils.clamp(v.y, -0.12, 0.2),
  roll: MathUtils.clamp(v.roll, rad(-30), rad(30)),
});
export const target = (v: CameraView) => new Vector3(v.x, 0.205 + v.y, 0);
export const cameraPosition = (v: CameraView) =>
  target(v).add(
    new Vector3(
      Math.sin(v.az) * Math.cos(v.el),
      Math.sin(v.el),
      Math.cos(v.az) * Math.cos(v.el),
    ).multiplyScalar(v.distance),
  );
const blend = (a: CameraView, b: CameraView, f: number): CameraView =>
  Object.fromEntries(
    (Object.keys(a) as (keyof CameraView)[]).map((k) => [
      k,
      MathUtils.lerp(a[k], b[k], f),
    ]),
  ) as unknown as CameraView;

export function sampleProject(): DemoProject {
  return {
    id: id(),
    name: "琥珀 · 一束光的旅程",
    updated: now(),
    shots: [
      {
        id: id(),
        name: "侧面入画",
        view: { ...HOME },
        seconds: 3,
        dwell: 0,
        route: "orbit",
      },
      {
        id: id(),
        name: "正面定格",
        view: { ...HOME, az: 0, distance: 0.7 },
        seconds: 2.5,
        dwell: 1,
        route: "spline",
      },
      {
        id: id(),
        name: "高位收尾",
        view: { ...HOME, az: rad(18), el: rad(43), distance: 0.79 },
        seconds: 3,
        dwell: 0,
        route: "linear",
      },
    ],
  };
}
function validProject(p: unknown): p is DemoProject {
  if (!p || typeof p !== "object") return false;
  const x = p as DemoProject;
  return (
    typeof x.id === "string" &&
    typeof x.name === "string" &&
    x.name.length < 100 &&
    Array.isArray(x.shots) &&
    x.shots.length <= 12 &&
    x.shots.every(
      (s) =>
        typeof s.id === "string" &&
        typeof s.name === "string" &&
        s.name.length < 100 &&
        s.view &&
        ["az", "el", "distance", "x", "y", "roll"].every((k) =>
          Number.isFinite(s.view[k as keyof CameraView]),
        ) &&
        Number.isFinite(s.seconds) &&
        s.seconds >= 0.5 &&
        s.seconds <= 30 &&
        Number.isFinite(s.dwell) &&
        s.dwell >= 0 &&
        s.dwell <= 10 &&
        ["joint", "linear", "spline", "orbit"].includes(s.route) &&
        (s.image === undefined ||
          (typeof s.image === "string" &&
            s.image.startsWith("data:image/png;base64,") &&
            s.image.length < 800000)),
    )
  );
}
function restore(): DemoProject[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(KEY) || "null");
    if (
      Array.isArray(saved) &&
      saved.length > 0 &&
      saved.length <= 30 &&
      saved.every(validProject)
    )
      return saved;
  } catch {
    /* Storage is optional; the runtime still works without it. */
  }
  return [sampleProject()];
}
export const duration = (p: DemoProject) =>
  p.shots.length < 2
    ? 0
    : p.shots.reduce(
        (t, s, i) => t + s.dwell + (i < p.shots.length - 1 ? s.seconds : 0),
        0,
      );
export function viewAt(p: DemoProject, time: number): CameraView {
  const shots = p.shots;
  if (!shots.length) return HOME;
  let t = Math.max(0, time);
  for (let i = 0; i < shots.length; i++) {
    const shot = shots[i];
    if (t <= shot.dwell || i === shots.length - 1) return shot.view;
    t -= shot.dwell;
    if (t <= shot.seconds) {
      const f = MathUtils.smootherstep(t / shot.seconds, 0, 1);
      const next = shots[i + 1].view;
      const result = blend(shot.view, next, f);
      if (shot.route === "linear" || shot.route === "spline") {
        const position =
          shot.route === "spline"
            ? new CatmullRomCurve3([
                cameraPosition(shots[Math.max(0, i - 1)].view),
                cameraPosition(shot.view),
                cameraPosition(next),
                cameraPosition(shots[Math.min(shots.length - 1, i + 2)].view),
              ]).getPoint((1 + f) / 3)
            : cameraPosition(shot.view).lerp(cameraPosition(next), f);
        const offset = position.sub(target(result));
        result.distance = offset.length();
        result.az = Math.atan2(offset.x, offset.z);
        result.el = Math.atan2(offset.y, Math.hypot(offset.x, offset.z));
      }
      return result;
    }
    t -= shot.seconds;
  }
  return shots.at(-1)!.view;
}

interface DemoState {
  projects: DemoProject[];
  projectId: string;
  rev: number;
  uploaded: number | null;
  past: DemoProject[];
  future: DemoProject[];
  power: Power;
  connected: boolean;
  owner: boolean;
  arm: RobotState;
  phase: number;
  motion: Motion | null;
  view: CameraView;
  selected: string | null;
  elapsed: number;
  previewTime: number;
  previewing: boolean;
  showPreview: boolean;
  ready: boolean;
  countdown: number | null;
  countOn: boolean;
  locked: boolean;
  speed: number;
  fault: string | null;
  toast: string;
  log: string[];
  messages: Message[];
  storageOK: boolean;
}
const initial = restore();
export const useDemo = create<DemoState>(() => ({
  projects: initial,
  projectId: initial[0].id,
  rev: 0,
  uploaded: null,
  past: [],
  future: [],
  power: "off",
  connected: false,
  owner: false,
  arm: "DISCONNECTED",
  phase: 0,
  motion: null,
  view: clone(HOME),
  selected: initial[0].shots[0]?.id ?? null,
  elapsed: 0,
  previewTime: 0,
  previewing: false,
  showPreview: false,
  ready: false,
  countdown: null,
  countOn: true,
  locked: true,
  speed: 40,
  fault: null,
  toast: "",
  log: ["离线拍摄台就绪 · 未连接任何设备"],
  messages: [
    {
      role: "assistant",
      text: "先把画面摆好，再排一条镜头。这里是本地演示，我会用预设例句帮你修改；涉及模拟运动时仍由你点确认。",
    },
  ],
  storageOK: true,
}));
const get = useDemo.getState;
const put = useDemo.setState;
export const project = () =>
  get().projects.find((p) => p.id === get().projectId)!;
export const busy = () =>
  get().motion !== null ||
  get().countdown !== null ||
  ["RUNNING", "PAUSED", "CALIBRATING"].includes(get().arm) ||
  ["starting", "closing"].includes(get().power);
export const canMove = () =>
  get().power === "on" &&
  get().connected &&
  get().owner &&
  get().arm === "HOLD" &&
  !busy();
export function notify(text: string) {
  put((s) => ({ toast: text, log: [text, ...s.log].slice(0, 12) }));
}
function persist() {
  try {
    localStorage.setItem(KEY, JSON.stringify(get().projects));
    put({ storageOK: true });
  } catch {
    put({ storageOK: false });
    notify("浏览器存储不可用，本次修改仅保留在当前页面");
  }
}
function edited(p: DemoProject, history = true) {
  if (busy()) return notify("先停止模拟运动，再修改镜头");
  const before = project();
  if (JSON.stringify(p) === JSON.stringify(before)) return;
  p.updated = now();
  put((s) => ({
    projects: s.projects.map((x) => (x.id === p.id ? p : x)),
    rev: s.rev + 1,
    uploaded: null,
    ready: false,
    showPreview: false,
    previewing: false,
    elapsed: 0,
    previewTime: 0,
    ...(history
      ? { past: [...s.past, clone(before)].slice(-40), future: [] }
      : {}),
  }));
  persist();
}
export function editShot(shotId: string, patch: Partial<Shot>) {
  const p = clone(project());
  p.shots = p.shots.map((s) =>
    s.id === shotId
      ? {
          ...s,
          ...patch,
          view: clampView(patch.view ?? s.view),
          seconds: MathUtils.clamp(
            Number.isFinite(patch.seconds) ? patch.seconds! : s.seconds,
            0.5,
            30,
          ),
          dwell: MathUtils.clamp(
            Number.isFinite(patch.dwell) ? patch.dwell! : s.dwell,
            0,
            10,
          ),
        }
      : s,
  );
  edited(p);
}
export function undo(forward = false) {
  if (busy()) return;
  const stack = forward ? get().future : get().past;
  const value = stack.at(-1);
  if (!value) return;
  const current = clone(project());
  edited(clone(value), false);
  put(
    forward
      ? { future: stack.slice(0, -1), past: [...get().past, current] }
      : { past: stack.slice(0, -1), future: [...get().future, current] },
  );
  put({ selected: value.shots[0]?.id ?? null });
}
export function moveCamera(patch: Partial<CameraView>, hand = false) {
  if (
    !(hand && get().arm === "GRAVITY_COMP" && get().owner && get().connected) &&
    !canMove()
  )
    return;
  put((s) => ({
    view: clampView({ ...s.view, ...patch }),
    ready: false,
    showPreview: false,
    previewing: false,
  }));
}
export function addShot(image?: string) {
  if (!canMove())
    return notify("启动模拟器、获取控制权并使能后，才能记录当前机位");
  const p = clone(project());
  if (p.shots.length >= 12) return notify("演示最多保存 12 个机位");
  const shot: Shot = {
    id: id(),
    name: `机位 ${p.shots.length + 1}`,
    view: clone(get().view),
    seconds: 3,
    dwell: 0,
    route: "spline",
    image,
  };
  p.shots.push(shot);
  edited(p);
  put({ selected: shot.id });
  notify("当前机位已记下 · 修改后需重新模拟下发");
}
export function deleteShot(shotId: string) {
  const p = clone(project());
  p.shots = p.shots.filter((s) => s.id !== shotId);
  edited(p);
  put({ selected: p.shots[0]?.id ?? null });
}
export function reorderShot(shotId: string, direction: number) {
  const p = clone(project()),
    i = p.shots.findIndex((s) => s.id === shotId),
    j = i + direction;
  if (i < 0 || j < 0 || j >= p.shots.length) return;
  [p.shots[i], p.shots[j]] = [p.shots[j], p.shots[i]];
  edited(p);
}
export function preset(
  kind: "orbit" | "into" | "out" | "lift" | "truck",
  amount: number,
  seconds: number,
) {
  if (busy()) return;
  if (kind === "orbit" && !get().locked)
    return notify("先锁定演示商品，再添加环绕");
  const p = clone(project());
  if (p.shots.length >= 12) return notify("演示最多保存 12 个机位");
  if (!p.shots.length)
    p.shots.push({
      id: id(),
      name: "起始机位",
      view: clone(get().view),
      seconds,
      dwell: 0,
      route: "spline",
    });
  const last = p.shots.at(-1)!;
  const v = clone(last.view);
  if (kind === "orbit") v.az += rad(amount);
  if (kind === "into") v.distance -= amount / 100;
  if (kind === "out") v.distance += amount / 100;
  if (kind === "lift") v.el += rad(amount);
  if (kind === "truck") v.x += amount / 100;
  const names = {
    orbit: "环绕",
    into: "推近",
    out: "拉远",
    lift: "升高",
    truck: "横移",
  };
  last.seconds = seconds;
  last.route = kind === "orbit" ? "orbit" : "linear";
  const shot: Shot = {
    id: id(),
    name: `${names[kind]}终点`,
    view: clampView(v),
    seconds: 3,
    dwell: 0,
    route: "spline",
  };
  p.shots.push(shot);
  edited(p);
  put({ selected: shot.id });
  notify(`已加入${names[kind]} · 示意路径未经真实规划器验证`);
}
export function selectProject(projectId: string) {
  if (busy()) return notify("先结束本次模拟运动，再切换工程");
  const p = get().projects.find((x) => x.id === projectId);
  if (!p) return;
  put((s) => ({
    projectId,
    rev: s.rev + 1,
    uploaded: null,
    ready: false,
    selected: p.shots[0]?.id ?? null,
    past: [],
    future: [],
    elapsed: 0,
    previewTime: 0,
    previewing: false,
    showPreview: false,
  }));
}
export function createProject(copy = false) {
  if (busy()) return;
  if (get().projects.length >= 30) return notify("本地演示最多保存 30 个工程");
  const p = copy
    ? clone(project())
    : { id: id(), name: "未命名镜头", shots: [], updated: now() };
  p.id = id();
  p.name = copy
    ? `${p.name} · 副本`.slice(0, 90)
    : `新镜头 ${get().projects.length + 1}`;
  p.shots = p.shots.map((s) => ({ ...s, id: id() }));
  p.updated = now();
  put((s) => ({ projects: [...s.projects, p] }));
  selectProject(p.id);
  persist();
}
export function renameProject(name: string) {
  const p = clone(project());
  p.name = name.trim().slice(0, 90) || "未命名镜头";
  edited(p);
}
export function deleteProject(projectId: string) {
  if (busy()) return;
  if (get().projects.length === 1) return notify("至少保留一个本地工程");
  const remaining = get().projects.filter((p) => p.id !== projectId);
  put({ projects: remaining });
  selectProject(remaining[0].id);
  persist();
}
export function resetSample() {
  if (busy()) return;
  const p = sampleProject();
  put((s) => ({
    projects: [...s.projects.filter((x) => x.name !== p.name), p],
  }));
  selectProject(p.id);
  persist();
  notify("示例镜头已载入，设备状态保持不变");
}
export function seek(time: number) {
  if (busy()) return;
  put({
    previewTime: MathUtils.clamp(time, 0, duration(project())),
    showPreview: true,
    previewing: false,
  });
}
export function preview() {
  if (busy()) return notify("先结束模拟运动，再预览");
  if (project().shots.length < 2)
    return notify("至少记录两个机位，才能预览镜头");
  put((s) => ({
    previewing: !s.previewing,
    showPreview: true,
    previewTime: s.previewing ? s.previewTime : 0,
  }));
}
export function clearPreview() {
  put({ previewing: false, showPreview: false });
}
export function powerOn() {
  if (get().power !== "off") return;
  put({
    power: "starting",
    phase: 0,
    arm: "DISCONNECTED",
    owner: false,
    connected: false,
    fault: null,
    previewing: false,
    showPreview: false,
  });
  notify("正在启动浏览器模拟器…");
}
export function shutdown() {
  if (
    get().power !== "on" ||
    busy() ||
    !["DISABLED", "HOLD"].includes(get().arm)
  )
    return notify("先停止运动并退出手推，再关闭模拟器");
  put({
    power: "closing",
    arm: "PARKING",
    previewing: false,
    showPreview: false,
    motion: {
      from: clone(get().view),
      to: clone(PARK),
      elapsed: 0,
      duration: 1.5,
      finish: "park",
    },
    ready: false,
  });
  notify("模拟关机：回停放位 → 失能 → 释放控制权 → 关闭");
}
function guard() {
  return get().power === "on" && get().connected && get().owner;
}
export function command(type: CommandType) {
  if (get().power !== "on" || !get().connected)
    return notify("先启动并连接本地模拟器");
  if (type === "acquire_control") {
    if (!busy()) {
      put({ owner: true });
      notify("已获取模拟控制权");
    }
    return;
  }
  if (!guard()) return notify("先获取模拟控制权");
  if (type === "release_control") {
    if (!["DISABLED", "HOLD"].includes(get().arm) || busy())
      return notify("先停止运动并退出手推，再释放控制权");
    put({ owner: false, ready: false });
    return notify("已释放模拟控制权");
  }
  if (type === "enable" && get().arm === "DISABLED") {
    put({ arm: "HOLD", ready: false });
    return notify("模拟电机已使能 · 原地保持");
  }
  if (type === "gravity_comp_on" && canMove()) {
    put({ arm: "GRAVITY_COMP", ready: false });
    return notify("模拟手推已打开 · 可拖动画面示意手摆");
  }
  if (type === "gravity_comp_off" && get().arm === "GRAVITY_COMP") {
    put({ arm: "HOLD" });
    return notify("已退出手推 · 保持当前机位");
  }
  if (type === "ack_fault" && get().arm === "FAULT") {
    put({ arm: "DISABLED", fault: null, uploaded: null, ready: false });
    return notify("模拟故障已确认，请重新使能");
  }
  if (type === "disable" && canMove()) {
    put({
      arm: "PARKING",
      motion: {
        from: clone(get().view),
        to: clone(PARK),
        elapsed: 0,
        duration: 1.5,
        finish: "park",
      },
      ready: false,
    });
    return notify("模拟回停放位，随后失能");
  }
  if (type === "upload" && canMove() && project().shots.length >= 2) {
    put({
      uploaded: get().rev,
      ready: false,
      showPreview: false,
      previewing: false,
      elapsed: 0,
    });
    return notify("已模拟下发当前版本 · 未发送网络请求，也未做真实轨迹验证");
  }
  if (type === "start" && canMove()) {
    if (get().uploaded !== get().rev)
      return notify("镜头有修改，请先模拟下发当前版本");
    clearPreview();
    if (!get().ready) {
      put({
        arm: "MOVING_TO_START",
        motion: {
          from: clone(get().view),
          to: clone(project().shots[0].view),
          elapsed: 0,
          duration: 1.4,
          finish: "start",
        },
      });
      return notify("模拟移到起点中…");
    }
    put(
      get().countOn
        ? { countdown: 3, elapsed: 0 }
        : { arm: "RUNNING", elapsed: 0 },
    );
    return;
  }
  if (type === "pause") {
    if (get().countdown !== null) {
      put({ countdown: null });
      return notify("已取消倒数 · 留在起点");
    }
    if (get().arm === "RUNNING") {
      put({ arm: "PAUSED" });
      return notify("模拟运镜已暂停");
    }
    if (get().motion && get().arm !== "PARKING") {
      put({ motion: null, arm: "HOLD", ready: false });
      return notify("已停止模拟移动 · 留在原位");
    }
  }
  if (type === "resume" && get().arm === "PAUSED") {
    put({ arm: "RUNNING" });
    return;
  }
  if (type === "abort" && get().arm === "PAUSED") {
    put({ arm: "HOLD", elapsed: 0, ready: false });
    return notify("本次模拟运镜结束 · 留在原位");
  }
  notify("当前状态不允许这项操作");
}
export function goToShot(shotId: string) {
  if (!canMove()) return notify("需要控制权、使能并处于保持状态");
  const shot = project().shots.find((s) => s.id === shotId);
  if (!shot) return;
  put({
    arm: "MOVING_TO_POSE",
    motion: {
      from: clone(get().view),
      to: clone(shot.view),
      elapsed: 0,
      duration: 1.2,
      finish: "pose",
    },
    showPreview: false,
    previewing: false,
    ready: false,
  });
}
export function simulateDisconnect() {
  if (get().power !== "on") return;
  if (get().connected) {
    put({
      connected: false,
      owner: false,
      arm: "DISCONNECTED",
      motion: null,
      countdown: null,
      ready: false,
      uploaded: null,
      previewing: false,
      showPreview: false,
    });
    notify("模拟断线 · 已停止本地动画，重新连接后需要重新取得控制权并使能");
  } else {
    put({ connected: true, arm: "DISABLED", fault: null });
    notify("本地模拟器已重新连接 · 未使能");
  }
}
export function simulateFault() {
  if (!get().connected || get().power !== "on") return;
  put({
    arm: "FAULT",
    fault: "演示故障：模拟电机通信异常",
    motion: null,
    countdown: null,
    ready: false,
    uploaded: null,
    previewing: false,
    showPreview: false,
  });
  notify("已注入模拟故障，运动停止");
}
export function assistant(text: string) {
  let response =
    "这里的助手仅识别演示例句。可以试试「整条放慢一点」「第 2 段改成直线」或「怎么开始」。";
  if (busy()) response = "先停止本次模拟运动，再修改镜头。";
  else if (text.includes("慢")) {
    const p = clone(project());
    p.shots.forEach((s) => {
      s.seconds = Math.min(30, s.seconds * 1.25);
    });
    edited(p);
    response =
      "已将每段移动时长增加 25%，停留时间保持原样。可以撤销；执行前需要重新模拟下发。";
  } else if (text.includes("直线")) {
    if (project().shots.length < 3)
      response = "当前没有第 2 段，请先增加机位。";
    else {
      const p = clone(project());
      p.shots[1].route = "linear";
      edited(p);
      response = "第 2 段已改为直线示意。先预览看看，再重新模拟下发。";
    }
  } else if (text.includes("开始") || text.includes("走一遍"))
    response =
      "按顺序操作：启动模拟器 → 获取控制权 → 使能 → 模拟下发 → 移到起点 → 开始模拟运镜。运动由你点击按钮确认，我不会自动启动。";
  const reply: Message[] = [
    { role: "user", text },
    { role: "assistant", text: response },
  ];
  put((s) => ({ messages: [...s.messages, ...reply].slice(-20) }));
}

export function startSimulation(): () => void {
  let previous = performance.now();
  const timer = window.setInterval(() => {
    const time = performance.now(),
      dt = Math.min(0.1, (time - previous) / 1000);
    previous = time;
    const s = get();
    if (s.power === "starting") {
      const phase = s.phase + dt;
      if (phase >= 1.2) {
        put({ power: "on", connected: true, arm: "DISABLED", phase: 0 });
        notify("模拟器已启动 · 获取控制权后可使能");
      } else put({ phase });
    }
    if (s.motion) {
      const m = { ...s.motion, elapsed: s.motion.elapsed + dt };
      const f = MathUtils.smootherstep(
        Math.min(1, m.elapsed / m.duration),
        0,
        1,
      );
      put({ view: blend(m.from, m.to, f), motion: m });
      if (m.elapsed >= m.duration) {
        put({
          view: clone(m.to),
          motion: null,
          arm: m.finish === "park" ? "DISABLED" : "HOLD",
          ready: m.finish === "start",
        });
        if (s.power === "closing") {
          put({
            power: "off",
            connected: false,
            owner: false,
            arm: "DISCONNECTED",
            uploaded: null,
          });
          notify("模拟器已关闭 · 电机失能，控制权已释放");
        } else
          notify(
            m.finish === "start"
              ? "已到起点 · 现在可以开始模拟运镜"
              : m.finish === "park"
                ? "已回停放位并失能"
                : "已到达所选模拟机位",
          );
      }
    }
    if (s.countdown !== null) {
      const countdown = s.countdown - dt;
      put(
        countdown <= 0
          ? { countdown: null, arm: "RUNNING", elapsed: 0 }
          : { countdown },
      );
    }
    if (s.arm === "RUNNING" && s.connected && s.owner) {
      const total = duration(project()),
        elapsed = Math.min(total, s.elapsed + dt);
      put({ elapsed, view: clone(viewAt(project(), elapsed)) });
      if (elapsed >= total) {
        put({ arm: "HOLD", ready: false });
        notify("本条模拟镜头已完成 · 保持终点");
      }
    }
    if (s.previewing) {
      const total = duration(project()),
        previewTime = Math.min(total, s.previewTime + dt);
      put({
        previewTime,
        ...(previewTime >= total ? { previewing: false } : {}),
      });
    }
  }, 33);
  return () => window.clearInterval(timer);
}
