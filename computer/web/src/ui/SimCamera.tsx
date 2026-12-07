// Sim camera picture for the monitor (sim mode only; logic/simScene.ts). Plain three.js on a fixed
// 640×360 canvas, drawn on every screen refresh from the selected arm’s delayed pose. Each draw is
// copied right away together with that pose (WebGL may clear its buffer once the frame is shown);
// tracking takes one copy at a time.

import { useEffect, useRef } from "react";
import * as THREE from "three";
import URDFLoader, { type URDFRobot } from "urdf-loader";
import type { Pose, Scene } from "../contracts";
import { numbersChanged, poseChanged } from "../logic/smooth";
import { useStore, type Arm } from "../logic/store";
import {
  SIM_H, SIM_POSE_DELAY, SIM_W, TARGET_SIZE, publishSimFrame, simAnchor, simPoseAt, simSourceValid, stepTarget,
  simTargetPhase, targetAt, vfovDeg, type Anchor,
} from "../logic/simScene";
import { sceneArm, sceneCameraPose, scenePlacement } from "../logic/tableScene";
import { addP7Gripper } from "./P7Gripper";
import { visualOpening } from "../logic/gripper";
import { simTurntableAngle } from "../logic/turntable";
import { buildTabletop, disposeModel } from "./Tabletop";
import { buildDuetBall, DUET_BALL_RADIUS, updateDuetBall } from "./DuetBall";

// Optical frame is +Z forward, +Y down; a three.js camera looks down −Z with +Y up.
const OPTICAL_TO_THREE = new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI);

function canvasTexture(size: number, draw: (g: CanvasRenderingContext2D, s: number) => void): THREE.CanvasTexture {
  const c = document.createElement("canvas");
  c.width = c.height = size;
  draw(c.getContext("2d")!, size);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

export function buildScene(a: Anchor, arm: Arm = 1, layout: Scene | null = null, duet = false) {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0xaab8c4);
  const hemi = new THREE.HemisphereLight(0xffffff, 0x6b6157, 1.6);
  hemi.position.set(0, 0, 1);
  const sun = new THREE.DirectionalLight(0xffffff, 1.4);
  sun.position.set(1, -1, 2);
  scene.add(hemi, sun);

  // The studio walls and ceiling give off-target shots a visual reference. They stay
  // behind the props and are shared by the live sim camera and saved-node previews.
  const panels = canvasTexture(256, (g, size) => {
    g.fillStyle = "#b0bcc6";
    g.fillRect(0, 0, size, size);
    g.fillStyle = "#a6b3be";
    g.fillRect(0, 0, size, 8);
    g.fillRect(0, 0, 8, size);
    g.fillStyle = "#8797a5";
    g.fillRect(0, 0, size, 3);
    g.fillRect(0, 0, 3, size);
    g.fillStyle = "#a1afbb";
    g.fillRect(size / 2 - 1, 8, 2, size - 8);
    g.fillRect(8, size / 2 - 1, size - 8, 2);
  });
  panels.wrapS = panels.wrapT = THREE.RepeatWrapping;
  panels.repeat.set(7, 5);
  const studio = new THREE.Mesh(new THREE.BoxGeometry(6.4, 6.4, 3.6),
    new THREE.MeshBasicMaterial({ map: panels, side: THREE.BackSide }));
  studio.position.set(layout ? 0 : a.center[0], layout ? 0 : a.center[1], 1.4);
  scene.add(studio);

  // table: 5 cm cells, darker every 25 cm
  const grid = canvasTexture(512, (g, s) => {
    g.fillStyle = "#d9d4cb"; g.fillRect(0, 0, s, s);
    for (let i = 0; i <= 10; i++) {
      g.fillStyle = i % 5 === 0 ? "#8f877c" : "#bdb5a9";
      const w = i % 5 === 0 ? 4 : 2, p = (i * s) / 10;
      g.fillRect(p - w / 2, 0, w, s);
      g.fillRect(0, p - w / 2, s, w);
    }
  });
  grid.wrapS = grid.wrapT = THREE.RepeatWrapping;
  grid.repeat.set(12, 12); // 6 m / 0.5 m per tile
  const table = new THREE.Mesh(new THREE.PlaneGeometry(6, 6), new THREE.MeshLambertMaterial({ map: grid }));
  table.position.set(layout ? 0 : a.center[0], layout ? 0 : a.center[1], layout ? -0.045 : 0);
  scene.add(table);
  if (layout) {
    const tabletop = buildTabletop(layout, duet ? layout.target[2] - DUET_BALL_RADIUS : undefined);
    const ball = duet ? buildDuetBall() : undefined;
    if (ball) tabletop.group.add(ball);
    scene.add(tabletop.group);
    return {
      scene,
      ball,
      setTarget: (phase: number) => {
        tabletop.turn.rotation.z = phase;
      },
    };
  }

  const at = (r: number, f: number): [number, number] =>
    [a.center[0] + r * a.right[0] + f * a.fwd[0], a.center[1] + r * a.right[1] + f * a.fwd[1]];
  // two fixed markers standing on the table, to see which way the lens turns
  const poleH = a.center[2] + 0.05;
  const pole = new THREE.Mesh(new THREE.CylinderGeometry(0.02, 0.02, poleH, 24), new THREE.MeshLambertMaterial({ color: 0x2f6fd6 }));
  pole.rotation.x = Math.PI / 2; // cylinder axis Y → Z
  pole.position.set(...at(-0.22, 0.1), poleH / 2);
  const block = new THREE.Mesh(new THREE.BoxGeometry(0.06, 0.06, 0.06), new THREE.MeshLambertMaterial({ color: 0xe08a2c }));
  block.position.set(...at(0.26, 0.16), 0.03);
  scene.add(pole, block);

  // the target: a patterned cube on a thin stand, keeping the placement heading
  const pattern = canvasTexture(256, (g, s) => {
    const colors = arm === 1 ? ["#d9307a", "#2fae5f", "#f2c230", "#2a2f6b"]
      : ["#f78a34", "#4f75dd", "#e9e2cf", "#4d2b64"];
    for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) {
      g.fillStyle = colors[(i + 2 * j) % 4]; g.fillRect((i * s) / 4, (j * s) / 4, s / 4, s / 4);
    }
    g.strokeStyle = "#111"; g.lineWidth = s / 16;
    g.beginPath(); g.moveTo(0, 0); g.lineTo(s, s); g.moveTo(s, 0); g.lineTo(0, s); g.stroke();
  });
  const target = new THREE.Group();
  const cube = new THREE.Mesh(new THREE.BoxGeometry(TARGET_SIZE, TARGET_SIZE, TARGET_SIZE), new THREE.MeshLambertMaterial({ map: pattern }));
  const standH = a.center[2] - TARGET_SIZE / 2;
  const stand = new THREE.Mesh(new THREE.CylinderGeometry(0.004, 0.004, standH, 12), new THREE.MeshLambertMaterial({ color: 0x555555 }));
  stand.rotation.x = Math.PI / 2;
  stand.position.z = -TARGET_SIZE / 2 - standH / 2;
  target.add(cube, stand);
  target.rotation.z = Math.atan2(a.fwd[1], a.fwd[0]);
  scene.add(target);

  return {
    scene,
    ball: undefined,
    setTarget: (phase: number) => target.position.set(...targetAt(a, phase)),
  };
}

export function aimSimCamera(camera: THREE.PerspectiveCamera, { pos, quat }: Pose): void {
  camera.position.set(...pos);
  camera.quaternion.set(quat.x, quat.y, quat.z, quat.w).multiply(OPTICAL_TO_THREE);
}

export function disposeSimScene({ scene }: Pick<ReturnType<typeof buildScene>, "scene">): void {
  disposeModel(scene);
}

export function SimCamera({ arm, duet, onInvalid }: { arm: Arm; duet: boolean; onInvalid: () => void }) {
  const host = useRef<HTMLDivElement>(null);
  const invalid = useRef(onInvalid);
  invalid.current = onInvalid;

  useEffect(() => {
    const a = simAnchor(arm);
    if (!a) { invalid.current(); return; }
    const canvas = document.createElement("canvas");
    canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:block";
    host.current!.appendChild(canvas);
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    renderer.setPixelRatio(1);
    renderer.setSize(SIM_W, SIM_H, false);
    const shared = useStore.getState().tableScene;
    const layout = scenePlacement(shared, arm) ? shared : null;
    const { scene, ball, setTarget } = buildScene(a, arm, layout, duet);
    const other = layout?.arms.find((placement) => sceneArm(placement) !== arm);
    const otherArm = other ? sceneArm(other) : null;
    const peer = new THREE.Group();
    if (other) {
      peer.position.set(other.pos[0], other.pos[1], other.pos[2]);
      peer.rotation.z = other.yaw;
      scene.add(peer);
    }
    let peerModel: URDFRobot | null = null;
    let peerUrl: string | null = null;
    let peerDirty = false;
    let peerQ: number[] | undefined;
    let peerGrip: ((opening: number) => void) | undefined;
    let lastGrip: number | undefined;
    let lastAngle: number | undefined;
    const camera = new THREE.PerspectiveCamera(vfovDeg(), SIM_W / SIM_H, 0.01, 20);
    const snap = document.createElement("canvas");
    snap.width = SIM_W;
    snap.height = SIM_H;
    const snapCtx = snap.getContext("2d")!;
    let raf = 0, last = 0, id = 0, stopped = false;
    let shown: Pose | null = null;

    // The preview and tracking share this canvas. A stationary image can reuse its last pixels.
    const frameInterval = 1000 / 30;

    const loop = (t: number) => {
      // The source can change before React removes the previous canvas.
      if (stopped || simAnchor(arm) !== a) return;
      if (!simSourceValid(arm)) { stopped = true; invalid.current(); return; }
      raf = requestAnimationFrame(loop);
      if (last && t - last < frameInterval - 1) return;
      const pose = simPoseAt(arm, t / 1000 - SIM_POSE_DELAY);
      if (!pose) return;
      const dt = last ? Math.min((t - last) / 1000, 0.2) : 0;
      last = t;
      const state = useStore.getState();
      if (otherArm !== null) {
        const config = state.armConfigs[otherArm];
        const modelUrl = config ? "/static/robot/" + config.urdf : null;
        if (modelUrl && peerUrl !== modelUrl) {
          peerUrl = modelUrl;
          const loader = new URDFLoader();
          const loadMesh = loader.defaultMeshLoader.bind(loader);
          loader.loadMeshCb = (path, manager, material, completed) => {
            loadMesh(path, manager, material, (object, error) => {
              if (stopped || peerUrl !== modelUrl) { if (object) disposeModel(object); return; }
              completed(object, error);
              peerDirty = true;
            });
          };
          loader.load(modelUrl, (model) => {
            if (stopped || peerUrl !== modelUrl) { disposeModel(model); return; }
            if (peerModel) { peer.remove(peerModel); disposeModel(peerModel); }
            peerModel = model;
            peerGrip = otherArm === 1 && modelUrl.includes("/p7/") ? addP7Gripper(model) : undefined;
            lastGrip = undefined;
            peer.add(model);
            peerQ = undefined;
            peerDirty = true;
          });
        }
        const q = state.armStatuses[otherArm]?.q;
        if (peerModel && q && config && (!peerQ || numbersChanged(q, peerQ))) {
          config.joint_names.forEach((name, index) => {
            if (q[index] !== undefined) peerModel?.setJointValue(name, q[index]);
          });
          peerQ = q;
          peerDirty = true;
        }
      }
      if (peerGrip && otherArm !== null) {
        const opening = visualOpening(otherArm, !duet);
        if (opening !== lastGrip) { peerGrip(opening); lastGrip = opening; peerDirty = true; }
      }
      const angle = layout ? simTurntableAngle() : undefined;
      const ballMoved = ball && layout && updateDuetBall(ball, layout, simPoseAt(1, t / 1000 - SIM_POSE_DELAY),
        visualOpening(1, false), angle ?? 0);
      if (shown === null || poseChanged(shown, pose) || state.simMoving || peerDirty || ballMoved || lastAngle !== angle) {
        aimSimCamera(camera, sceneCameraPose(layout, arm, pose));
        if (!layout) stepTarget(dt);
        setTarget(angle ?? simTargetPhase());
        lastAngle = angle;
        peerDirty = false;
        renderer.render(scene, camera);
        snapCtx.drawImage(canvas, 0, 0); // copy before WebGL clears the draw buffer
        shown = pose;
      }
      if (shown) publishSimFrame({ id: ++id, canvas: snap, q: { ...shown.quat }, time: performance.now() / 1000 });
    };
    raf = requestAnimationFrame(loop);

    return () => {
      stopped = true;
      cancelAnimationFrame(raf);
      disposeSimScene({ scene });
      renderer.dispose();
      renderer.forceContextLoss();
      canvas.remove();
    };
  }, [arm, duet]);

  return <div ref={host} style={{ position: "absolute", inset: 0 }} />;
}
