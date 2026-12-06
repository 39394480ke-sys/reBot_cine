// Calls to the Mac local service (same origin as the page).

import type { CameraProfile, Issue, KeyPose, PlanResult, Project, RobotConfig, RobotStatus, Scene } from "../contracts";
import { openProject, useCompose } from "./compose";
import { type Arm, useStore } from "./store";
import { boardName } from "./board";

export interface Settings {
  pi_host: string;
  pi_port: number;
  sim_secondary_port?: number | null;
  board?: "rdk" | "pi" | "p7"; // main controller board, written by scripts/use_board.sh
}

export function armHeaders(arm = useStore.getState().arm): Record<string, string> {
  return arm === 2 ? { "X-Sim-Arm": "2" } : {};
}

async function get<T>(path: string, arm: Arm = 1): Promise<T> {
  const r = await fetch(path, { headers: armHeaders(arm) });
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json() as Promise<T>;
}

export const getSettings = () => get<Settings>("/api/settings");

export const getScene = () => get<Scene>("/api/scene");

export async function loadArmConfig(arm: Arm): Promise<RobotConfig> {
  const config = await get<RobotConfig>("/api/robot_config", arm);
  useStore.setState((s) => ({ armConfigs: { ...s.armConfigs, [arm]: config } }));
  return config;
}

/** Check a measured pose with the same collision model used for trajectory planning. */
export async function checkPoseClearance(q: RobotStatus["q"], signal: AbortSignal): Promise<Issue | null> {
  const r = await fetch("/api/pose-clearance", {
    method: "POST", headers: { ...armHeaders(), "Content-Type": "application/json" }, body: JSON.stringify(q), signal,
  });
  if (!r.ok) throw new Error(`pose clearance: ${r.status}`);
  return r.json() as Promise<Issue | null>;
}

/** Read the cached config, cameras and key poses into the store. */
export async function loadCache(arm = useStore.getState().arm): Promise<void> {
  const [config, cameras, keyposes, projects, { unsynced }] = await Promise.all([
    loadArmConfig(arm),
    get<CameraProfile[]>("/api/cameras", arm),
    get<KeyPose[]>("/api/keyposes", arm),
    get<Project[]>("/api/projects"),
    get<{ unsynced: string[] }>("/api/projects/sync_state"),
  ]);
  const st = useStore.getState();
  if (st.arm === arm) st.set({ robotConfig: config, cachedConfigVersion: config.version, cameras, keyposes, projects, unsynced });
}

const syncState = { 1: { running: false, lastTry: 0 }, 2: { running: false, lastTry: 0 } };

/** Ask the local service to pull from the Pi once, then reload the cache. Returns false on failure. */
export async function sync(force = false): Promise<boolean> {
  const { arm, clientId } = useStore.getState();
  const sync = syncState[arm];
  const now = Date.now();
  if (sync.running || (!force && now - sync.lastTry < 10_000)) return false;
  sync.running = true;
  sync.lastTry = now;
  try {
    const r = await fetch("/api/sync", { method: "POST", headers: { ...armHeaders(arm), "X-Client-Id": clientId } });
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      useStore.getState().showToast(`同步失败：${body.detail ?? r.status}`);
      return false;
    }
    await loadCache(arm);
    return true;
  } catch {
    useStore.getState().showToast("同步失败：本地服务没有回应");
    return false;
  } finally {
    sync.running = false;
  }
}

/** Called on every status: sync when the Pi's config or mounted camera is newer than the cache. */
export function syncIfStale(): void {
  const { status, cachedConfigVersion, cameras } = useStore.getState();
  if (!status) return;
  const cam = cameras.find((c) => c.name === status.camera.name);
  if (status.robot_config_version !== cachedConfigVersion || !cam || cam.version !== status.camera.version) {
    void sync();
  }
}

async function write(method: "PUT" | "DELETE", path: string, body?: unknown): Promise<boolean> {
  const arm = useStore.getState().arm;
  const headers = path.startsWith("/api/projects/") ? {} : armHeaders(arm);
  try {
    const r = await fetch(path, {
      method,
      headers: { ...headers, "Content-Type": "application/json", "X-Client-Id": useStore.getState().clientId },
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
export async function planProject(project: Project, arm = useStore.getState().arm): Promise<PlanResult | null> {
  try {
    const r = await fetch("/api/plan", {
      method: "POST", headers: { ...armHeaders(arm), "Content-Type": "application/json" }, body: JSON.stringify(project),
    });
    if (!r.ok) {
      const b = await r.json().catch(() => ({}));
      useStore.getState().showToast(typeof b.detail === "string" ? b.detail : `编排失败（${r.status}）`);
      return null;
    }
    const result = (await r.json()) as PlanResult;
    const state = useStore.getState();
    const n = state.armStatuses[arm]?.q.length ?? (state.arm === arm ? state.robotConfig?.joint_names.length : undefined);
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
export async function saveProject(project: Project, keepalive = false, arm = useStore.getState().arm): Promise<Project | null> {
  try {
    const r = await fetch(`/api/projects/${encodeURIComponent(project.id)}`, {
      method: "PUT", keepalive, headers: { ...armHeaders(arm), "Content-Type": "application/json", "X-Client-Id": useStore.getState().clientId }, body: JSON.stringify(project),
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

/** "同步工程": the later saved copy of each project wins on both sides (needs the Pi). */
export async function syncProjects(): Promise<boolean> {
  try {
    const r = await fetch("/api/projects/sync", { method: "POST", headers: { "X-Client-Id": useStore.getState().clientId } });
    const b = await r.json().catch(() => ({}));
    if (!r.ok) {
      useStore.getState().showToast(`同步工程失败：${typeof b.detail === "string" ? b.detail : r.status}`);
      return false;
    }
    await loadCache();
    const current = useCompose.getState().project;
    const synced = useStore.getState().projects.find((p) => p.id === current?.id);
    if (current && synced && synced.updated_at !== current.updated_at) {
      openProject(synced);
      useStore.getState().showToast(`当前工程已换成${boardName()}上较新的版本`, false);
    } else {
      useStore.getState().showToast(`工程已同步：推送 ${b.pushed} 个，拉回 ${b.pulled} 个${b.skipped ? `，跳过其他机械臂的 ${b.skipped} 个` : ""}`, false);
    }
    return true;
  } catch {
    useStore.getState().showToast("本地服务没有回应");
    return false;
  }
}

/** Delete a project on the Pi, then in the cache (only while the Pi answers). */
export const deleteProject = (id: string) => write("DELETE", `/api/projects/${encodeURIComponent(id)}`);

/** Rename or delete a key pose on the Pi (only while the Pi answers). */
export const renameKeypose = (kp: KeyPose, name: string) =>
  write("PUT", `/api/keyposes/${encodeURIComponent(kp.id)}`, { ...kp, name });
export const deleteKeypose = (id: string) => write("DELETE", `/api/keyposes/${encodeURIComponent(id)}`);
