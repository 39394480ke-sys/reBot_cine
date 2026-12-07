import * as THREE from "three";
import type { Pose, Scene } from "../contracts";
import { sceneCameraPose } from "../logic/tableScene";

export type DuetShot = "lock" | "chase" | "loop";

export function duetShot(id: string | undefined): DuetShot | null {
  if (id === "pr32-lock-simulation") return "lock";
  if (id === "pr32-chase-simulation") return "chase";
  if (id === "pr32-loop-simulation") return "loop";
  return null;
}

// Dimensions and the measured tool-to-ball transform from the PR's MuJoCo model.
export const DUET_BALL_RADIUS = 0.0335;
export const DUET_HELD_OPENING = 65;
const TOOL_TO_BALL = new THREE.Vector3(0, 0, 0.113869816);
const HELD_ROTATION = new THREE.Quaternion(-0.3799282, -0.3799282, -0.59636781, 0.59636781).normalize();
const REST_ROTATION = new THREE.Quaternion(-Math.SQRT1_2, 0, Math.SQRT1_2, 0);
const UP = new THREE.Vector3(0, 0, 1);
const STROKES = [[-0.36, -0.3, -0.36, 0.3], [0.44, 0.3, 0.14, 0], [0.14, 0, 0.44, -0.3]];

export function buildDuetBall(): THREE.Group {
  const ball = new THREE.Group();
  ball.name = "pr32-duet-ball";
  const sphere = new THREE.Mesh(new THREE.SphereGeometry(DUET_BALL_RADIUS, 40, 24),
    new THREE.MeshStandardMaterial({ color: "#f45c0d", roughness: 0.52 }));
  ball.add(sphere);
  // Map the three strokes onto the same hemisphere as the white marks in the PR.
  for (const [y0, z0, y1, z1] of STROKES) {
    const points = Array.from({ length: 13 }, (_, i) => {
      const t = i / 12, y = y0 + t * (y1 - y0), z = z0 + t * (z1 - z0);
      return new THREE.Vector3(Math.sqrt(1 - y * y - z * z), y, z).multiplyScalar(DUET_BALL_RADIUS - 0.001);
    });
    const curve = new THREE.CatmullRomCurve3(points);
    ball.add(new THREE.Mesh(new THREE.TubeGeometry(curve, 12, DUET_BALL_RADIUS * 0.095, 8, false),
      new THREE.MeshStandardMaterial({ color: "#ffece0", roughness: 0.7 })));
  }
  return ball;
}

export function updateDuetBall(ball: THREE.Group, scene: Scene, tool: Pose | null, opening: number, angle: number): boolean {
  const position = new THREE.Vector3(...scene.target);
  const rotation = new THREE.Quaternion().setFromAxisAngle(UP, angle).multiply(REST_ROTATION);
  if (tool && opening <= DUET_HELD_OPENING + 1e-7) {
    const { pos, quat } = sceneCameraPose(scene, 1, tool);
    rotation.set(quat.x, quat.y, quat.z, quat.w);
    position.copy(TOOL_TO_BALL).applyQuaternion(rotation).add(new THREE.Vector3(...pos));
    rotation.multiply(HELD_ROTATION);
  }
  const changed = ball.position.distanceToSquared(position) > 1e-12 ||
    Math.abs(ball.quaternion.dot(rotation)) < 1 - 1e-9;
  if (changed) {
    ball.position.copy(position);
    ball.quaternion.copy(rotation);
  }
  return changed;
}
