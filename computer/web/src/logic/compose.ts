// The "编排" tab: the open project, its edit history, selection, playhead, and the plan.
// - A project has one track per arm (dual-arm design, 七). The canvas, the edits and the plan are
//   all on the track of the arm shown (store.arm); the other track is only drawn on the timeline.
// - Every edit makes a new Project (never mutated in place) and pushes the old one on the undo stack.
// - Dragging (node positions, interval lengths) changes the project live with `transient`, and
//   `commit` then makes the whole drag one undo step.
// - 150 ms after the last change the Mac plans the project. Durations the planner had to
//   lengthen and the recomputed node q/pose are written back into the current project without
//   a new undo step, so they belong to the edit that caused them (user doc, 编排页).
// - Every change of the project bumps `rev` at once. A plan belongs to the rev it was asked for
//   (`planRev`); an answer that comes back after any change is dropped whole. Only a plan of the
//   current rev may be uploaded or started (validPlan).

import { captureThumbnail } from "./track";
import { create } from "zustand";
import type { Edge, Node, PlanResult, Project, RobotStatus, Target, Track } from "../contracts";
import { lastClosure } from "./gripper";
import { deleteProject, planProject, saveProject } from "./local";
import { isProjectLocked, useChat } from "./chat";
import { type ArmId, useStore } from "./store";

const PLAN_DELAY = 150; // ms after the last change
const HISTORY = 200; // undo steps kept
export const DEFAULT_DURATION = 3.0; // s, for a new edge

export type Sel = { kind: "node" | "edge"; id: string };
export type Selection = Sel | null;

interface Compose {
  project: Project | null;
  savedJson: string | null; // project as last saved, for autosave bookkeeping
  past: Project[];
  future: Project[];
  dragStart: Project | null; // snapshot before a transient drag
  selection: Selection; // the one selected thing; null when nothing or several are selected
  multi: Sel[]; // canvas: several things selected at once (then `selection` is null), else empty
  rangeEnd: string | null; // timeline: shift-click extends the selected edge to a range ending here
  playhead: number | null; // s on the trajectory; drives the ghost arm
  playing: -1 | 0 | 1; // ghost playback: backwards, paused, forwards (real time)
  ghostQ: number[] | null; // ghost arm at a key pose (overrides the playhead)
  ghostKey: string | null; // which key pose the ghost shows
  plan: PlanResult | null;
  planning: boolean;
  rev: number; // bumped by every change of the project
  planRev: number; // the rev `plan` was made for
}

export const useCompose = create<Compose>(() => ({
  project: null, savedJson: null, past: [], future: [], dragStart: null, selection: null, multi: [], rangeEnd: null,
  playhead: null, playing: 0, ghostQ: null, ghostKey: null, plan: null, planning: false, rev: 0, planRev: -1,
}));

const get = useCompose.getState;
const put = useCompose.setState;
export const uid = () => crypto.randomUUID();
const clone = (p: Project): Project => structuredClone(p);

// ── tracks ─────────────────────────────────────────────────────────────

/** A track with nothing in it yet, for the arm shown: its mounted camera and its cached config. */
export function newTrack(): Track {
  const st = useStore.getState();
  const camera = st.status?.camera ?? st.cameras.find((c) => c.name === "none") ?? { name: "none", version: 0 };
  return { robot_config_version: st.cachedConfigVersion ?? 0, camera: { name: camera.name, version: camera.version },
    targets: [], nodes: [], edges: [] };
}

const EMPTY: Track = { robot_config_version: 0, camera: { name: "none", version: 0 }, targets: [], nodes: [], edges: [] };

/** The project's track of an arm (default: the arm shown); an empty one when it has none (read only). */
export function trackOf(p: Project, arm: ArmId = useStore.getState().arm): Track {
  return p.tracks[arm] ?? EMPTY;
}

/** The open project's track of the arm shown, for components. */
export function useTrack(): Track | null {
  const project = useCompose((s) => s.project);
  const arm = useStore((s) => s.arm);
  return project ? trackOf(project, arm) : null;
}

/** Apply `fn` to the copy `p`'s track of the arm shown. A track is added by the first edit that puts
 * something in it, and dropped when it is left untouched-empty while the other arm has a track. */
function onTrack(p: Project, fn: (t: Track, p: Project) => void): void {
  const arm = useStore.getState().arm;
  const fresh = newTrack();
  const t = p.tracks[arm] ?? fresh;
  fn(t, p);
  const empty = !(t.nodes ?? []).length && !(t.edges ?? []).length && !(t.targets ?? []).length;
  const others = Object.keys(p.tracks).some((k) => k !== arm);
  if (empty && others && (!p.tracks[arm] || JSON.stringify({ ...t, robot_config_version: 0 }) === JSON.stringify({ ...fresh, robot_config_version: 0 }))) {
    delete p.tracks[arm];
  } else {
    p.tracks[arm] = t;
  }
}

// ── opening and saving ─────────────────────────────────────────────────

export function openProject(p: Project | null): void {
  externalEpoch++;
  lastAITurn = null;
  put({ project: p ? clone(p) : null, savedJson: p ? JSON.stringify(p) : null, past: [], future: [], dragStart: null,
    selection: null, multi: [], rangeEnd: null, playhead: null, playing: 0, ghostQ: null, ghostKey: null, plan: null,
    rev: get().rev + 1, planRev: -1 });
  schedulePlan();
}

export async function newProject(): Promise<void> {
  if (isDirty(get()) && !(await save())) return;
  const st = useStore.getState();
  const n = st.projects.filter((p) => p.name.startsWith("新工程")).length + 1;
  const p: Project = { schema_version: 2, id: uid(), name: `新工程 ${n}`, tracks: { [st.arm]: newTrack() }, updated_at: new Date().toISOString() };
  openProject(p);
  put({ savedJson: null });
  await save();
}

let lastAITurn: string | null = null;
let saving: Promise<boolean> | null = null;
let externalEpoch = 0;
let externalPlanRev = -1;
let saveTimer: ReturnType<typeof setTimeout> | undefined;

export async function save(keepalive = false): Promise<boolean> {
  if (isProjectLocked(get().project?.id)) return false;
  clearTimeout(saveTimer);
  if (saving) {
    if (!(await saving)) return false;
    return isDirty(get()) ? save(keepalive) : true;
  }
  const p = get().project;
  if (!p) return true;
  const epoch = externalEpoch;
  saving = (async () => {
    const saved = await saveProject(p, keepalive);
    if (!saved) return false;
    // An event or another opened project supersedes an older HTTP response.
    if (externalEpoch !== epoch || get().project?.id !== p.id) return true;
    if (get().project === p) put({ project: saved, savedJson: JSON.stringify(saved) });
    else put({ savedJson: JSON.stringify(saved) });
    return true;
  })();
  let ok: boolean;
  try { ok = await saving; }
  finally { saving = null; }
  // Switching projects must also flush edits made while the first save was in flight.
  return ok && isDirty(get()) && !get().dragStart ? save(keepalive) : ok;
}

/** Logic stays here; Lower only mounts/unmounts this lifecycle. */
export function startAutosave(): () => void {
  const changed = () => {
    clearTimeout(saveTimer);
    if (isDirty(get()) && !get().dragStart && !isProjectLocked(get().project?.id)) saveTimer = setTimeout(() => void save(), 1000);
  };
  const unsub = useCompose.subscribe((s, prev) => {
    if (s.project !== prev.project || s.dragStart !== prev.dragStart || s.savedJson !== prev.savedJson) changed();
  });
  const chat = useChat.subscribe((s, prev) => { if (s.history !== prev.history) changed(); });
  const tab = useStore.subscribe((s, prev) => {
    if (s.tab !== prev.tab && isDirty(get())) void save();
  });
  let flushed: Project | null = null;
  const flush = () => {
    const p = get().project;
    if (!p || isProjectLocked(p.id) || !isDirty(get()) || flushed === p) return;
    flushed = p;
    // Unload cannot wait for an earlier request's promise to run its continuation.
    if (saving) void saveProject(p, true);
    else void save(true);
  };
  const hidden = () => { if (document.visibilityState === "hidden") flush(); };
  addEventListener("pagehide", flush);
  addEventListener("beforeunload", flush);
  document.addEventListener("visibilitychange", hidden);
  changed();
  return () => {
    unsub(); tab(); chat(); clearTimeout(saveTimer);
    removeEventListener("pagehide", flush);
    removeEventListener("beforeunload", flush);
    document.removeEventListener("visibilitychange", hidden);
  };
}

/** One externally saved version is one undo step, retaining existing history and selection. */
export function receiveProject(p: Project, turnId: string | null = null): void {
  const s = get();
  if (s.project?.id !== p.id || JSON.stringify(s.project) === JSON.stringify(p)) return;
  externalEpoch++;
  clearTimeout(saveTimer);
  const t = trackOf(p);
  const exists = (sel: Sel) => sel.kind === "node" ? (t.nodes ?? []).some(n => n.id === sel.id) : (t.edges ?? []).some(e => e.id === sel.id);
  externalPlanRev = s.rev + 1;
  put({ project: clone(p), savedJson: JSON.stringify(p), past: turnId && lastAITurn === turnId ? s.past : [...s.past, s.project].slice(-HISTORY),
    future: [], dragStart: null, rev: externalPlanRev,
    selection: s.selection && exists(s.selection) ? s.selection : null, multi: s.multi.filter(exists),
    rangeEnd: (t.edges ?? []).some(e => e.id === s.rangeEnd) ? s.rangeEnd : null,
    playing: 0, ghostQ: null, ghostKey: null });
  lastAITurn = turnId;
  schedulePlan();
}

export function receiveDeletion(id: string): void {
  if (get().project?.id !== id) return;
  externalEpoch++;
  clearTimeout(saveTimer);
  openProject(null);
  useStore.getState().showToast("当前工程已被删除");
}

export const isDirty = (s: Compose) => !!s.project && s.savedJson !== JSON.stringify(s.project);

// ── editing ────────────────────────────────────────────────────────────

/** One undoable edit. `fn` changes a fresh copy of the track of the arm shown (and of the project). */
export function edit(fn: (t: Track, p: Project) => void): void {
  if (isProjectLocked(get().project?.id)) return;
  lastAITurn = null;
  const cur = get().project;
  if (!cur) return;
  const next = clone(cur);
  onTrack(next, fn);
  put({ project: next, past: [...get().past, cur].slice(-HISTORY), future: [], dragStart: null, rev: get().rev + 1 });
  schedulePlan();
}

/** Live change during a drag; `commit` makes the drag one undo step. */
export function transient(fn: (t: Track, p: Project) => void): void {
  if (isProjectLocked(get().project?.id)) return;
  lastAITurn = null;
  const cur = get().project;
  if (!cur) return;
  const next = clone(cur);
  onTrack(next, fn);
  if (JSON.stringify(next) === JSON.stringify(cur)) return; // e.g. a click on a node: no movement
  put({ project: next, dragStart: get().dragStart ?? cur, rev: get().rev + 1 });
  schedulePlan();
}

export function commit(): void {
  if (isProjectLocked(get().project?.id)) return;
  lastAITurn = null;
  const start = get().dragStart;
  if (!start) return;
  if (JSON.stringify(start) === JSON.stringify(get().project)) return put({ dragStart: null });
  put({ past: [...get().past, start].slice(-HISTORY), future: [], dragStart: null });
}

export function undo(): void {
  if (isProjectLocked(get().project?.id)) return;
  lastAITurn = null;
  const { past, project, future } = get();
  if (!past.length || !project) return;
  put({ project: past[past.length - 1], past: past.slice(0, -1), future: [project, ...future], dragStart: null, rev: get().rev + 1 });
  schedulePlan();
}

export function redo(): void {
  if (isProjectLocked(get().project?.id)) return;
  lastAITurn = null;
  const { past, project, future } = get();
  if (!future.length || !project) return;
  put({ project: future[0], past: [...past, project], future: future.slice(1), dragStart: null, rev: get().rev + 1 });
  schedulePlan();
}

// ── chain helpers ──────────────────────────────────────────────────────

/** Nodes in chain order when the canvas is one chain; otherwise null. */
export function chainOrder(p: Track): Node[] | null {
  const nodes = p.nodes ?? [];
  const edges = p.edges ?? [];
  if (!nodes.length) return null;
  const out = new Map(edges.map((e) => [e.from, e]));
  const hasIn = new Set(edges.map((e) => e.to));
  const starts = nodes.filter((n) => !hasIn.has(n.id));
  if (starts.length !== 1) return null;
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const order: Node[] = [starts[0]];
  let cur = starts[0].id;
  while (out.has(cur) && order.length <= nodes.length) {
    cur = out.get(cur)!.to;
    order.push(byId.get(cur)!);
  }
  return order.length === nodes.length ? order : null;
}

/** First and last node of the chain always stop (data doc, Node.stop). */
export function isEnd(p: Track, nodeId: string): boolean {
  const edges = p.edges ?? [];
  return !edges.some((e) => e.to === nodeId) || !edges.some((e) => e.from === nodeId);
}

/** Whether a new edge from → to keeps the canvas a single chain (user doc: 不合规的连线拉不出来). */
export function canConnect(p: Track, from: string, to: string): boolean {
  if (from === to) return false;
  const edges = p.edges ?? [];
  if (edges.some((e) => e.from === from) || edges.some((e) => e.to === to)) return false;
  // walking forward from `to` must not reach `from`
  const out = new Map(edges.map((e) => [e.from, e.to]));
  let cur: string | undefined = to;
  for (let i = 0; cur && i <= edges.length; i++) {
    if (cur === from) return false;
    cur = out.get(cur);
  }
  return true;
}

// ── canvas layout ──────────────────────────────────────────────────────

export const GRID = 20; // px, nodes snap to this
const GAP_X = 320; // px between nodes laid out in a row (room for the line and its label)
const GAP_Y = 200; // px, nodes that are not in the chain go below it
const snap = (v: number) => Math.round(v / GRID) * GRID;

/** Where a new node goes: to the right of the rightmost node, on the row of the chain's last node. */
export function nextSlot(p: Track): [number, number] {
  const nodes = p.nodes ?? [];
  if (!nodes.length) return [0, 0];
  const order = chainOrder(p);
  const last = order ? order[order.length - 1] : nodes[nodes.length - 1];
  const right = Math.max(...nodes.map((n) => n.canvas_xy?.[0] ?? 0));
  return [snap(right + GAP_X), snap(last.canvas_xy?.[1] ?? 0)];
}

export function snapXY(x: number, y: number): [number, number] {
  return [snap(x), snap(y)];
}

/** "整理": the chain in one row in order, anything not in it on a row below. One undo step. */
export function arrange(): void {
  const project = get().project;
  if (!project) return;
  const p = trackOf(project);
  const edges = p.edges ?? [];
  // walk every piece of chain from its start, so a broken canvas still lines up piece by piece
  const out = new Map(edges.map((e) => [e.from, e.to]));
  const hasIn = new Set(edges.map((e) => e.to));
  const placed = new Map<string, [number, number]>();
  let col = 0;
  for (const n of p.nodes ?? []) {
    if (hasIn.has(n.id) || !out.has(n.id)) continue;
    for (let cur: string | undefined = n.id; cur && !placed.has(cur); cur = out.get(cur)) placed.set(cur, [col++ * GAP_X, 0]);
  }
  let loose = 0;
  for (const n of p.nodes ?? []) if (!placed.has(n.id)) placed.set(n.id, [loose++ * GAP_X, GAP_Y]);
  edit((d) => { d.nodes = (d.nodes ?? []).map((n) => ({ ...n, canvas_xy: placed.get(n.id)! })); });
}

export function addEdge(from: string, to: string): void {
  const p = get().project;
  if (!p || !canConnect(trackOf(p), from, to)) return;
  const id = uid();
  edit((d) => { d.edges = [...(d.edges ?? []), { id, from, to, type: "joint", duration: DEFAULT_DURATION }]; });
  put({ selection: { kind: "edge", id } });
}

export function addNode(n: Omit<Node, "id">): string {
  const id = uid();
  edit((d) => { d.nodes = [...(d.nodes ?? []), { ...n, id }]; });
  select([]);
  return id;
}

// ── selection, copy and paste ──────────────────────────────────────────

/** Select these things on the canvas (none, one or several). */
export function select(list: Sel[]): void {
  put({ selection: list.length === 1 ? list[0] : null, multi: list.length > 1 ? list : [], rangeEnd: null });
}

/** Everything selected. A single selection set elsewhere (timeline) wins over an older multi-selection. */
export function selected(s: Pick<Compose, "selection" | "multi"> = get()): Sel[] {
  return s.selection ? [s.selection] : s.multi;
}

/** Delete everything selected, with the edges of deleted nodes. One undo step. */
export function removeSelected(): void {
  const sel = selected();
  if (!sel.length) return;
  const nodes = new Set(sel.filter((x) => x.kind === "node").map((x) => x.id));
  const edges = new Set(sel.filter((x) => x.kind === "edge").map((x) => x.id));
  edit((d) => {
    d.nodes = (d.nodes ?? []).filter((n) => !nodes.has(n.id));
    d.edges = (d.edges ?? []).filter((e) => !edges.has(e.id) && !nodes.has(e.from) && !nodes.has(e.to));
  });
  select([]);
}

// Copied nodes live here, not in the system clipboard: they survive opening another project, not a reload.
let clipboard: Node[] = [];
export const hasClipboard = () => clipboard.length > 0;

/** A copy of a node: new id, "副本" after the name, no edges (user doc: 副本不带连线). */
export function copyOf(n: Node, xy: [number, number]): Node {
  return { ...structuredClone(n), id: uid(), name: `${n.name} 副本`, canvas_xy: xy };
}

/** Copy these nodes, or the selected ones. Returns how many were copied. */
export function copyNodes(ids?: string[]): number {
  const want = new Set(ids ?? selected().filter((x) => x.kind === "node").map((x) => x.id));
  const p = get().project;
  const nodes = (p ? trackOf(p).nodes ?? [] : []).filter((n) => want.has(n.id));
  if (nodes.length) clipboard = structuredClone(nodes);
  return nodes.length;
}

/** Paste the copied nodes with their top-left corner at `at`, keeping their layout without opening properties. One undo step. */
export function pasteNodes(at: [number, number]): void {
  if (!get().project || !clipboard.length) return;
  const x0 = Math.min(...clipboard.map((n) => n.canvas_xy?.[0] ?? 0));
  const y0 = Math.min(...clipboard.map((n) => n.canvas_xy?.[1] ?? 0));
  const copies = clipboard.map((n) => copyOf(n, snapXY(at[0] + (n.canvas_xy?.[0] ?? 0) - x0, at[1] + (n.canvas_xy?.[1] ?? 0) - y0)));
  edit((d) => { d.nodes = [...(d.nodes ?? []), ...copies]; });
  select([]);
}

// Two nodes at the same place: the edge between them is a stay, the arm stands still for its duration
// (shared/planner/plan.py HOLD_Q / HOLD_LENGTH), e.g. while the gripper opens or closes there.
export const STAY_Q = 0.01; // rad, largest joint difference
export const STAY_LENGTH = 0.002; // m, camera position difference
export const GRIPPER_STEP_DURATION = 2.0; // s, a new stay for the gripper

export function samePlace(a: Node, b: Node): boolean {
  if (a.q.length !== b.q.length || a.q.some((v, i) => Math.abs(v - b.q[i]) > STAY_Q)) return false;
  return Math.hypot(...a.pose.pos.map((v, i) => v - b.pose.pos[i])) <= STAY_LENGTH;
}

/** The edge stands still (its two nodes are the same place). */
export function isStay(p: Track, e: Edge): boolean {
  const a = p.nodes?.find((n) => n.id === e.from);
  const b = p.nodes?.find((n) => n.id === e.to);
  return !!a && !!b && samePlace(a, b);
}

/** A node at the arm's current pose, joined after the last node of the chain (when the canvas is one
 * chain) so a long shot is recorded by just adding poses in order; at the same place as that node the
 * new edge is a stay of GRIPPER_STEP_DURATION. Selected afterwards, so its gripper can be set. Needs a
 * live status (the caller disables itself without one). */
export function addNodeFromArm(xy?: [number, number]): void {
  const project = get().project;
  const st = useStore.getState().status;
  if (!project || !st) return;
  const p = trackOf(project);
  const order = chainOrder(p);
  const tail = order ? order[order.length - 1] : undefined;
  const id = uid();
  const node: Node = { id, name: `节点 ${(p.nodes ?? []).length + 1}`, q: [...st.q] as Node["q"], pose: structuredClone(st.camera_pose),
    thumb: captureThumbnail() ?? undefined, reproduce: "joint", stop: false, dwell: 0, canvas_xy: xy ?? nextSlot(p),
    gripper: armGripper(st, tail) };
  edit((d) => {
    d.nodes = [...(d.nodes ?? []), node];
    if (tail) d.edges = [...(d.edges ?? []), { id: uid(), from: tail.id, to: id, type: "joint",
      duration: samePlace(tail, node) ? GRIPPER_STEP_DURATION : DEFAULT_DURATION }];
  });
  select([{ kind: "node", id }]);
}

/** The gripper a node records from the arm, only on an arm with a gripper: what the board last sent
 * it (RobotStatus.gripper_closure), else the last command from this page, else the previous node's. */
function armGripper(st: RobotStatus, prev?: Node): number | null {
  if (!st.gripper_available) return null;
  return st.gripper_closure ?? lastClosure() ?? prev?.gripper ?? 0;
}

/** "用当前姿态更新": the node takes the arm's current joint angles and camera pose, and the gripper
 * value the board last sent when it knows one (otherwise the node keeps its own). */
export function updateNodeFromArm(id: string): void {
  const st = useStore.getState().status;
  const g = st?.gripper_available ? st.gripper_closure ?? lastClosure() : null;
  if (st) updateNode(id, {
    q: [...st.q] as Node["q"], pose: structuredClone(st.camera_pose), thumb: captureThumbnail() ?? undefined,
    ...(g != null ? { gripper: g } : {}),
  });
}

/** "原地夹紧 / 原地张开": a copy of the node at the same place with the gripper at `closure` (default:
 * the other way), put right after it in the chain; the stay between them is GRIPPER_STEP_DURATION and
 * the gripper moves linearly over it. Nodes to the right make room. One undo step; the copy is selected. */
export function addGripperStep(nodeId: string, closure?: number): void {
  const project = get().project;
  const p = project ? trackOf(project) : null;
  const n = p?.nodes?.find((x) => x.id === nodeId);
  if (!p || !n) return;
  const to = closure ?? ((n.gripper ?? 0) >= 0.5 ? 0 : 1);
  const id = uid();
  const [x, y] = n.canvas_xy ?? [0, 0];
  const copy: Node = { ...structuredClone(n), id, name: `${n.name} · ${to >= 0.5 ? "夹紧" : "张开"}`, stop: false, dwell: 0,
    gripper: to, canvas_xy: [x + GAP_X, y] };
  edit((d) => {
    d.nodes = [...(d.nodes ?? []).map((m) => {
      const [mx, my] = m.canvas_xy ?? [0, 0];
      return mx > x ? { ...m, canvas_xy: [mx + GAP_X, my] as [number, number] } : m;
    }), copy];
    d.edges = [...(d.edges ?? []).map((e) => (e.from === nodeId ? { ...e, from: id } : e)),
      { id: uid(), from: nodeId, to: id, type: "joint" as const, duration: GRIPPER_STEP_DURATION }];
  });
  select([{ kind: "node", id }]);
}

/** Change an edge's route type. Orbit needs a target point: says so and returns false when there is none. */
export function setEdgeType(id: string, type: Edge["type"]): boolean {
  const project = get().project;
  const p = project ? trackOf(project) : null;
  const e = p?.edges?.find((x) => x.id === id);
  if (!p || !e) return false;
  const targets = p.targets ?? [];
  if (type === "orbit" && !e.target_id && !targets.length) {
    useStore.getState().showToast("先在下面加一个目标点");
    return false;
  }
  updateEdge(id, { type, target_id: type === "orbit" ? e.target_id ?? targets[0].id : null });
  return true;
}

export function updateNode(id: string, patch: Partial<Node>): void {
  edit((d) => { d.nodes = (d.nodes ?? []).map((n) => (n.id === id ? { ...n, ...patch } : n)); });
}

export function updateEdge(id: string, patch: Partial<Edge>): void {
  edit((d) => { d.edges = (d.edges ?? []).map((e) => (e.id === id ? { ...e, ...patch } : e)); });
}

export function addTarget(name: string, pos: [number, number, number]): void {
  edit((d) => { d.targets = [...(d.targets ?? []), { id: uid(), name, pos }]; });
}

export function updateTarget(id: string, patch: Partial<Target>): void {
  edit((d) => { d.targets = (d.targets ?? []).map((t) => (t.id === id ? { ...t, ...patch } : t)); });
}

export function removeTarget(id: string): void {
  edit((d) => { d.targets = (d.targets ?? []).filter((t) => t.id !== id); });
}

/** Even split (user doc §1): the movement time of the chosen edges, shared by path length. */
export function evenSplit(edgeIds: string[], total: number): void {
  const lengths = new Map((get().plan?.intervals ?? []).map((iv) => [`${iv.from}>${iv.to}`, iv.length]));
  const project = get().project;
  if (!project) return;
  const p = trackOf(project);
  const chosen = (p.edges ?? []).filter((e) => edgeIds.includes(e.id));
  const sum = chosen.reduce((a, e) => a + (lengths.get(`${e.from}>${e.to}`) ?? 0), 0);
  if (sum <= 0 || total <= 0) return;
  edit((d) => {
    d.edges = (d.edges ?? []).map((e) => {
      if (!edgeIds.includes(e.id)) return e;
      const l = lengths.get(`${e.from}>${e.to}`) ?? 0;
      return { ...e, duration: Math.max(0.1, (total * l) / sum) };
    });
  });
}

// ── planning ───────────────────────────────────────────────────────────

let timer: ReturnType<typeof setTimeout> | undefined;

// Cache changes invalidate in-flight answers just like project edits.
useStore.subscribe((st, prev) => {
  // another arm can bring the same config version number: the model counts too, and a ghost pose
  // of the old arm (a key pose, with or without a project open) must not be drawn on the new one
  const otherArm = st.robotConfig?.mjcf !== prev.robotConfig?.mjcf;
  if (otherArm && (get().ghostQ || get().ghostKey)) put({ ghostQ: null, ghostKey: null });
  const p = get().project;
  if (st.arm !== prev.arm) {
    // another track: nothing selected on it yet, and the plan of the old one is gone
    put({ selection: null, multi: [], rangeEnd: null, playhead: null, playing: 0, plan: null, rev: get().rev + 1 });
    if (p) schedulePlan();
    return;
  }
  if (!p) return;
  const camName = trackOf(p, st.arm).camera.name;
  const cameraVersion = (s: typeof st) => s.cameras.find((c) => c.name === camName)?.version;
  if (st.cachedConfigVersion === prev.cachedConfigVersion && cameraVersion(st) === cameraVersion(prev) && !otherArm) return;
  put({ rev: get().rev + 1 });
  schedulePlan();
});

export function schedulePlan(): void {
  clearTimeout(timer);
  put({ planning: !!get().project });
  timer = setTimeout(runPlan, PLAN_DELAY);
}

// The last plan of each arm's track. Switching arms plans again, and every plan gets a new trajectory
// id: switching back to an arm whose track, config and camera did not change reuses its plan, so the
// trajectory already uploaded to that board still counts as this version.
const lastPlans = new Map<ArmId, { key: string; plan: PlanResult }>();

function planKey(p: Project, arm: ArmId): string {
  const st = useStore.getState();
  const t = p.tracks[arm];
  const cam = st.cameras.find((c) => c.name === t?.camera.name);
  return JSON.stringify([p.id, t, st.cachedConfigVersion, st.robotConfig?.mjcf, cam?.version]);
}

/** The trajectory id of the plan of this arm's track as the open project has it now; null when there is
 *  none. For the arm shown that is the valid plan, for the other one the last plan made while it was shown. */
export function planTrajId(arm: ArmId): string | null {
  const p = get().project;
  if (!p?.tracks[arm]) return null;
  if (arm === useStore.getState().arm) return validPlan()?.trajectory?.id ?? null;
  const kept = lastPlans.get(arm);
  if (!kept) return null;
  const [id, track] = JSON.parse(kept.key) as [string, unknown];
  return id === p.id && JSON.stringify(track) === JSON.stringify(p.tracks[arm]) ? kept.plan.trajectory?.id ?? null : null;
}

async function runPlan(): Promise<void> {
  const p = get().project;
  const rev = get().rev;
  const arm = useStore.getState().arm;
  const t = p?.tracks[arm];
  if (!p || !t || (t.nodes ?? []).length < 2 || !(t.edges ?? []).length) return put({ plan: null, planRev: rev, planning: false });
  const kept = lastPlans.get(arm);
  if (kept && kept.key === planKey(p, arm)) return put({ plan: kept.plan, planRev: rev, planning: false });
  put({ planning: true });
  const r = await planProject(p);
  if (get().rev !== rev) return; // the project changed meanwhile: drop the whole answer (a newer plan is scheduled)
  if (!r) return put({ plan: null, planRev: rev, planning: false });
  // the plan and what it writes back go in together, as one update
  const next = writeBack(get().project!, arm, r);
  const planRev = next ? rev + 1 : rev;
  put({ plan: r, planRev, rev: planRev, planning: false, ...(next ? { project: next, ...((externalPlanRev === rev || isProjectLocked(get().project?.id)) ? { savedJson: JSON.stringify(next) } : {}) } : {}) });
  if (r.ok) lastPlans.set(arm, { key: planKey(get().project!, arm), plan: r });
}

/** The project with lengthened durations and recomputed node q/pose, or null when nothing changes. */
function writeBack(project: Project, arm: ArmId, r: PlanResult): Project | null {
  const p = project.tracks[arm];
  if (!p) return null;
  let changed = false;
  const dur = new Map((r.intervals ?? []).map((iv) => [`${iv.from}>${iv.to}`, iv.duration]));
  const edges = (p.edges ?? []).map((e) => {
    const d = dur.get(`${e.from}>${e.to}`);
    if (d !== undefined && d > e.duration + 1e-6) {
      changed = true;
      return { ...e, duration: d };
    }
    return e;
  });
  const sol = new Map((r.nodes ?? []).map((s) => [s.node_id, s]));
  const nodes = (p.nodes ?? []).map((n) => {
    const s = sol.get(n.id);
    if (!s) return n;
    const same = s.q.every((v, i) => Math.abs(v - n.q[i]) < 1e-9)
      && s.pose.pos.every((v, i) => Math.abs(v - n.pose.pos[i]) < 1e-9)
      && Math.abs(s.pose.quat.w - n.pose.quat.w) < 1e-9 && Math.abs(s.pose.quat.x - n.pose.quat.x) < 1e-9
      && Math.abs(s.pose.quat.y - n.pose.quat.y) < 1e-9 && Math.abs(s.pose.quat.z - n.pose.quat.z) < 1e-9;
    if (same) return n;
    changed = true;
    return { ...n, q: s.q, pose: s.pose };
  });
  return changed ? { ...project, tracks: { ...project.tracks, [arm]: { ...p, edges, nodes } } } : null;
}

/** The plan of the current project version, ready to upload; null while planning, stale or failed. */
export function validPlan(s: Compose = get()): PlanResult | null {
  return s.plan && s.plan.ok && s.plan.trajectory && s.planRev === s.rev && !s.planning ? s.plan : null;
}

// ── reading the plan ───────────────────────────────────────────────────

/** Joint angles of the planned trajectory at time t (nearest sample). */
export function trajectoryAt(t: number): number[] | null {
  const tr = get().plan?.trajectory;
  if (!tr) return null;
  const i = Math.max(0, Math.min(tr.q.length - 1, Math.round(t / tr.dt)));
  return tr.q[i];
}

export function totalTime(r: PlanResult | null): number | null {
  const tr = r?.trajectory;
  return tr ? (tr.q.length - 1) * tr.dt : null;
}

// ── ghost playback (timeline transport) ─────────────────────────────────
// Plays the planned trajectory on the ghost arm in real time, forwards or backwards. Preview
// only: nothing is sent to the Pi.

let lastFrame = 0;

function tick(now: number): void {
  const { playing, playhead, plan } = get();
  const total = totalTime(plan);
  if (!playing || total === null) return put({ playing: 0 });
  const dt = lastFrame ? (now - lastFrame) / 1000 : 0;
  lastFrame = now;
  const t = Math.max(0, Math.min(total, (playhead ?? 0) + playing * dt));
  const atEnd = (playing > 0 && t >= total) || (playing < 0 && t <= 0);
  put({ playhead: t, ghostQ: null, ghostKey: null, playing: atEnd ? 0 : playing });
  if (!atEnd) requestAnimationFrame(tick);
}

/** Start playing the ghost forwards (1) or backwards (-1); from the far end if already there. */
export function play(dir: 1 | -1): void {
  const total = totalTime(get().plan);
  if (total === null) return;
  let t = get().playhead ?? (dir > 0 ? 0 : total);
  if (dir > 0 && t >= total) t = 0;
  if (dir < 0 && t <= 0) t = total;
  const wasPlaying = get().playing !== 0;
  put({ playhead: t, playing: dir, ghostQ: null, ghostKey: null });
  if (!wasPlaying) {
    lastFrame = 0;
    requestAnimationFrame(tick);
  }
}

export function pausePlayback(): void {
  put({ playing: 0 });
}

/** Jump the playhead (and stop playing). */
export function seek(t: number): void {
  const total = totalTime(get().plan) ?? 0;
  put({ playhead: Math.max(0, Math.min(total, t)), playing: 0, ghostQ: null, ghostKey: null });
}

// ── project library (6b) ────────────────────────────────────────────────

/** base, or base（1）, base（2）… whichever no project has yet. */
export function uniqueName(base: string): string {
  const names = new Set([...useStore.getState().projects.map((p) => p.name), get().project?.name ?? ""]);
  if (!names.has(base)) return base;
  for (let n = 1; ; n++) if (!names.has(`${base}（${n}）`)) return `${base}（${n}）`;
}

/** A copy under a new id; it is saved to the Mac cache and opened when `open` is set. */
async function saveCopy(p: Project, name: string, open: boolean): Promise<boolean> {
  const copy: Project = { ...structuredClone(p), id: uid(), name, updated_at: new Date().toISOString() };
  const saved = await saveProject(copy);
  if (saved && open) openProject(saved);
  return !!saved;
}

export const copyProject = (p: Project) => saveCopy(p, uniqueName(`${p.name} 副本`), false);

export async function saveAs(name: string): Promise<boolean> {
  const p = get().project;
  return p ? saveCopy(p, uniqueName(name), true) : false;
}

export async function renameProject(p: Project, name: string): Promise<void> {
  if (get().project?.id === p.id) {
    edit((_, d) => { d.name = name; });
    await save();
  } else {
    await saveProject({ ...p, name });
  }
}

export async function removeProject(id: string): Promise<void> {
  if (!(await deleteProject(id))) return;
  if (get().project?.id === id) openProject(null);
}

/** Import a project file: a duplicate id becomes a new project named …（1） (user doc, 保存和同步). */
export async function importProject(text: string): Promise<void> {
  const toast = useStore.getState().showToast;
  let p: Project;
  try {
    p = JSON.parse(text) as Project;
    // a v2 project has tracks; an older one (v1) has camera and nodes, and the Mac reads it as track A
    const v1 = p as unknown as { camera?: unknown; nodes?: unknown };
    if (typeof p.id !== "string" || typeof p.name !== "string" || !(p.tracks ? typeof p.tracks === "object" : v1.camera && Array.isArray(v1.nodes ?? []))) throw new Error();
  } catch {
    return toast("这不是工程文件");
  }
  if (isDirty(get()) && !(await save())) return;
  const taken = useStore.getState().projects.some((x) => x.id === p.id) || get().project?.id === p.id;
  if (taken) p = { ...p, id: uid(), name: uniqueName(p.name) };
  const saved = await saveProject(p);
  if (!saved) return; // the service said why (e.g. the file does not match the project format)
  openProject(saved);
  toast(taken ? `已作为新工程导入：${saved.name}` : `已导入：${saved.name}`, false);
}

export function exportProject(): void {
  const p = get().project;
  if (!p) return;
  const url = URL.createObjectURL(new Blob([JSON.stringify(p, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `${p.name}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
