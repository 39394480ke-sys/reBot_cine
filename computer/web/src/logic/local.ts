// Calls to the Mac local service (same origin as the page). Calls about a board or its cache carry
// the arm shown (?arm=a|b); an answer that comes back after the page switched arms is dropped.

import type { ArmList, Scene, CameraProfile, KeyPose, PlanResult, Project, RobotConfig } from "../contracts";
import { openProject, useCompose } from "./compose";
import { type ArmId, useStore, zeroInput } from "./store";
import { boardName } from "./board";

const shown = (): ArmId => useStore.getState().arm;
/** path with the arm shown as ?arm= (or &arm=) */
const withArm = (path: string, arm: ArmId = shown()) => `${path}${path.includes("?") ? "&" : "?"}arm=${arm}`;

async function get<T>(path: string): Promise<T> {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json() as Promise<T>;
}

export const getSettings = () => get<ArmList>("/api/settings");
/** data/computer/scene.json: where the arms and the turntable stand (3D view only). */
export const getScene = () => get<Scene>("/api/scene");
/** Any arm's cached config, shown or not (the 3D view draws the other arm with it). */
export const getRobotConfigOf = (arm: ArmId) => get<RobotConfig>(withArm("/api/robot_config", arm));

/** Read the arm shown's cached config, cameras and key poses, and its projects, into the store. */
export async function loadCache(): Promise<void> {
  const arm = shown();
  const [config, cameras, keyposes, projects, { unsynced }] = await Promise.all([
    get<RobotConfig>(withArm("/api/robot_config", arm)),
    get<CameraProfile[]>(withArm("/api/cameras", arm)),
    get<KeyPose[]>(withArm("/api/keyposes", arm)),
    get<Project[]>(withArm("/api/projects", arm)),
    get<{ unsynced: string[] }>(withArm("/api/projects/sync_state", arm)),
  ]);
  const state = useStore.getState();
  if (state.arm !== arm) return; // switched meanwhile: the switch loads the other arm's
  const changed = state.robotConfig?.joint_names.join("\0") !== config.joint_names.join("\0");
  state.set({ robotConfig: config, cachedConfigVersion: config.version, cameras, keyposes, projects, unsynced, cacheArm: arm,
    ...(changed ? { input: zeroInput(config.joint_names.length), source: null, screenHeld: null } : {}) });
}

const syncing = new Set<ArmId>();
const lastTry: Partial<Record<ArmId, number>> = {};

/** Ask the local service to pull the arm shown's board once, then reload the cache. Returns false on failure. */
export async function sync(force = false): Promise<boolean> {
  const now = Date.now();
  const arm = shown();
  if (syncing.has(arm) || (!force && now - (lastTry[arm] ?? 0) < 10_000)) return false;
  syncing.add(arm);
  lastTry[arm] = now;
  try {
    const r = await fetch(withArm("/api/sync", arm), { method: "POST", headers: { "X-Client-Id": useStore.getState().clientId } });
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      useStore.getState().showToast(`同步失败：${body.detail ?? r.status}`);
      return false;
    }
    await loadCache();
    return true;
  } catch {
    useStore.getState().showToast("同步失败：本地服务没有回应");
    return false;
  } finally {
    syncing.delete(arm);
  }
}

/** Called on every status: sync when the Pi's config or mounted camera is newer than the cache. */
export function syncIfStale(): void {
  const { status, cachedConfigVersion, cameras, cacheArm, arm } = useStore.getState();
  if (!status || cacheArm !== arm) return; // the switch is still loading this arm's cache
  const cam = cameras.find((c) => c.name === status.camera.name);
  if (status.robot_config_version !== cachedConfigVersion || !cam || cam.version !== status.camera.version) {
    void sync();
  }
}

async function write(method: "PUT" | "DELETE", path: string, body?: unknown): Promise<boolean> {
  try {
    const r = await fetch(withArm(path), {
      method,
      headers: { "Content-Type": "application/json", "X-Client-Id": useStore.getState().clientId },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!r.ok) {
      const b = await r.json().catch(() => ({}));
      const d = b.detail;
      useStore.getState().showToast(typeof d === "string" ? d : d?.message ?? `操作失败（${r.status}）`);
      return false;
    }
    await loadCache();
    return true;
  } catch {
    useStore.getState().showToast("本地服务没有回应");
    return false;
  }
}

/** New or changed camera profile; the Pi bumps the version. */
export const saveCamera = (profile: CameraProfile) => write("PUT", `/api/cameras/${encodeURIComponent(profile.name)}`, profile);
export const deleteCamera = (name: string) => write("DELETE", `/api/cameras/${encodeURIComponent(name)}`);

/** Plan a project with the cached config and camera (shared/planner on the Mac). */
export async function planProject(project: Project): Promise<PlanResult | null> {
  const arm = shown();
  try {
    const r = await fetch(withArm("/api/plan", arm), {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(project),
    });
    if (shown() !== arm) return null; // planned for the arm shown before a switch; the switch plans again
    if (!r.ok) {
      const b = await r.json().catch(() => ({}));
      useStore.getState().showToast(typeof b.detail === "string" ? b.detail : `编排失败（${r.status}）`);
      return null;
    }
    const result = (await r.json()) as PlanResult;
    const n = useStore.getState().robotConfig?.joint_names.length;
    if (n && ([...(result.nodes ?? []).map(x => x.q), ...(result.trajectory?.q ?? [])].some(q => q.length !== n))) {
      useStore.getState().showToast("VERSION_MISMATCH：规划结果关节数与当前配置不一致");
      return null;
    }
    return result;
  } catch {
    useStore.getState().showToast("本地服务没有回应");
    return null;
  }
}

/** Save a project to the Mac cache (offline too); returns it with the new updated_at. */
export async function saveProject(project: Project, keepalive = false): Promise<Project | null> {
  try {
    const r = await fetch(withArm(`/api/projects/${encodeURIComponent(project.id)}`), {
      method: "PUT", keepalive, headers: { "Content-Type": "application/json", "X-Client-Id": useStore.getState().clientId }, body: JSON.stringify(project),
    });
    if (!r.ok) {
      const b = await r.json().catch(() => ({}));
      useStore.getState().showToast(typeof b.detail === "string" ? b.detail : `保存失败（${r.status}）`);
      return null;
    }
    const saved = (await r.json()) as Project;
    const st = useStore.getState();
    const newer = st.projects.find((x) => x.id === saved.id && Date.parse(x.updated_at) > Date.parse(saved.updated_at));
    if (newer) return saved; // an event already supplied a later version
    st.set({ projects: [...st.projects.filter((x) => x.id !== saved.id), saved],
      unsynced: [...st.unsynced.filter((x) => x !== saved.id), saved.id] });
    return saved;
  } catch {
    useStore.getState().showToast("本地服务没有回应，没保存");
    return null;
  }
}

/** "同步工程" with every arm's board in turn (each keeps a whole copy of every project): the later saved
 * copy of each project wins on both sides. When a later board brought something newer, the earlier
 * boards are synced once more so all copies end the same. A board that does not answer is skipped. */
export async function syncProjects(): Promise<boolean> {
  const st = useStore.getState();
  const arms = st.arms.length ? st.arms : [{ id: st.arm, name: "" }];
  const one = async (arm: ArmId) => {
    const r = await fetch(withArm("/api/projects/sync", arm), { method: "POST", headers: { "X-Client-Id": st.clientId } });
    const b = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof b.detail === "string" ? b.detail : String(r.status));
    return b as { pushed: number; pulled: number; skipped: number };
  };
  let pushed = 0, pulled = 0, skipped = 0;
  const failed: string[] = [];
  try {
    let pulledLater = false;
    for (const [i, a] of arms.entries()) {
      try {
        const b = await one(a.id);
        pushed += b.pushed; pulled += b.pulled; skipped = Math.max(skipped, b.skipped);
        if (i > 0 && b.pulled) pulledLater = true;
      } catch (e) {
        failed.push(arms.length > 1 ? `${a.name} 臂：${(e as Error).message}` : (e as Error).message);
      }
    }
    if (pulledLater) for (const a of arms.slice(0, -1)) await one(a.id).catch(() => undefined);
  } catch {
    useStore.getState().showToast("本地服务没有回应");
    return false;
  }
  if (failed.length === arms.length) {
    useStore.getState().showToast(`同步工程失败：${failed.join("；")}`);
    return false;
  }
  await loadCache();
  const current = useCompose.getState().project;
  const synced = useStore.getState().projects.find((p) => p.id === current?.id);
  const done = `推送 ${pushed} 个，拉回 ${pulled} 个${skipped ? `，跳过其他机型的 ${skipped} 个` : ""}`;
  if (failed.length) {
    useStore.getState().showToast(`工程只同步了一部分（${done}）。没同步上：${failed.join("；")}`);
  } else if (current && synced && synced.updated_at !== current.updated_at) {
    openProject(synced);
    useStore.getState().showToast(`当前工程已换成${boardName()}上较新的版本`, false);
  } else {
    useStore.getState().showToast(`工程已同步：${done}`, false);
  }
  return !failed.length;
}

/** Delete a project on every arm's board, then in the cache (only while all boards answer). */
export const deleteProject = (id: string) => write("DELETE", `/api/projects/${encodeURIComponent(id)}`);

/** Rename or delete a key pose on the Pi (only while the Pi answers). */
export const renameKeypose = (kp: KeyPose, name: string) =>
  write("PUT", `/api/keyposes/${encodeURIComponent(kp.id)}`, { ...kp, name });
export const deleteKeypose = (id: string) => write("DELETE", `/api/keyposes/${encodeURIComponent(id)}`);
