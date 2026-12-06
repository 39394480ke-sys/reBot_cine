// Turntable panel: the 找机位 slider (TurntableControls) and the small 编排 status (TurntableBadge).
// The channel itself is logic/turntable.ts and keeps running while switching tabs.
import { reconnectTurntable, setTurntableSpeed, stopTurntable, useTurntable } from "../logic/turntable";

const labelOf = (speed: number) => (speed === 0 ? "停止 · 0" : `${speed < 0 ? "逆时针" : "顺时针"} ${Math.abs(speed)}%`);

export function TurntableControls() {
  const speed = useTurntable((s) => s.speed);
  const status = useTurntable((s) => s.status);
  const stop = stopTurntable;
  const label = labelOf(speed);
  return <div className="col" role="group" aria-label="转盘控制" style={{ gap: 5, borderTop: "1px solid var(--line)", paddingTop: 10 }}>
    <div className="row" style={{ justifyContent: "space-between" }}>
      <label className="lbl" htmlFor="turntable-speed">转盘 · 转速</label>
      <b className="mono" style={{ fontSize: "var(--fs-xs)" }}>{label}</b>
    </div>
    <div style={{ position: "relative" }}>
      <span aria-hidden style={{ position: "absolute", left: "50%", top: 0, bottom: 0, borderLeft: "1px solid var(--text-faint)", pointerEvents: "none" }} />
      <input id="turntable-speed" type="range" min={-100} max={100} step={1} value={speed}
        disabled={!status?.connected} aria-valuetext={label} aria-describedby="turntable-help"
        style={{ width: "100%", touchAction: "none", position: "relative" }}
        onChange={(e) => setTurntableSpeed(Number(e.currentTarget.value))} onPointerCancel={stop} onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); stop(); } }} />
    </div>
    <div className="row lbl" style={{ justifyContent: "space-between", fontSize: "var(--fs-xs)" }}>
      <span>↶ 逆时针</span><span>0</span><span>顺时针 ↷</span>
    </div>
    <div className="row" style={{ justifyContent: "space-between" }}>
      <span className="lbl" style={{ fontSize: "var(--fs-xs)" }}>B 臂 USB · {status?.connected ? "已连接" : status ? "未连接" : "连接中…"}</span>
      <button className="btn" type="button" onClick={stop}>停止</button>
    </div>
    <span id="turntable-help" className="lbl" style={{ fontSize: "var(--fs-xs)" }}>
      {status?.error || "松手保持速度；回中停止；切到编排照样转，切到 A 臂、点别的窗口或断线自动停止"}
    </span>
    {status && !status.connected && <button className="btn" type="button" onClick={reconnectTurntable}>重新连接转盘</button>}
  </div>;
}

/** 编排: what the turntable is doing, with a stop button; only while its channel is open. */
export function TurntableBadge() {
  const open = useTurntable((s) => s.open);
  const speed = useTurntable((s) => s.speed);
  const connected = useTurntable((s) => !!s.status?.connected);
  if (!open) return null;
  return (
    <div className="row" role="group" aria-label="转盘" style={{ gap: 6 }}>
      <span className="lbl mono" style={{ fontSize: "var(--fs-xs)" }}>转盘 · {connected ? labelOf(speed) : "未连接"}</span>
      <button className="btn sm" type="button" disabled={!connected || speed === 0} onClick={stopTurntable}>停转</button>
    </div>
  );
}
