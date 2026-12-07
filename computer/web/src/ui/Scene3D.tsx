// The camera previews and the 3D view use the same table and turntable geometry.
import { useEffect, useMemo, useState } from "react";
import { useFrame } from "@react-three/fiber";
import * as THREE from "three";
import type { Scene } from "../contracts";
import { simTurntableAngle } from "../logic/turntable";
import { buildTabletop, disposeModel } from "./Tabletop";
import { buildDuetBall, duetShot, DUET_BALL_RADIUS, DUET_HELD_OPENING, updateDuetBall } from "./DuetBall";
import { useCompose } from "../logic/compose";
import { useStore } from "../logic/store";
import { setLiveOpening } from "../logic/gripperData";
import { visualOpening } from "../logic/gripper";

export function SceneLayout({ scene }: { scene: Scene }) {
  const shot = useCompose((s) => duetShot(s.project?.id));
  const [tabletop, setTabletop] = useState<(ReturnType<typeof buildTabletop> & { ball: THREE.Group | null }) | null>(null);
  useEffect(() => {
    const ball = shot ? buildDuetBall() : null;
    const model = buildTabletop(scene, ball ? scene.target[2] - DUET_BALL_RADIUS : undefined);
    if (ball) model.group.add(ball);
    setTabletop({ ...model, ball });
    return () => disposeModel(model.group);
  }, [scene, shot]);
  useEffect(() => {
    if (shot && useStore.getState().armStatuses[1]?.state !== "RUNNING") {
      setLiveOpening(1, shot === "loop" ? 100 : DUET_HELD_OPENING);
    }
  }, [shot]);
  useFrame(() => {
    if (!tabletop) return;
    const angle = simTurntableAngle();
    tabletop.turn.rotation.z = angle;
    if (tabletop.ball) {
      const tool = useStore.getState().armStatuses[1]?.camera_pose ?? null;
      updateDuetBall(tabletop.ball, scene, tool, visualOpening(1, false), angle);
    }
  });
  const target = scene.target as [number, number, number];
  const drop = useMemo(() => new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(...target), new THREE.Vector3(target[0], target[1], 0),
  ]), [target]);
  return tabletop && (
    <>
      <primitive object={tabletop.group} />
      {!shot && <>
        <mesh name="scene-target-point" position={target}>
          <sphereGeometry args={[0.01, 20, 12]} />
          <meshBasicMaterial color="#50c58f" />
        </mesh>
        <lineSegments geometry={drop}>
          <lineBasicMaterial color="#50c58f" transparent opacity={0.45} />
        </lineSegments>
      </>}
    </>
  );
}
