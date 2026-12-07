// The open project, its edit history, selection, playhead, and the plan.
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
import type { Edge, Node, PlanResult, Project, ProjectTrack, Target } from "../contracts";
import { deleteProject, planProject, saveProject } from "./local";
import { isProjectLocked, useChat } from "./chat";
import { projectOpenings, restoreProjectOpenings, setNodeOpening, useGrippers } from "./gripperData";
import { type Arm, useStore } from "./store";

const PLAN_DELAY = 150; // ms after the last change
const HISTORY = 200; // undo steps kept
export const DEFAULT_BLANK_DURATION = 1.0; // s
export const DEFAULT_DURATION = 3.0; // s, for a new edge

export type Sel = { kind: "node" | "edge"; id: string };
export type Selection = Sel | null;

export const EDIT_TRACKS = [1, 2] as const;
const LEGACY_TRACKS_KEY = "rebot-cine.dual-timeline";
const OPEN_PROJECT_KEY = "rebot-cine.open-project";

function trackData(p: ProjectTrack): ProjectTrack {
  return { robot_config_version: p.robot_config_version, camera: p.camera,
    targets: p.targets ?? [], nodes: p.nodes ?? [], edges: p.edges ?? [], start_offset: p.start_offset ?? 0 };
}

function emptyTrack(arm: Arm): ProjectTrack {
  const status = useStore.getState().armStatuses[arm];
  return { robot_config_version: status?.robot_config_version ?? 0, camera: status?.camera ?? { name: "none", version: 0 },
    targets: [], nodes: [], edges: [], start_offset: 0 };
}

function withTracks(p: Project, first: ProjectTrack, second: ProjectTrack | null): Project {
  return { id: p.id, name: p.name, schema_version: 1, updated_at: p.updated_at,
    ...trackData(first), arm2: second ? trackData(second) : null };
}

/** The editor shows the selected track at the root; the inactive track stays on the same object. */
function swapTracks(p: Project): Project {
  return withTracks(p, p.arm2 ?? emptyTrack(2), p);
}

function projectView(p: Project, arm: Arm): Project {
  const other = p.arm2 ?? (useStore.getState().dualSim ? emptyTrack(2) : null);
  const document = withTracks(p, p, other);
  return arm === 2 ? swapTracks(document) : document;
}

/** Always use the first arm at the root when exchanging or saving the whole document. */
function projectDocument(p: Project, arm: Arm): Project {
  return arm === 2 ? swapTracks(p) : withTracks(p, p, p.arm2 ?? null);
}

function rememberOpenProject(id: string | null): void {
  try {
    if (id) localStorage.setItem(OPEN_PROJECT_KEY, id);
    else localStorage.removeItem(OPEN_PROJECT_KEY);
  } catch { /* browser storage is optional */ }
}

interface UploadedTrack {
  trajectoryId: string;
  key: string;
  startQ?: number[];
}

interface Compose {
  project: Project | null;
  uploadedTracks: Partial<Record<Arm, UploadedTrack>>;
  editArm: Arm;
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
  project: null, uploadedTracks: {}, editArm: 1, savedJson: null, past: [], future: [], dragStart: null, selection: null, multi: [], rangeEnd: null,
  playhead: null, playing: 0, ghostQ: null, ghostKey: null, plan: null, planning: false, rev: 0, planRev: -1,
}));

const get = useCompose.getState;
const put = useCompose.setState;
export const uid = () => crypto.randomUUID();
const clone = (p: Project): Project => structuredClone(p);

// ── opening and saving ─────────────────────────────────────────────────

export function openProject(p: Project | null, requestedArm = get().editArm): void {
  const arm = useStore.getState().dualSim ? requestedArm : 1;
  externalEpoch++;
  lastAITurn = null;
  rememberOpenProject(p?.id ?? null);
  put({ editArm: arm, project: p ? projectView(clone(p), arm) : null,
    savedJson: p ? JSON.stringify(projectDocument(p, 1)) : null, past: [], future: [], dragStart: null,
    selection: null, multi: [], rangeEnd: null, playhead: null, playing: 0, ghostQ: null, ghostKey: null, plan: null,
    rev: get().rev + 1, planRev: -1 });
  schedulePlan();
}

type LegacyTrack = { projectId: string | null; offset: number };

/** Recover an existing project, or import the old browser pair once as a single copy. */
export async function restoreEditTracks(): Promise<void> {
  if (get().project) return;
  const { projects, dualSim, showToast } = useStore.getState();
  let last: string | null;
  let old: Partial<Record<Arm, LegacyTrack>> | null;
  try {
    last = localStorage.getItem(OPEN_PROJECT_KEY);
    old = JSON.parse(localStorage.getItem(LEGACY_TRACKS_KEY) ?? "null");
  } catch { return; }
  const saved = last ? projects.find((p) => p.id === last) : null;
  if (saved) { openProject(saved, 1); return; }
  if (!dualSim || !old) return;
  const track1 = projects.find((p) => p.id === old?.[1]?.projectId);
  const track2 = projects.find((p) => p.id === old?.[2]?.projectId);
  if (!track1 && !track2) return;
  if (track1?.arm2 || (track1 && !track2 && !(old[1]?.offset ?? 0))) { openProject(track1, 1); return; }
  if (track2?.arm2 && !track1) { openProject(track2, 1); return; }

  const oldTrack = (p: Project | undefined, arm: Arm): ProjectTrack => {
    const value = old?.[arm]?.offset;
    const start_offset = typeof value === "number" && Number.isFinite(value) ? Math.max(0, Math.min(3600, value)) : 0;
    return { ...(p ? trackData(p) : emptyTrack(arm)), start_offset };
  };
  const source = track1 ?? track2!;
  const combined = withTracks({ ...source, id: uid(), name: uniqueName(source.name + "（双机械臂）") },
    oldTrack(track1, 1), oldTrack(track2, 2));
  const merged = await saveProject(combined, false, 1);
  if (!merged) return;
  try { localStorage.removeItem(LEGACY_TRACKS_KEY); } catch { /* optional */ }
  if (!get().project) {
    openProject(merged, 1);
    showToast("旧轨道已另存为一个双机械臂工程", false);
  }
}

export function switchEditTrack(arm: Arm): boolean {
  if (get().editArm === arm) return true;
  if (!useStore.getState().dualSim) return false;
  if (get().dragStart) commit();
  const s = get();
  put({ editArm: arm, project: s.project ? swapTracks(s.project) : null,
    past: s.past.map(swapTracks), future: s.future.map(swapTracks), dragStart: null,
    selection: null, multi: [], rangeEnd: null, playing: 0, ghostQ: null, ghostKey: null, plan: null,
    rev: s.rev + 1, planRev: -1 });
  schedulePlan();
  return true;
}

export function setTrackOffset(arm: Arm, offset: number): void {
  const s = get();
  if (!s.project || !Number.isFinite(offset) || isProjectLocked(s.project.id)) return;
  const start_offset = Math.max(0, Math.min(3600, offset));
  if (start_offset === (projectForTrack(arm, s)?.start_offset ?? 0)) return;
  const p = s.project;
  const project = arm === s.editArm ? { ...p, start_offset }
    : { ...p, arm2: { ...(p.arm2 ?? emptyTrack(arm)), start_offset } };
  put({ project, past: [...s.past, p].slice(-HISTORY), future: [] });
  if (s.playhead !== null && s.playhead > previewLength()) seek(s.playhead);
}

export function projectForTrack(arm: Arm, s: Pick<Compose, "editArm" | "project">): Project | null {
  if (!s.project) return null;
  return arm === s.editArm ? s.project : swapTracks(s.project);
}

// A replan may create a different trajectory ID without changing the uploaded track.
function trackPlaybackKey(project: Project, arm: Arm): string {
  const nodes = (project.nodes ?? []).map(({ id, q, pose, reproduce, stop, dwell }) => [id, q, pose, reproduce, stop, dwell]);
  const values = useGrippers.getState().projects[project.id]?.[arm];
  const openings = (project.nodes ?? []).map((node) => values?.[node.id] ?? null);
  return JSON.stringify([project.id, project.robot_config_version, project.camera, nodes, project.edges ?? [], project.targets ?? [], openings]);
}

export function rememberTrackUpload(arm: Arm, project: Project, trajectoryId: string, startQ: number[]): void {
  const upload = { trajectoryId, key: trackPlaybackKey(project, arm), startQ };
  put((s) => ({ uploadedTracks: { ...s.uploadedTracks, [arm]: upload } }));
}

export function matchingTrackUpload(project: Project | null, upload: UploadedTrack | undefined, arm: Arm): string | undefined {
  return project && upload && trackPlaybackKey(project, arm) === upload.key ? upload.trajectoryId : undefined;
}

/** Do not depend on which arm happens to be selected for remote control. */
export function editorArm(): Arm {
  const st = useStore.getState();
  return st.dualSim ? get().editArm : st.arm;
}

function editorStatus() {
  const st = useStore.getState();
  const arm = editorArm();
  const status = st.armStatuses[arm];
  return st.armConnections[arm]?.state === "online" && status?.state !== "DISCONNECTED" ? status : null;
}

export async function newProject(): Promise<void> {
  if (isDirty(get()) && !(await save())) return;
  const st = useStore.getState();
  const camera = editorStatus()?.camera ?? { name: "none", version: 0 };
  const n = st.projects.filter((p) => p.name.startsWith("新工程")).length + 1;
  const p: Project = {
    schema_version: 1, id: uid(), name: `新工程 ${n}`, robot_config_version: editorStatus()?.robot_config_version ?? st.cachedConfigVersion ?? 0,
    camera: { name: camera.name, version: camera.version }, targets: [], nodes: [], edges: [],
    updated_at: new Date().toISOString(),
  };
  if (st.dualSim) {
    Object.assign(p, emptyTrack(1));
    p.arm2 = emptyTrack(2);
  }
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
  const { project: p, editArm } = get();
  if (!p) return true;
  const document = projectDocument(p, editArm);
  const snapshot = JSON.stringify(document);
  const epoch = externalEpoch;
  saving = (async () => {
    const saved = await saveProject(document, keepalive, editArm);
    if (!saved) return false;
    // A late save cannot replace a newer edit or a project opened in the meantime.
    const current = get();
    if (externalEpoch !== epoch || current.project?.id !== p.id) return true;
    const savedJson = JSON.stringify(projectDocument(saved, 1));
    if (JSON.stringify(projectDocument(current.project, current.editArm)) === snapshot) {
      put({ project: projectView(saved, current.editArm), savedJson });
    } else {
      put({ savedJson });
    }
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
  let flushed: Project | null = null;
  const flush = () => {
    const p = get().project;
    if (!p || isProjectLocked(p.id) || !isDirty(get()) || flushed === p) return;
    flushed = p;
    // Unload cannot wait for an earlier request's promise to run its continuation.
    if (saving) void saveProject(projectDocument(p, get().editArm), true, get().editArm);
    else void save(true);
  };
  const hidden = () => { if (document.visibilityState === "hidden") flush(); };
  addEventListener("pagehide", flush);
  addEventListener("beforeunload", flush);
  document.addEventListener("visibilitychange", hidden);
  changed();
  return () => {
    unsub(); chat(); clearTimeout(saveTimer);
    removeEventListener("pagehide", flush);
    removeEventListener("beforeunload", flush);
    document.removeEventListener("visibilitychange", hidden);
  };
}

/** One externally saved version is one undo step, retaining existing history and selection. */
export function receiveProject(p: Project, turnId: string | null = null): void {
  const s = get();
  const savedJson = JSON.stringify(projectDocument(p, 1));
  if (s.project?.id !== p.id || JSON.stringify(projectDocument(s.project, s.editArm)) === savedJson) return;
  p = projectView(clone(p), s.editArm);
  externalEpoch++;
  clearTimeout(saveTimer);
  const exists = (sel: Sel) => sel.kind === "node" ? (p.nodes ?? []).some(n => n.id === sel.id) : (p.edges ?? []).some(e => e.id === sel.id);
  externalPlanRev = s.rev + 1;
  put({ project: p, savedJson, past: turnId && lastAITurn === turnId ? s.past : [...s.past, s.project].slice(-HISTORY),
    future: [], dragStart: null, rev: externalPlanRev,
    selection: s.selection && exists(s.selection) ? s.selection : null, multi: s.multi.filter(exists),
    rangeEnd: (p.edges ?? []).some(e => e.id === s.rangeEnd) ? s.rangeEnd : null,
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

export const isDirty = (s: Compose) => !!s.project && s.savedJson !== JSON.stringify(projectDocument(s.project, s.editArm));

// ── editing ────────────────────────────────────────────────────────────

/** One undoable edit. `fn` changes a fresh copy of the project. */
export function edit(fn: (p: Project) => void): void {
  if (isProjectLocked(get().project?.id)) return;
  lastAITurn = null;
  const cur = get().project;
  if (!cur) return;
  const next = clone(cur);
  fn(next);
  put({ project: next, past: [...get().past, cur].slice(-HISTORY), future: [], dragStart: null, rev: get().rev + 1 });
  schedulePlan();
}

/** Live change during a drag; `commit` makes the drag one undo step. */
export function transient(fn: (p: Project) => void): void {
  if (isProjectLocked(get().project?.id)) return;
  lastAITurn = null;
  const cur = get().project;
  if (!cur) return;
  const next = clone(cur);
  fn(next);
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
export function chainOrder(p: Project): Node[] | null {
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

/** Node arrivals and interval lengths on a connected track, before adding its start offset. */
export function trackTiming(project: Project) {
  const order = chainOrder(project);
  const edgeAfter = new Map((project.edges ?? []).map((e) => [e.from, e]));
  let duration = 0;
  let motion = 0;
  const nodes = (order ?? []).map((node, index, list) => {
    const time = duration;
    const edge = edgeAfter.get(node.id);
    const dwell = index === 0 || index === list.length - 1 || node.stop ? node.dwell ?? 0 : 0;
    duration += dwell + (edge?.duration ?? 0);
    const motionNumber = edge && edge.type !== "blank" ? ++motion : null;
    return { node, time, dwell, edge, motionNumber };
  });
  return { nodes, duration };
}

export function previewLength(): number {
  const s = get();
  const st = useStore.getState();
  if (!st.dualSim) return totalTime(s.plan) ?? 0;
  return Math.max(...EDIT_TRACKS.map((arm) => {
    const p = projectForTrack(arm, s);
    if (!p) return 0;
    const timing = trackTiming(p);
    return timing.nodes.length ? (p.start_offset ?? 0) + timing.duration : 0;
  }));
}

/** First and last node of the chain always stop (data doc, Node.stop). */
export function isEnd(p: Project, nodeId: string): boolean {
  const edges = p.edges ?? [];
  return !edges.some((e) => e.to === nodeId) || !edges.some((e) => e.from === nodeId);
}

/** Whether a new edge from → to keeps the canvas a single chain (user doc: 不合规的连线拉不出来). */
export function canConnect(p: Project, from: string, to: string): boolean {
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
export function nextSlot(p: Project): [number, number] {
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
  const p = get().project;
  if (!p) return;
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
  if (!p || !canConnect(p, from, to)) return;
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

export function canInsertBlankAfter(p: Project | null, edgeId: string): boolean {
  const edge = p?.edges?.find((e) => e.id === edgeId);
  if (!p || !edge || edge.type === "blank") return false;
  const next = p.edges?.find((e) => e.from === edge.to);
  return !!next && next.type !== "blank" && !!p.nodes?.some((n) => n.id === edge.to);
}

export function isBlankCopy(p: Project, id: string): boolean {
  return !!p.edges?.some((e) => e.type === "blank" && e.to === id);
}

/** Add a stationary segment for a gripper operation, including after the last node. */
export function addGripperHold(nodeId: string, opening: number): void {
  const { project, editArm } = get();
  if (!project || isProjectLocked(project.id)) return;
  const node = project.nodes?.find((item) => item.id === nodeId);
  if (!node) return;
  const copy = { ...copyOf(node, nextSlot(project)), name: opening ? "原地张开" : "原地夹紧", stop: true, dwell: 0 };
  const outgoing = project.edges?.find((edge) => edge.from === nodeId);
  const gap: Edge = { id: uid(), from: nodeId, to: copy.id, type: "blank", duration: DEFAULT_BLANK_DURATION };
  const stored = useGrippers.getState().projects[project.id]?.[editArm]?.[nodeId];
  setNodeOpening(project.id, editArm, nodeId, stored ?? useGrippers.getState().live[editArm]);
  setNodeOpening(project.id, editArm, copy.id, opening);
  edit((draft) => {
    draft.nodes = (draft.nodes ?? []).map((item) => item.id === nodeId ? { ...item, stop: true } : item).concat(copy);
    draft.edges = outgoing
      ? (draft.edges ?? []).flatMap((edge) => edge.id === outgoing.id ? [gap, { ...edge, from: copy.id }] : [edge])
      : [...(draft.edges ?? []), gap];
  });
  select([{ kind: "node", id: copy.id }]);
}

/** Insert a stationary interval after a movement and continue the original outgoing edge from its linked copy. */
export function insertBlankAfter(edgeId: string): void {
  const p = get().project;
  if (!p || isProjectLocked(p.id) || !canInsertBlankAfter(p, edgeId)) return;
  if (get().dragStart) commit();
  const previous = p.edges!.find((e) => e.id === edgeId)!;
  const node = p.nodes!.find((n) => n.id === previous.to)!;
  const after = new Map(p.edges!.map((e) => [e.from, e]));
  const next = after.get(node.id)!;
  const [x, y] = node.canvas_xy ?? [0, 0];
  const duplicate = { ...copyOf(node, snapXY(x + GAP_X, y)), stop: false, dwell: 0 };
  const following = new Set<string>();
  for (let id: string | undefined = next.to; id && !following.has(id) && id !== node.id; id = after.get(id)?.to) following.add(id);
  const nextX = p.nodes!.find((n) => n.id === next.to)?.canvas_xy?.[0] ?? x;
  const shift = Math.max(0, snap(duplicate.canvas_xy![0] + GAP_X - nextX));
  const blank: Edge = { id: uid(), from: node.id, to: duplicate.id, type: "blank", duration: DEFAULT_BLANK_DURATION };
  edit((d) => {
    d.nodes = [...d.nodes!.map((n): Node => {
      if (!shift || !following.has(n.id)) return n;
      const [nx, ny] = n.canvas_xy ?? [0, 0];
      return { ...n, canvas_xy: [nx + shift, ny] };
    }), duplicate];
    d.edges = d.edges!.flatMap((e) => e.id === next.id ? [blank, { ...e, from: duplicate.id }] : [e]);
  });
  select([{ kind: "edge", id: blank.id }]);
}

function deleteBlank(edge: Edge): void {
  edit((p) => {
    p.nodes = (p.nodes ?? []).filter((n) => n.id !== edge.to);
    p.edges = (p.edges ?? []).filter((e) => e.id !== edge.id).map((e) => e.from === edge.to ? { ...e, from: edge.from } : e);
  });
  select([]);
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
  const edge = sel.length === 1 && sel[0].kind === "edge" ? get().project?.edges?.find((e) => e.id === sel[0].id) : null;
  if (edge?.type === "blank") { deleteBlank(edge); return; }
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
  const nodes = (get().project?.nodes ?? []).filter((n) => want.has(n.id));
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

/** A node at the arm's current pose. Needs a live status (the caller disables itself without one). */
export function addNodeFromArm(xy?: [number, number]): void {
  const p = get().project;
  const st = editorStatus();
  if (!p || !st) return;
  addNode({ name: `节点 ${(p.nodes ?? []).length + 1}`, q: [...st.q] as Node["q"], pose: structuredClone(st.camera_pose),
    thumb: captureThumbnail(editorArm()) ?? undefined, reproduce: "joint", stop: false, dwell: 0, canvas_xy: xy ?? nextSlot(p) });
}

/** Update the recorded pose and its photo together. A blank's copy shares that frame. */
export function updateNodeFromArm(id: string): void {
  const p = get().project;
  if (!p || isBlankCopy(p, id)) return;
  const st = editorStatus();
  if (!st) return;
  const pose = structuredClone(st.camera_pose);
  const q = [...st.q] as Node["q"];
  const thumb = captureThumbnail(editorArm());
  const copyId = p.edges?.find((edge) => edge.type === "blank" && edge.from === id)?.to;
  edit((draft) => {
    draft.nodes = (draft.nodes ?? []).map((n) => n.id === id || n.id === copyId ? { ...n, q, pose, thumb } : n);
  });
}

/** Change an edge's route type. Orbit needs a target point: says so and returns false when there is none. */
export function setEdgeType(id: string, type: Edge["type"]): boolean {
  const p = get().project;
  const e = p?.edges?.find((x) => x.id === id);
  if (!p || !e || e.type === "blank" || type === "blank") return false;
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
  const p = get().project;
  if (!p) return;
  const chosen = (p.edges ?? []).filter((e) => e.type !== "blank" && edgeIds.includes(e.id));
  const sum = chosen.reduce((a, e) => a + (lengths.get(`${e.from}>${e.to}`) ?? 0), 0);
  if (sum <= 0 || total <= 0) return;
  edit((d) => {
    d.edges = (d.edges ?? []).map((e) => {
      if (e.type === "blank" || !edgeIds.includes(e.id)) return e;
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
  if (!p) return;
  const cameraVersion = (s: typeof st) => s.cameras.find((c) => c.name === p.camera.name)?.version;
  if (st.cachedConfigVersion === prev.cachedConfigVersion && cameraVersion(st) === cameraVersion(prev) && !otherArm) return;
  put({ rev: get().rev + 1 });
  schedulePlan();
});

export function schedulePlan(): void {
  clearTimeout(timer);
  put({ planning: !!get().project });
  timer = setTimeout(runPlan, PLAN_DELAY);
}

async function runPlan(): Promise<void> {
  const p = get().project;
  const rev = get().rev;
  if (!p || (p.nodes ?? []).length < 2 || !(p.edges ?? []).length) return put({ plan: null, planRev: rev, planning: false });
  put({ planning: true });
  const arm = editorArm();
  const r = await planProject(projectDocument(p, arm), arm);
  if (get().rev !== rev) return; // the project changed meanwhile: drop the whole answer (a newer plan is scheduled)
  if (!r) return put({ plan: null, planRev: rev, planning: false });
  // the plan and what it writes back go in together, as one update
  const next = writeBack(get().project!, r);
  const planRev = next ? rev + 1 : rev;
  put({ plan: r, planRev, rev: planRev, planning: false, ...(next ? { project: next, ...((externalPlanRev === rev || isProjectLocked(get().project?.id)) ? { savedJson: JSON.stringify(projectDocument(next, arm)) } : {}) } : {}) });
}

/** The project with lengthened durations and recomputed node q/pose, or null when nothing changes. */
function writeBack(p: Project, r: PlanResult): Project | null {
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
  return changed ? { ...p, edges, nodes } : null;
}

/** The plan of the current project version, ready to upload; null while planning, stale or failed. */
export function validPlan(s: Compose = get()): PlanResult | null {
  return s.plan && s.plan.ok && s.plan.trajectory && s.planRev === s.rev && !s.planning ? s.plan : null;
}

// ── reading the plan ───────────────────────────────────────────────────

/** Joint angles of the planned trajectory at time t (nearest sample). */
export function trajectoryAt(t: number): number[] | null {
  const tr = validPlan()?.trajectory;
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
let playbackFrame: number | null = null;
let playbackRequest = 0;

function previewBounds(s: Compose) {
  const { arm, dualSim } = useStore.getState();
  if (dualSim && arm !== s.editArm) return null;
  const duration = totalTime(validPlan(s));
  if (duration === null || duration <= 0) return null;
  const start = dualSim ? s.project?.start_offset ?? 0 : 0;
  return { start, end: start + duration };
}

function tick(now: number): void {
  playbackFrame = null;
  const s = get();
  const bounds = previewBounds(s);
  if (!s.playing || !bounds) return put({ playing: 0 });
  const dt = lastFrame ? (now - lastFrame) / 1000 : 0;
  lastFrame = now;
  const t = Math.max(bounds.start, Math.min(bounds.end, (s.playhead ?? bounds.start) + s.playing * dt));
  const atEnd = (s.playing > 0 && t >= bounds.end) || (s.playing < 0 && t <= bounds.start);
  put({ playhead: t, ghostQ: null, ghostKey: null, playing: atEnd ? 0 : s.playing });
  if (!atEnd) playbackFrame = requestAnimationFrame(tick);
}

/** Play only the track of the arm selected in the 3D view and remote panel. */
export async function play(dir: 1 | -1): Promise<void> {
  const request = ++playbackRequest;
  const initial = get();
  const { arm, dualSim, showToast } = useStore.getState();
  if (!initial.project) return;
  if (dualSim) {
    const selected = projectForTrack(arm, initial);
    if (!selected || !trackTiming(selected).duration) {
      return showToast("机械臂 " + arm + " 还没有可预览的轨迹");
    }
    if (!switchEditTrack(arm)) return;
  }
  const { project, editArm, planning } = get();
  const stillSelected = (s: Compose) => s.project?.id === project?.id && s.editArm === editArm
    && (!dualSim || useStore.getState().arm === arm);
  if (planning) {
    await new Promise<void>((resolve) => {
      const off = useCompose.subscribe((s) => {
        if (s.planning && stillSelected(s)) return;
        off();
        resolve();
      });
    });
  }
  const s = get();
  if (request !== playbackRequest || !stillSelected(s)) return;
  const bounds = previewBounds(s);
  if (!bounds) return useStore.getState().showToast(s.plan?.issues?.[0]?.message ?? "这条轨道还没有可播放的规划轨迹");
  const { start, end } = bounds;
  let t = Math.max(start, Math.min(end, s.playhead ?? (dir > 0 ? start : end)));
  if (dir > 0 && t >= end) t = start;
  if (dir < 0 && t <= start) t = end;
  put({ playhead: t, playing: dir, ghostQ: null, ghostKey: null });
  if (!s.playing) {
    lastFrame = 0;
    if (playbackFrame === null) playbackFrame = requestAnimationFrame(tick);
  }
}

export function pausePlayback(): void {
  playbackRequest++;
  put({ playing: 0 });
}

export function clearPlayback(): void {
  playbackRequest++;
  put({ playhead: null, playing: 0, ghostQ: null, ghostKey: null });
}

/** Jump the playhead (and stop playing). */
export function seek(t: number): void {
  playbackRequest++;
  const total = previewLength();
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
  const saved = await saveProject(copy, false, 1);
  if (saved) restoreProjectOpenings(saved, projectOpenings(p));
  if (saved && open) openProject(saved);
  return !!saved;
}

export const copyProject = (p: Project) => saveCopy(p, uniqueName(`${p.name} 副本`), false);

export async function saveAs(name: string): Promise<boolean> {
  const p = get().project;
  return p ? saveCopy(projectDocument(p, get().editArm), uniqueName(name), true) : false;
}

/** Copy the corresponding track from a library project into the open editor. */
export function importTrack(source: Project): boolean {
  const { project, editArm } = get();
  if (!project || project.id === source.id || !useStore.getState().dualSim || isProjectLocked(project.id)) return false;
  const input = editArm === 2 && source.arm2 ? source.arm2 : source;
  if ((project.nodes?.length || project.targets?.length || project.start_offset) &&
      !confirm("将替换当前机械臂 " + editArm + " 的编排。可以撤销。是否继续？")) return false;
  edit((draft) => { Object.assign(draft, structuredClone(trackData(input))); });
  select([]);
  return true;
}

export async function renameProject(p: Project, name: string): Promise<void> {
  if (get().project?.id === p.id) {
    edit((d) => { d.name = name; });
    await save();
  } else {
    await saveProject({ ...p, name }, false, 1);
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
  let gripper: unknown;
  try {
    const { frontend_gripper, ...document } = JSON.parse(text) as Project & { frontend_gripper?: unknown };
    p = document;
    gripper = frontend_gripper;
    if (typeof p.id !== "string" || typeof p.name !== "string" || !p.camera || !Array.isArray(p.nodes ?? [])) throw new Error();
  } catch {
    return toast("这不是工程文件");
  }
  if (isDirty(get()) && !(await save())) return;
  const taken = useStore.getState().projects.some((x) => x.id === p.id) || get().project?.id === p.id;
  if (taken) p = { ...p, id: uid(), name: uniqueName(p.name) };
  const saved = await saveProject(p, false, 1);
  if (!saved) return; // the service said why (e.g. the file does not match the project format)
  restoreProjectOpenings(saved, gripper);
  openProject(saved);
  toast(taken ? `已作为新工程导入：${saved.name}` : `已导入：${saved.name}`, false);
}

export function exportProject(): void {
  const p = get().project;
  if (!p) return;
  const exported = projectDocument(p, get().editArm);
  const gripper = projectOpenings(exported);
  const file = Object.keys(gripper).length ? { ...exported, frontend_gripper: gripper } : exported;
  const url = URL.createObjectURL(new Blob([JSON.stringify(file, null, 2)], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `${p.name}.json`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
