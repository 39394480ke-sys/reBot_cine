import * as THREE from "three";
import type { Scene } from "../contracts";

const BASE_DEPTH = 0.04;
const EDGE_CLEARANCE = 0.145;
const DISC_HEIGHT = 0.006;

/** One plate beneath both bases. The top remains at the upstream table height, Z=0. */
export function buildTabletop(scene: Scene, discHeight = DISC_HEIGHT) {
  const group = new THREE.Group();
  group.name = "shared-tabletop";
  const xs = [0, ...scene.arms.map((placement) => placement.pos[0])];
  const ys = [0, ...scene.arms.map((placement) => placement.pos[1])];
  const base = new THREE.Mesh(new THREE.BoxGeometry(
    Math.max(...xs) - Math.min(...xs) + 2 * EDGE_CLEARANCE,
    Math.max(...ys) - Math.min(...ys) + 2 * EDGE_CLEARANCE,
    BASE_DEPTH,
  ), new THREE.MeshStandardMaterial({ color: "#a5aeb3", roughness: 0.72, metalness: 0.12 }));
  base.name = "common-base-plate";
  base.position.set((Math.max(...xs) + Math.min(...xs)) / 2, (Math.max(...ys) + Math.min(...ys)) / 2, -BASE_DEPTH / 2);
  group.add(base);

  const turn = new THREE.Group();
  turn.name = "turntable";
  const radius = scene.turntable_diameter / 2;
  const disc = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius, discHeight, 64),
    new THREE.MeshStandardMaterial({ color: "#414a50", roughness: 0.63 }));
  disc.rotation.x = Math.PI / 2;
  disc.position.z = discHeight / 2;
  turn.add(disc);
  const mark = new THREE.Mesh(new THREE.BoxGeometry(radius * 0.28, 0.0016, 0.0003),
    new THREE.MeshBasicMaterial({ color: "#a8afa9" }));
  mark.position.set(radius * 0.78, 0, discHeight);
  turn.add(mark);

  group.add(turn);
  return { group, turn };
}

export function disposeModel(model: THREE.Object3D): void {
  model.traverse((object) => {
    if (!(object instanceof THREE.Mesh)) return;
    object.geometry.dispose();
    const materials = Array.isArray(object.material) ? object.material : [object.material];
    for (const material of materials) {
      if ("map" in material && material.map instanceof THREE.Texture) material.map.dispose();
      material.dispose();
    }
  });
}
