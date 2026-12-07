import { useEffect, useState } from "react";
import { PerspectiveCamera, WebGLRenderer } from "three";
import type { Pose, Scene } from "../../contracts";
import { useCompose } from "../../logic/compose";
import { SIM_H, SIM_W, simPhotoPlacement, vfovDeg, type Anchor } from "../../logic/simScene";
import { armHasCamera, sceneCameraPose, scenePlacement } from "../../logic/tableScene";
import { type Arm, useStore } from "../../logic/store";
import { aimSimCamera, buildScene, disposeSimScene } from "../SimCamera";

type View = { pose: Pose; anchor: Anchor; phase: number; arm: Arm; layout: Scene | null };
type Receive = (src: string | null) => void;
const cache = new Map<string, string>();
const pending = new Map<string, Set<Receive>>();
let renderer: WebGLRenderer | null = null;
let camera: PerspectiveCamera | null = null;
const scenes = new Map<Arm, { key: string; shot: ReturnType<typeof buildScene> }>();
let raf = 0;
let idle = 0;

function renderPhoto({ pose, anchor, phase, arm, layout }: View): string | null {
  try {
    if (!renderer) {
      renderer = new WebGLRenderer({ antialias: false });
      renderer.setSize(SIM_W / 2, SIM_H / 2);
    }
    camera ??= new PerspectiveCamera(vfovDeg(), SIM_W / SIM_H, 0.01, 20);
    const key = JSON.stringify({ anchor, layout });
    let entry = scenes.get(arm);
    if (entry?.key !== key) {
      if (entry) disposeSimScene(entry.shot);
      const shot = buildScene(anchor, arm, layout);
      entry = { key, shot };
      scenes.set(arm, entry);
    }
    entry.shot.setTarget(phase);
    aimSimCamera(camera, sceneCameraPose(layout, arm, pose));
    renderer.render(entry.shot.scene, camera);
    return renderer.domElement.toDataURL("image/jpeg", 0.84);
  } catch {
    return null;
  }
}

function renderNext(): void {
  raf = 0;
  const next = pending.entries().next();
  if (next.done) {
    idle = window.setTimeout(() => {
      for (const { shot } of scenes.values()) disposeSimScene(shot);
      scenes.clear();
      renderer?.dispose();
      renderer?.forceContextLoss();
      renderer = null;
    }, 8000);
    return;
  }
  const [view, listeners] = next.value;
  pending.delete(view);
  const src = renderPhoto(JSON.parse(view) as View);
  if (src) {
    cache.set(view, src);
    if (cache.size > 60) cache.delete(cache.keys().next().value!);
  }
  for (const receive of listeners) receive(src);
  raf = requestAnimationFrame(renderNext);
}

function requestPhoto(view: string, receive: Receive): () => void {
  const cached = cache.get(view);
  if (cached) { receive(cached); return () => {}; }
  const listeners = pending.get(view) ?? new Set<Receive>();
  listeners.add(receive);
  pending.set(view, listeners);
  clearTimeout(idle);
  if (!raf) raf = requestAnimationFrame(renderNext);
  return () => {
    listeners.delete(receive);
    if (!listeners.size && pending.get(view) === listeners) pending.delete(view);
  };
}

export function NodePhoto({ pose, name, storedThumb, compact = false, inTimeline = false, crop = false, arm: sourceArm, reference: sourceReference }: {
  pose: Pose;
  name: string;
  storedThumb?: string | null;
  compact?: boolean;
  inTimeline?: boolean;
  crop?: boolean;
  arm?: Arm;
  reference?: Pose;
}) {
  const editArm = useCompose((s) => s.editArm);
  const arm = sourceArm ?? editArm;
  const simulated = useStore((s) => armHasCamera(s.dualSim, arm) && (s.dualSim || s.armStatuses[arm]?.is_sim === true));
  const reference = useCompose((s) => sourceReference ?? s.project?.nodes?.[0]?.pose);
  const [failedThumb, setFailedThumb] = useState<string | null>(null);
  const storedSrc = storedThumb && storedThumb !== failedThumb ? storedThumb : null;
  const layout = useStore((s) => scenePlacement(s.tableScene, arm) ? s.tableScene : null);
  const view = simulated && !storedSrc ? JSON.stringify({ arm, pose, layout, ...simPhotoPlacement(arm, reference ?? pose) }) : null;
  const [photo, setPhoto] = useState<{ view: string; src: string | null } | null>(null);

  useEffect(() => {
    if (!view) return;
    return requestPhoto(view, (src) => setPhoto({ view, src }));
  }, [view]);

  if (!storedSrc && !view && !compact) return null;
  const src = storedSrc ?? (photo?.view === view ? photo.src : null);
  return (
    <div className="col" style={{ gap: 4 }}>
      {!compact && !inTimeline && <span className="lbl">{storedSrc ? "节点照片" : "节点构图 · 仿真相机"}</span>}
      <div style={{ width: "100%", height: inTimeline ? 40 : undefined, aspectRatio: inTimeline ? undefined : "16 / 9", position: "relative",
        borderRadius: 3, overflow: "hidden", background: "var(--bg-sunken)", display: "grid", placeItems: "center" }}>
        {src ? <img src={src} alt={`${name}的场景构图`} draggable={false}
          onError={storedSrc ? () => setFailedThumb(storedSrc) : undefined}
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: crop ? "cover" : "contain", pointerEvents: "none" }} /> :
          view && <span className="dim" style={{ fontSize: 10 }}>{photo?.view === view ? "构图不可用" : "正在生成构图…"}</span>}
      </div>
    </div>
  );
}
