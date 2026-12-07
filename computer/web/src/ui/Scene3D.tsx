// The camera previews and the 3D view use the same table and turntable geometry.
import { useEffect, useMemo, useState } from "react";
import { useFrame } from "@react-three/fiber";
import * as THREE from "three";
import type { Scene } from "../contracts";
import { simTurntableAngle } from "../logic/turntable";
import { buildTabletop, disposeModel } from "./Tabletop";

export function SceneLayout({ scene }: { scene: Scene }) {
  const [tabletop, setTabletop] = useState<ReturnType<typeof buildTabletop> | null>(null);
  useEffect(() => {
    const model = buildTabletop(scene);
    setTabletop(model);
    return () => disposeModel(model.group);
  }, [scene]);
  useFrame(() => {
    if (!tabletop) return;
    tabletop.turn.rotation.z = simTurntableAngle();
  });
  const target = scene.target as [number, number, number];
  const drop = useMemo(() => new THREE.BufferGeometry().setFromPoints([
    new THREE.Vector3(...target), new THREE.Vector3(target[0], target[1], 0),
  ]), [target]);
  return tabletop && (
    <>
      <primitive object={tabletop.group} />
      <mesh name="scene-target-point" position={target}>
        <sphereGeometry args={[0.01, 20, 12]} />
        <meshBasicMaterial color="#50c58f" />
      </mesh>
      <lineSegments geometry={drop}>
        <lineBasicMaterial color="#50c58f" transparent opacity={0.45} />
      </lineSegments>
    </>
  );
}
