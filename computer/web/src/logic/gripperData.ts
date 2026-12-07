import { create } from "zustand";
import type { Project } from "../contracts";
import type { Arm } from "./store";

type Openings = Partial<Record<Arm, Record<string, number>>>;
type SavedOpenings = Record<string, Openings>;
const KEY = "rebot-cine.frontend-gripper.v1";

function read(): SavedOpenings {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return data && typeof data === "object" && !Array.isArray(data) ? data as SavedOpenings : {};
  } catch {
    return {};
  }
}

export const useGrippers = create<{ live: Record<Arm, number>; projects: SavedOpenings }>(() => ({
  live: { 1: 100, 2: 100 },
  projects: read(),
}));

export function setLiveOpening(arm: Arm, opening: number): void {
  useGrippers.setState((s) => s.live[arm] === opening ? s : { live: { ...s.live, [arm]: opening } });
}

function save(projectId: string, openings: Openings): void {
  const projects = { ...useGrippers.getState().projects, [projectId]: openings };
  useGrippers.setState({ projects });
  try { localStorage.setItem(KEY, JSON.stringify(projects)); } catch { /* optional browser storage */ }
}

export function setNodeOpening(projectId: string, arm: Arm, nodeId: string, opening: number | null): void {
  const current = useGrippers.getState().projects[projectId] ?? {};
  const nodes = { ...current[arm] };
  if (opening === null) delete nodes[nodeId];
  else nodes[nodeId] = Math.min(100, Math.max(0, Math.round(opening)));
  save(projectId, { ...current, [arm]: nodes });
}

/** The sidecar follows a project file but stays outside the existing service's strict schema. */
export function validOpenings(project: Project, input: unknown): Openings {
  if (!input || typeof input !== "object") return {};
  const openings = input as Openings;
  const result: Openings = {};
  for (const arm of [1, 2] as const) {
    const found: Record<string, number> = {};
    const track = arm === 1 ? project : project.arm2;
    for (const node of track?.nodes ?? []) {
      const value = openings[arm]?.[node.id];
      if (typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 100) found[node.id] = value;
    }
    if (Object.keys(found).length) result[arm] = found;
  }
  return result;
}

export function projectOpenings(project: Project): Openings {
  return validOpenings(project, useGrippers.getState().projects[project.id]);
}

export function restoreProjectOpenings(project: Project, input: unknown): void {
  const openings = validOpenings(project, input);
  if (Object.keys(openings).length) save(project.id, openings);
}
