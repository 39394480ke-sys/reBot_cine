// Camera monitor: a camera plugged into the Mac, shown whole (never cropped), with the centre
// cross and the rule-of-thirds grid drawn over the actual picture. In sim mode it can also show
// the sim camera (ui/SimCamera.tsx), a drawn scene seen from the arm's camera pose.

import { useCallback, useEffect, useRef, useState } from "react";
import { boardName } from "../logic/board";
import { SIM_H, SIM_W, placeSimScene, releaseSimScene } from "../logic/simScene";
import { abortTracking, stopTracking, useTrackingMonitor, useTrack } from "../logic/track";
import { useStore } from "../logic/store";
import { useRecorder } from "../logic/record";
import { SimCamera } from "./SimCamera";


export function Monitor() {
  const grid = useStore((s) => s.grid);
  const cross = useStore((s) => s.cross);
  const video = useRef<HTMLVideoElement>(null);
  const tracking = useTrackingMonitor(video);
  // Selection preview and TRACKING are green; SEARCHING and LOST are red. A view-only box
  // (drawn while the camera could not turn) has dashed corners.
  const boxColor = (index: number) =>
    index === 1 || tracking.state === "TRACKING" ? "var(--ok)" : "var(--danger)";
  const area = useRef<HTMLDivElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [src, setSrc] = useState("");
  const [error, setError] = useState("");
  const [aspect, setAspect] = useState(16 / 9);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const simSource = useStore((s) => s.simSource);
  const simOffered = useStore((s) => s.conn === "online" && s.status?.is_sim === true);
  const pickToken = useRef(0); // only the latest choice of source counts
  const rec = useRecorder();
  // The browser adds the USB id, "Insta360 Ace Pro 2 (2e1a:0002)"; macOS (ffmpeg) names it without.
  const camName = devices.find((d) => d.deviceId && d.deviceId === src)?.label.replace(/\s*\([0-9a-f]{4}:[0-9a-f]{4}\)$/i, "") ?? "";

  // fit the picture inside the area at its own aspect ratio
  useEffect(() => {
    const el = area.current!;
    const fit = () => {
      const W = el.clientWidth - 16, H = el.clientHeight - 16;
      setBox(W / H > aspect ? { w: H * aspect, h: H } : { w: W, h: W / aspect });
    };
    const ro = new ResizeObserver(fit);
    ro.observe(el);
    fit();
    return () => ro.disconnect();
  }, [aspect]);

  const listDevices = async () => {
    const all = await navigator.mediaDevices.enumerateDevices();
    setDevices(all.filter((d) => d.kind === "videoinput"));
  };
  useEffect(() => {
    void listDevices();
    return () => {
      stream.current?.getTracks().forEach((t) => t.stop());
      if (useStore.getState().simSource) { releaseSimScene(); useStore.getState().set({ simSource: false }); }
    };
  }, []);

  // The sim camera's connection went, went stale, or is not a sim: drop it, no braking.
  const exitSim = useCallback(() => {
    abortTracking();
    releaseSimScene();
    useStore.getState().set({ simSource: false });
    setSrc((cur) => (cur === "sim" ? "" : cur));
    useStore.getState().showToast(`仿真相机已关闭：和${boardName()}的连接断了，或者它不在仿真模式`);
  }, []);

  const pick = async (id: string) => {
    const token = ++pickToken.current;
    stopTracking();
    useTrack.setState({ready:false,box:null});
    setSrc(id);
    setError("");
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    if (useStore.getState().simSource) { releaseSimScene(); useStore.getState().set({ simSource: false }); }
    if (id === "sim") {
      const status = useStore.getState().status;
      const why = status ? placeSimScene(status.camera_pose) : "还没收到机械臂状态";
      if (why) { setSrc(""); useStore.getState().showToast(why); return; }
      setAspect(SIM_W / SIM_H);
      useStore.getState().set({ simSource: true });
      return;
    }
    if (!id) return;
    try {
      // before camera permission the browser hides device ids: ask for any camera first
      const s = await navigator.mediaDevices.getUserMedia({
        video: id === "default"
          ? { width: { ideal: 1920 }, height: { ideal: 1080 } }
          : { deviceId: { exact: id }, width: { ideal: 1920 }, height: { ideal: 1080 } },
      });
      if (token !== pickToken.current) { s.getTracks().forEach((t) => t.stop()); return; } // a later choice won
      stream.current = s;
      video.current!.srcObject = s;
      await listDevices(); // names appear only after permission is granted
      setSrc(s.getVideoTracks()[0]?.getSettings().deviceId ?? id); // show the camera actually opened
    } catch {
      if (token !== pickToken.current) return;
      setError("打不开这个摄像头，检查浏览器的摄像头权限");
      setSrc("");
    }
  };

  const line = "rgba(255,255,255,.28)";
  return (
    <section className="card" style={{ flex: "1.15 1 480px", minWidth: 0, height: "100%", display: "flex", flexDirection: "column", overflow: "hidden" }}>
      <div className="cardh">
        <h3>相机监视器</h3>
        <span className="grow" />
        {rec.status.recording ? (
          <button className="btn outline-danger" type="button" disabled={rec.busy} onClick={rec.stop}
            title={`正在录 ${rec.status.camera ?? ""}`} style={{ marginRight: 8 }}>
            <span style={{ color: "var(--danger)" }}>●</span> {rec.elapsed} 停止录制
          </button>
        ) : (
          <button className="btn" type="button" disabled={rec.busy || !camName} onClick={() => rec.start(camName)}
            title={camName ? `录 ${camName}，存到 data/computer/recordings/` : "先选一个插在 Mac 上的摄像头"} style={{ marginRight: 8 }}>
            <span style={{ color: "var(--danger)" }}>●</span> 录制
          </button>
        )}
        <select id="vsrc" aria-label="视频源" value={src} onChange={(e) => pick(e.target.value)}>
          <option value="">未选择</option>
          {devices.every((d) => !d.deviceId) && <option value="default">默认摄像头（会请求权限）</option>}
          {devices.filter((d) => d.deviceId).map((d, i) => <option key={d.deviceId} value={d.deviceId}>{d.label || `摄像头 ${i + 1}`}</option>)}
          {(simOffered || src === "sim") && <option value="sim">仿真相机</option>}
        </select>
      </div>
      <div ref={area} style={{ flex: 1, minHeight: 0, display: "flex", alignItems: "center", justifyContent: "center", background: "var(--bg-sunken)" }}>
        <div onPointerDown={tracking.pointerDown} onPointerMove={tracking.pointerMove} onPointerUp={tracking.pointerUp} onPointerCancel={tracking.pointerCancel} style={{
          touchAction: tracking.canSelect ? "none" : "auto", cursor: tracking.canSelect ? "crosshair" : undefined,
          position: "relative", width: box.w, height: box.h, overflow: "hidden", borderRadius: 2,
          background: "repeating-linear-gradient(135deg, #17191c 0 12px, #141619 12px 24px)",
        }}>
          <video ref={video} autoPlay muted playsInline
            onLoadedMetadata={(e) => { const v = e.currentTarget; if (v.videoWidth) setAspect(v.videoWidth / v.videoHeight); }}
            style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "contain", display: src && src !== "sim" ? "block" : "none", background: "#000" }} />
          {src === "sim" && simSource && <SimCamera onInvalid={exitSim} />}
          {error && (
            <span style={{ position: "absolute", bottom: 12, left: 12, right: 12, textAlign: "center",
              fontSize: "var(--fs-sm)", color: "var(--warn)", pointerEvents: "none" }}>{error}</span>
          )}
          {([tracking.box, tracking.selection] as const).map((b, index) => b && (
            <div key={index} className={"tracking-box" + (index === 0 && !tracking.drive ? " view-only" : "")} style={{
              left: b[0] / 640 * 100 + "%", top: b[1] / tracking.height * 100 + "%",
              width: b[2] / 640 * 100 + "%", height: b[3] / tracking.height * 100 + "%",
              color: boxColor(index),
            }}>
              {["tl", "tr", "bl", "br"].map((corner) => <i key={corner} className={"tracking-corner " + corner} />)}
              {index === 0 && <button type="button" className="tracking-cancel" aria-label="取消跟踪"
                title={tracking.drive ? undefined : "只看框，镜头不会转"}
                style={{ background: boxColor(index) }} onPointerDown={(e) => e.stopPropagation()} onClick={stopTracking}>×</button>}
            </div>
          ))}
          {grid && ["33.333%", "66.666%"].map((p) => (
            <span key={p}>
              <i style={{ position: "absolute", left: p, top: 0, bottom: 0, width: 1, background: line }} />
              <i style={{ position: "absolute", top: p, left: 0, right: 0, height: 1, background: line }} />
            </span>
          ))}
          {cross && (
            <>
              <i style={{ position: "absolute", left: "calc(50% - 22px)", top: "50%", width: 16, height: 1.5, background: "#fff" }} />
              <i style={{ position: "absolute", left: "calc(50% + 6px)", top: "50%", width: 16, height: 1.5, background: "#fff" }} />
              <i style={{ position: "absolute", top: "calc(50% - 22px)", left: "50%", height: 16, width: 1.5, background: "#fff" }} />
              <i style={{ position: "absolute", top: "calc(50% + 6px)", left: "50%", height: 16, width: 1.5, background: "#fff" }} />
            </>
          )}
        </div>
      </div>
    </section>
  );
}
