import * as THREE from "three";
import type { URDFRobot } from "urdf-loader";

// Approximate open G2P mesh for the tabletop's prop arm, using the main branch's dimensions.
export function addP7Gripper(robot: URDFRobot): void {
  const tool = robot.links.tool0;
  if (!tool) return;
  const gripper = new THREE.Group();
  gripper.name = "sim-g2p-gripper";
  const housing = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.11, 0.075),
    new THREE.MeshStandardMaterial({ color: "#1c1e21", roughness: 0.6 }));
  housing.position.z = 0.075 / 2;
  gripper.add(housing);
  for (const direction of [-1, 1]) {
    const finger = new THREE.Mesh(new THREE.BoxGeometry(0.024, 0.012, 0.075),
      new THREE.MeshStandardMaterial({ color: "#b9bcc2", roughness: 0.5 }));
    finger.position.set(0, direction * (0.095 / 2 + 0.012 / 2), 0.075 + 0.075 / 2);
    gripper.add(finger);
  }
  tool.add(gripper);
}
