// The gripper in the 3D view: a simple G2P-like shape fixed on tool0, its two fingers following the
// closure the board last sent (RobotStatus.gripper_closure). Shown only when the arm reports a gripper
// (RobotStatus.gripper_available), so an arm without one stays as the URDF draws it. Picture only:
// the planner's collision check still has no gripper.

import { useFrame } from "@react-three/fiber";
import { useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import type { URDFRobot } from "urdf-loader";
import type { RobotStatus } from "../contracts";

const OPEN = 0.095; // m, G2P fully open (SDK value, see AGENTS.md: not yet checked on the arm)
const TAU = 0.08; // s, display smoothing of the fingers
// tool0: +Z out of the flange; the fingers open along tool0 Y (as the G2P is mounted)
const BODY: [number, number, number] = [0.06, 0.11, 0.075];
const FINGER: [number, number, number] = [0.024, 0.012, 0.075];
const FINGER_Z = BODY[2] + FINGER[2] / 2;

export function Gripper3D({ robot, status, opacity = 1 }: { robot: URDFRobot; status: () => RobotStatus | null | undefined; opacity?: number }) {
  const group = useMemo(() => new THREE.Group(), []);
  const left = useRef<THREE.Mesh>(null);
  const right = useRef<THREE.Mesh>(null);
  const gap = useRef(OPEN);
  useEffect(() => {
    const tool0 = robot.links["tool0"];
    if (!tool0) return;
    tool0.add(group);
    return () => { tool0.remove(group); };
  }, [robot, group]);
  useFrame((_, dt) => {
    const st = status();
    group.visible = !!st?.gripper_available;
    if (!group.visible) return;
    const want = OPEN * (1 - (st?.gripper_closure ?? 0));
    gap.current += (want - gap.current) * (1 - Math.exp(-Math.min(dt, 0.1) / TAU));
    const y = gap.current / 2 + FINGER[1] / 2;
    left.current?.position.set(0, y, FINGER_Z);
    right.current?.position.set(0, -y, FINGER_Z);
  });
  const dark = <meshStandardMaterial color="#1c1e21" roughness={0.6} transparent={opacity < 1} opacity={opacity} />;
  const pad = <meshStandardMaterial color="#b9bcc2" roughness={0.5} transparent={opacity < 1} opacity={opacity} />;
  return (
    <primitive object={group}>
      <mesh position={[0, 0, BODY[2] / 2]}>
        <boxGeometry args={BODY} />
        {dark}
      </mesh>
      <mesh ref={left}>
        <boxGeometry args={FINGER} />
        {pad}
      </mesh>
      <mesh ref={right}>
        <boxGeometry args={FINGER} />
        {pad}
      </mesh>
    </primitive>
  );
}
