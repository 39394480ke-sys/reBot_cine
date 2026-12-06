// One store for the whole page (Zustand).
// - status arrives 50 times a second: components pick only the fields they show, so they
//   re-render only when those change; the 3D view reads the latest joints every frame with
//   useStore.getState() and never re-renders.
// - stick and slider values live here too, so the gamepad can move the on-screen knobs.

import { create } from "zustand";
import type { CameraProfile, KeyPose, Project, RobotConfig, RobotStatus, Scene } from "../contracts";

export type Arm = 1 | 2;
export type Conn = "connecting" | "online" | "offline" | "disconnected";
export interface ArmConnection {
  address: string;
  state: Conn;
}
export type Mode = "ee" | "target";
export type Frame = "camera" | "base";
export type Source = "screen" | "pad" | "keyboard" | "track" | null;
export type Overlay = null | "save" | "settings" | "library";
export type ViewPreset = "reset" | "front" | "top" | "follow";
export type Vec2 = [number, number];
export type Vec3 = [number, number, number];

// Values of the on-screen controls, each in [-1, 1].
export interface Input {
  pan: Vec2; // translation disc, x right, y up
  rot: Vec2; // rotation disc, x right, y up
  dist: number; // forward/back slider, up (forward) is +
  roll: number; // roll slider, right is +
}
export const ZERO_INPUT: Input = { pan: [0, 0], rot: [0, 0], dist: 0, roll: 0 };

function clientId(): string {
  // Same tab after a reload: same id. New tab: new id (data doc, section 七).
  let id = sessionStorage.getItem("client_id");
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem("client_id", id);
  }
  return id;
}

export interface State {
  clientId: string;
  conn: Conn;
  status: RobotStatus | null;
  dualSim: boolean;
  tableScene: Scene | null;
  arm: Arm;
  armStatuses: Record<Arm, RobotStatus | null>;
  armConnections: Partial<Record<Arm, ArmConnection>>;
  cameras: CameraProfile[];
  keyposes: KeyPose[];
  projects: Project[]; // the Mac project cache (data/computer/projects/)
  unsynced: string[]; // project ids changed since the last project sync
  cachedConfigVersion: number | null;
  robotConfig: RobotConfig | null;
  armConfigs: Partial<Record<Arm, RobotConfig>>;


  // page state
  mode: Mode;
  changingMotionMode: boolean;
  frame: Frame;
  speed: number; // percent, 5..100
  target: Vec3 | null; // target_lock target, base frame
  targetHow: "ahead" | "manual" | "views";
  aheadDist: string;
  manualXyz: [string, string, string];
  grid: boolean;
  cross: boolean;
  frustum: boolean;
  simSource: boolean; // the monitor shows the sim camera (logic/simScene.ts) instead of a real one
  simMoving: boolean; // the sim target walks its route; off = it stands still
  overlay: Overlay;
  toast: { text: string; bad: boolean } | null;
  view: { preset: ViewPreset; n: number };

  // teleop input
  input: Input;
  source: Source;
  screenHeld: Record<string, number> | null; // pointer id for each held on-screen control

  set: (patch: Partial<State>) => void;
  setInput: (patch: Partial<Input>) => void;
  showToast: (text: string, bad?: boolean) => void;
}

let toastTimer: ReturnType<typeof setTimeout> | undefined;

export const useStore = create<State>((set) => ({
  clientId: clientId(),
  conn: "connecting",
  status: null,
  dualSim: false,
  tableScene: null,
  arm: 1,
  armStatuses: { 1: null, 2: null },
  armConnections: {},
  cameras: [],
  keyposes: [],
  projects: [],
  unsynced: [],
  cachedConfigVersion: null,
  robotConfig: null,
  armConfigs: {},


  mode: "ee",
  changingMotionMode: false,
  frame: "camera",
  speed: 60,
  target: null,
  targetHow: "ahead",
  aheadDist: "0.50",
  manualXyz: ["0.30", "0.00", "0.15"],
  grid: true,
  cross: true,
  frustum: true,
  simSource: false,
  simMoving: false,
  overlay: null,
  toast: null,
  view: { preset: "reset", n: 0 },

  input: ZERO_INPUT,
  source: null,
  screenHeld: null,

  set: (patch) => set(patch),
  setInput: (patch) => set((s) => ({ input: { ...s.input, ...patch } })),
  showToast: (text, bad = true) => {
    clearTimeout(toastTimer);
    set({ toast: { text, bad } });
    toastTimer = setTimeout(() => set({ toast: null }), 4000);
  },
}));

/** The arm's URDF for the 3D view (RobotConfig.urdf, served from shared/robot); null until the config is known. */
export const useUrdfUrl = () => useStore((s) => (s.robotConfig ? `/static/robot/${s.robotConfig.urdf}` : null));
