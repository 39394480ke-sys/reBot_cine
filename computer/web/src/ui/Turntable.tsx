import { useEffect, useRef, useState } from "react";
import type { TurntableCommand, TurntableStatus } from "../contracts";
import { useStore } from "../logic/store";

/** The board the turntable servo is plugged into (B arm); computer/service/turntable.py uses the same. */
export const TURNTABLE_HOST = "192.168.25.202";

export function TurntableControls() {
  const [speed, setSpeed] = useState(0);
  const [status, setStatus] = useState<TurntableStatus | null>(null);
  const [attempt, setAttempt] = useState(0);
  const socket = useRef<WebSocket | null>(null);
  const value = useRef(0);
  const token = useRef("");
  const seq = useRef(0);
  const heard = useRef(0);
  const send = () => {
    const ws = socket.current;
    if (ws?.readyState === WebSocket.OPEN && token.current && ws.bufferedAmount === 0) {
      const command = { seq: ++seq.current, speed: value.current / 100, token: token.current } satisfies TurntableCommand;
      ws.send(JSON.stringify(command));
    }
  };
  const stop = () => { value.current = 0; setSpeed(0); send(); };
  useEffect(() => {
    value.current = 0; setSpeed(0); token.current = ""; setStatus(null);
    let alive = true;
    const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/turntable`);
    socket.current = ws;
    ws.onmessage = (event) => {
      if (!alive) return;
      try {
        const s: TurntableStatus = JSON.parse(event.data);
        setStatus(s); heard.current = performance.now(); token.current = s.token ?? "";
        useStore.getState().set({ turntableAngle: s.connected ? s.position ?? null : null });
        if (!s.connected) { value.current = 0; setSpeed(0); token.current = ""; }
      } catch { ws.close(); }
    };
    ws.onclose = () => {
      if (!alive) return;
      value.current = 0; setSpeed(0); token.current = "";
      useStore.getState().set({ turntableAngle: null });
      setStatus((s) => ({ ...s, connected: false, speed: 0, token: "", host: TURNTABLE_HOST, error: s?.error || "连接已断开，已请求转盘停止" }));
    };
    const timer = window.setInterval(() => {
      if (performance.now() - heard.current > 450 && value.current !== 0) {
        stop(); ws.close(); return;
      }
      if (document.hidden) stop();
      send();
    }, 150);
    const hide = () => { if (document.hidden) stop(); };
    window.addEventListener("blur", stop);
    window.addEventListener("pagehide", stop);
    document.addEventListener("visibilitychange", hide);
    return () => {
      stop(); alive = false; clearInterval(timer);
      window.removeEventListener("blur", stop);
      window.removeEventListener("pagehide", stop);
      document.removeEventListener("visibilitychange", hide);
      ws.close(); socket.current = null;
      useStore.getState().set({ turntableAngle: null });
    };
  }, [attempt]);
  const label = speed === 0 ? "停止 · 0" : `${speed < 0 ? "逆时针" : "顺时针"} ${Math.abs(speed)}%`;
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
        onChange={(e) => {
          if (!status?.connected || performance.now()-heard.current > 450) return stop();
          const n = Number(e.currentTarget.value);
          value.current = Math.abs(n) <= 3 ? 0 : n; setSpeed(value.current); send();
        }} onPointerCancel={stop} onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); stop(); } }} />
    </div>
    <div className="row lbl" style={{ justifyContent: "space-between", fontSize: "var(--fs-xs)" }}>
      <span>↶ 逆时针</span><span>0</span><span>顺时针 ↷</span>
    </div>
    <div className="row" style={{ justifyContent: "space-between" }}>
      <span className="lbl" style={{ fontSize: "var(--fs-xs)" }}>B 臂 USB · {status?.connected ? "已连接" : status ? "未连接" : "连接中…"}</span>
      <button className="btn" type="button" onClick={stop}>停止</button>
    </div>
    <span id="turntable-help" className="lbl" style={{ fontSize: "var(--fs-xs)" }}>
      {status?.error || "松手保持速度；回中停止，切走页面自动停止"}
    </span>
    {status && !status.connected && <button className="btn" type="button" onClick={() => setAttempt((v) => v+1)}>重新连接转盘</button>}
  </div>;
}
