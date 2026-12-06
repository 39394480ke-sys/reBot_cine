// The camera previews and the 3D view use the same table and bottle geometry.
import { useEffect, useState } from "react";
import { useFrame } from "@react-three/fiber";
import type { Scene } from "../contracts";
import { simTargetPhase } from "../logic/simScene";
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
    const phase = simTargetPhase();
    tabletop.turn.rotation.z = phase;
    tabletop.bottlePivot.rotation.z = phase;
  });
  return tabletop && <primitive object={tabletop.group} />;
}
