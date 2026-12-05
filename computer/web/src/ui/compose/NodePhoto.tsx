import { useEffect, useState } from "react";
import { PerspectiveCamera, WebGLRenderer } from "three";
import type { Pose } from "../../contracts";
import { useCompose } from "../../logic/compose";
import { SIM_H, SIM_W, simPhotoAnchor, targetAt, vfovDeg, type Anchor } from "../../logic/simScene";
import { useStore } from "../../logic/store";
import { aimSimCamera, buildScene, disposeSimScene } from "../SimCamera";

type View = { pose: Pose; anchor: Anchor };
type Receive = (src: string | null) => void;
const cache = new Map<string, string>();
const pending = new Map<string, Set<Receive>>();
let renderer: WebGLRenderer | null = null;
let raf = 0;
let idle = 0;

function renderPhoto({ pose, anchor }: View): string | null {
  const camera = new PerspectiveCamera(vfovDeg(), SIM_W / SIM_H, 0.01, 20);
  const shot = buildScene(anchor);
  try {
    if (!renderer) {
      renderer = new WebGLRenderer({ antialias: true });
      renderer.setSize(SIM_W / 2, SIM_H / 2);
    }
    aimSimCamera(camera, pose);
    // Freeze the prop at the start of its route so only the camera framing differs.
    shot.target.position.set(...targetAt(anchor, 0));
    renderer.render(shot.scene, camera);
    return renderer.domElement.toDataURL("image/jpeg", 0.84);
  } catch {
    return null;
  } finally {
    disposeSimScene(shot);
  }
}

function renderNext(): void {
  raf = 0;
  const next = pending.entries().next();
  if (next.done) {
    idle = window.setTimeout(() => { renderer?.dispose(); renderer?.forceContextLoss(); renderer = null; }, 1000);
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

export function NodePhoto({ pose, name, compact = false }: { pose: Pose; name: string; compact?: boolean }) {
  const simulated = useStore((s) => s.status?.is_sim === true);
  const simSource = useStore((s) => s.simSource);
  const reference = useCompose((s) => s.project?.nodes?.[0]?.pose);
  const view = simulated ? JSON.stringify({ pose, anchor: simPhotoAnchor(reference ?? pose) }) : null;
  const [photo, setPhoto] = useState<{ view: string; src: string | null } | null>(null);

  useEffect(() => {
    if (!view) return;
    return requestPhoto(view, (src) => setPhoto({ view, src }));
  }, [view, simSource]);

  if (!view) return null;
  const src = photo?.view === view ? photo.src : null;
  return (
    <div className="col" style={{ gap: 4, marginTop: compact ? 4 : undefined }}>
      {!compact && <span className="lbl">节点构图 · 仿真相机</span>}
      <div style={{ width: "100%", height: compact ? 55 : undefined, aspectRatio: compact ? undefined : "16 / 9", position: "relative",
        borderRadius: 3, overflow: "hidden", background: "var(--bg-sunken)", display: "grid", placeItems: "center" }}>
        {src ? <img src={src} alt={`${name}的场景构图`} draggable={false}
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "contain", pointerEvents: "none" }} /> :
          <span className="dim" style={{ fontSize: 10 }}>{photo?.view === view ? "构图不可用" : "正在生成构图…"}</span>}
      </div>
    </div>
  );
}
