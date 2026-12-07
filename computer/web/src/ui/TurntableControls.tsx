import {
  reconnectTurntable, setSimTurntableSpeed, setTurntableSpeed, stopTurntable, useSimTurntable, useTurntable,
} from "../logic/turntable";
import { useStore } from "../logic/store";

export function TurntableControls() {
  const simulated = useStore((s) => s.dualSim && s.arm === 2 && !!s.tableScene && s.armStatuses[2]?.is_sim === true);
  const simSpeed = useSimTurntable((s) => s.speed);
  const { open, speed: hardwareSpeed, status } = useTurntable();
  if (!simulated && !open) return null;
  const speed = simulated ? simSpeed : hardwareSpeed;
  const ready = simulated || !!status?.connected;
  const set = simulated ? setSimTurntableSpeed : setTurntableSpeed;
  const direction = speed < 0 ? "逆时针" : "顺时针";
  return (
    <div className="card col" role="group" aria-label="转盘控制" style={{ gap: 5, padding: 10 }}>
      <label className="row lbl" htmlFor="remote-turntable-speed" style={{ justifyContent: "space-between" }}>
        <span>{simulated ? "仿真转盘转速" : "转盘转速"}</span>
        <b className="mono">{speed ? direction + " " + Math.abs(speed) + "%" : "停止"}</b>
      </label>
      <input id="remote-turntable-speed" type="range" min={-100} max={100} step={1} value={speed}
        aria-valuetext={speed ? direction + " " + Math.abs(speed) + "%" : "停止"}
        disabled={!ready} style={{ width: "100%", accentColor: "var(--accent)" }}
        onChange={(e) => set(e.currentTarget.valueAsNumber)} />
      <div className="row lbl" style={{ justifyContent: "space-between" }}>
        <span>逆时针</span><span>0</span><span>顺时针</span>
      </div>
      <div className="row" style={{ justifyContent: "space-between", gap: 6 }}>
        <span className="dim">{simulated ? "机械臂 2 · 仿真" : status?.connected ? "B 臂 USB · 已连接" :
          status ? "B 臂 USB · 未连接" : "连接中…"}</span>
        <button className="btn sm" type="button" onClick={simulated ? () => setSimTurntableSpeed(0) : stopTurntable} disabled={!speed}>停转</button>
      </div>
      {!simulated && status && !status.connected && (
        <button className="btn sm" type="button" onClick={reconnectTurntable}>重新连接转盘</button>
      )}
    </div>
  );
}
