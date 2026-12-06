import * as THREE from "three";
import type { Scene } from "../contracts";

const BASE_DEPTH = 0.04;
const EDGE_CLEARANCE = 0.145;
const DISC_HEIGHT = 0.006;

// Nominal exterior dimensions estimated from the 350 mL product photographs, in metres.
const BOTTLE_HEIGHT = 0.165;
const BOTTLE_RADIUS = 0.0295;
const CAP_HEIGHT = 0.015;
const CAP_RADIUS = 0.0145;
const LABEL_HEIGHT = 0.044;
const LABEL_CENTER = 0.086;

function bottleLabel(): THREE.CanvasTexture {
  const canvas = document.createElement("canvas");
  canvas.width = 1024;
  canvas.height = 256;
  const ctx = canvas.getContext("2d")!;
  const gradient = ctx.createLinearGradient(0, 0, 0, 256);
  gradient.addColorStop(0, "#006b36");
  gradient.addColorStop(0.53, "#008b42");
  gradient.addColorStop(1, "#006031");
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, 1024, 256);

  // A legible reconstructed wrap for the simulated product, with a separate rear panel.
  ctx.fillStyle = "#aad44f";
  ctx.fillRect(0, 5, 1024, 3);
  ctx.fillRect(0, 247, 1024, 3);
  ctx.beginPath();
  ctx.moveTo(310, 198);
  ctx.quadraticCurveTo(506, 117, 706, 201);
  ctx.quadraticCurveTo(512, 159, 310, 204);
  ctx.fill();

  ctx.textAlign = "center";
  ctx.fillStyle = "#fff";
  ctx.font = 'italic 700 35px Arial, sans-serif';
  ctx.fillText("C’estbon", 512, 49);
  ctx.font = '900 103px "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  ctx.fillText("怡寶", 512, 149);
  ctx.font = '700 28px "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  ctx.fillText("饮用纯净水", 512, 186);
  ctx.font = '600 22px "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  ctx.fillText("净含量 350 mL", 512, 229);

  ctx.font = '600 23px "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';
  ctx.fillText("怡寶 饮用纯净水", 137, 70);
  ctx.fillText("净含量 350 mL", 137, 105);
  ctx.fillRect(82, 133, 110, 68);
  ctx.fillStyle = "#0b3923";
  for (let bar = 0; bar < 27; bar += 1) {
    if (bar % 7 !== 3) ctx.fillRect(89 + bar * 3.6, 140, 1 + bar % 3 * 0.5, 49);
  }

  const map = new THREE.CanvasTexture(canvas);
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = 4;
  return map;
}

function buildBottle(): THREE.Group {
  const bottle = new THREE.Group();
  bottle.name = "cestbon-350ml";
  const body = new THREE.Mesh(new THREE.LatheGeometry([
    [0, 0], [0.020, 0], [0.025, 0.002], [0.028, 0.007], [BOTTLE_RADIUS, 0.015],
    [0.029, 0.021], [0.0275, 0.025], [BOTTLE_RADIUS, 0.029],
    [0.029, 0.035], [0.0279, 0.040], [BOTTLE_RADIUS, 0.044], [0.029, 0.050],
    [0.028, 0.054], [BOTTLE_RADIUS, 0.059], [0.029, 0.064], [0.029, 0.110],
    [BOTTLE_RADIUS, 0.116], [0.029, 0.121], [0.026, 0.129], [0.020, 0.137],
    [0.014, 0.144], [0.0125, 0.149], [0.0125, 0.156], [0, 0.156],
  ].map(([radius, z]) => new THREE.Vector2(radius, z)), 64), new THREE.MeshPhysicalMaterial({
    color: "#cce3e4", roughness: 0.18, metalness: 0.04, clearcoat: 0.85,
    transparent: true, opacity: 0.35, depthWrite: false,
  }));
  body.rotation.x = Math.PI / 2;
  bottle.add(body);

  const label = new THREE.Mesh(new THREE.CylinderGeometry(0.0298, 0.0298, LABEL_HEIGHT, 64, 1, true),
    new THREE.MeshStandardMaterial({ map: bottleLabel(), roughness: 0.52 }));
  label.rotation.x = Math.PI / 2;
  label.position.z = LABEL_CENTER;
  bottle.add(label);

  const capColor = new THREE.MeshStandardMaterial({ color: "#f5f7f1", roughness: 0.63 });
  const capShape = Array.from({ length: 96 }, (_, index) => {
    const theta = index * Math.PI / 48;
    const r = index % 3 === 0 ? CAP_RADIUS - 0.00055 : CAP_RADIUS;
    return new THREE.Vector2(Math.cos(theta) * r, Math.sin(theta) * r);
  });
  const cap = new THREE.Mesh(new THREE.ExtrudeGeometry(new THREE.Shape(capShape), {
    depth: CAP_HEIGHT, bevelEnabled: false,
  }), capColor);
  cap.position.z = BOTTLE_HEIGHT - CAP_HEIGHT;
  bottle.add(cap);
  return bottle;
}

/** One plate beneath both bases. The top remains at the upstream table height, Z=0. */
export function buildTabletop(scene: Scene) {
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
  const disc = new THREE.Mesh(new THREE.CylinderGeometry(radius, radius, DISC_HEIGHT, 64),
    new THREE.MeshStandardMaterial({ color: "#414a50", roughness: 0.63 }));
  disc.rotation.x = Math.PI / 2;
  disc.position.z = DISC_HEIGHT / 2;
  turn.add(disc);
  const mark = new THREE.Mesh(new THREE.BoxGeometry(radius * 0.28, 0.0016, 0.0003),
    new THREE.MeshBasicMaterial({ color: "#a8afa9" }));
  mark.position.set(radius * 0.78, 0, DISC_HEIGHT);
  turn.add(mark);

  const bottle = buildBottle();
  bottle.position.set(scene.target[0], scene.target[1], DISC_HEIGHT);
  bottle.rotation.z = -3 * Math.PI / 4;
  // Keep the target's position fixed even if a locally configured target is off the disc centre.
  const bottlePivot = new THREE.Group();
  bottlePivot.position.copy(bottle.position);
  bottle.position.set(0, 0, 0);
  bottlePivot.add(bottle);
  group.add(turn, bottlePivot);
  return { group, turn, bottlePivot };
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
