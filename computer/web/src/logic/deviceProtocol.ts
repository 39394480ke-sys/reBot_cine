// Device interfaces from shared/contracts as generated on main (24796d8).
import type { RobotStatus } from "../contracts";

export interface GripperClosePayload {
  closure: number;
}

export interface GripperKey {
  time: number;
  closure: number;
}

export interface StartPayload {
  start_at: number;
}

export interface TurntableCommand {
  seq: number;
  speed: number;
  token: string;
}

export interface TurntableStatus {
  connected: boolean;
  speed?: number;
  position?: number | null;
  voltage?: number | null;
  temperature?: number | null;
  token?: string;
  error?: string | null;
  host?: string;
}

export type DeviceStatus = RobotStatus & Partial<{
  gripper_available: boolean;
  gripper_busy: boolean;
  gripper_closure: number | null;
  start_at: number | null;
}>;
