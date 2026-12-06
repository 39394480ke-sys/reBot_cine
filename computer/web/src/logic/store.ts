// One store for the whole page (Zustand).
// - status arrives 50 times a second: components pick only the fields they show, so they
//   re-render only when those change; the 3D view reads the latest joints every frame with
//   useStore.getState() and never re-renders.
// - stick and slider values live here too, so the gamepad can move the on-screen knobs.

import { create } from "zustand";
import type { ArmEntry, CameraProfile, KeyPose, Project, RobotConfig, RobotState, RobotStatus } from "../contracts";

export type Conn = "connecting" | "online" | "offline";
export type ArmId = ArmEntry["id"];
export interface ArmBrief { conn: Conn; state: RobotState | null }
export type Mode = "joint" | "ee" | "target";
export type Frame = "camera" | "base";
export type Source = "screen" | "pad" | "keyboard" | "track" | null;
export type Overlay = null | "disable" | "save" | "pad" | "settings" | "library";
export type ViewPreset = "reset" | "front" | "top" | "follow";
export type Vec2 = [number, number];
export type Vec3 = [number, number, number];

// Values of the on-screen controls, each in [-1, 1].
export interface Input {
  pan: Vec2; // translation disc, x right, y up
  rot: Vec2; // rotation disc, x right, y up
  dist: number; // forward/back slider, up (forward) is +
  roll: number; // roll slider, right is +
  joints: number[]; // one slider per configured joint
}
export const ZERO_INPUT: Input = { pan: [0, 0], rot: [0, 0], dist: 0, roll: 0, joints: [] };
export const zeroInput = (n: number): Input => ({ pan: [0, 0], rot: [0, 0], dist: 0, roll: 0, joints: Array(n).fill(0) });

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
  arms: ArmEntry[]; // data/computer/arms.json, one or two
  arm: ArmId; // the arm shown: every panel and command is about this one (logic/arms.ts switches)
  armBrief: Partial<Record<ArmId, ArmBrief>>; // connection and state of every arm, for the arm switch
  // The fields below up to robotConfig are about the arm shown.
  piAddress: string;
  conn: Conn;
  status: RobotStatus | null;
  cameras: CameraProfile[];
  keyposes: KeyPose[];
  projects: Project[]; // the Mac project cache (data/computer/projects/)
  unsynced: string[]; // project ids changed since the last project sync
  cachedConfigVersion: number | null;
  robotConfig: RobotConfig | null;
  cacheArm: ArmId | null; // whose cache robotConfig, cameras, keyposes and projects are
  turntableAngle: number | null; // rad, turntable feedback (positive clockwise from above); null when not connected


  // page state
  tab: "find" | "compose";
  mode: Mode;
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
  camMenu: boolean;
  toast: { text: string; bad: boolean } | null;
  view: { preset: ViewPreset; n: number };

  // teleop input
  input: Input;
  source: Source;
  screenHeld: Record<string, number> | null; // pointer id for each held on-screen control
  padConnected: boolean;

  set: (patch: Partial<State>) => void;
  setInput: (patch: Partial<Input>) => void;
  showToast: (text: string, bad?: boolean) => void;
}

let toastTimer: ReturnType<typeof setTimeout> | undefined;

export const useStore = create<State>((set) => ({
  clientId: clientId(),
  arms: [],
  arm: "a",
  armBrief: {},
  piAddress: "",
  conn: "connecting",
  status: null,
  cameras: [],
  keyposes: [],
  projects: [],
  unsynced: [],
  cachedConfigVersion: null,
  robotConfig: null,
  cacheArm: null,
  turntableAngle: null,


  tab: "find",
  mode: "ee",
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
  camMenu: false,
  toast: null,
  view: { preset: "reset", n: 0 },

  input: zeroInput(0),
  source: null,
  screenHeld: null,
  padConnected: false,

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
