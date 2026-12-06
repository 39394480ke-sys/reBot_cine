// Top status bar and the fault banner under it.

import { AIChatButton } from "./AIChat";
import { CameraLevelButton } from "./CameraLevelButton";
import { useGates } from "./useGates";
import { STATE_TEXT } from "../logic/gating";
import { run } from "../logic/link";
import { useStore } from "../logic/store";
import { boardName } from "../logic/board";
import { pickMotionMode } from "../logic/teleop";

export function StatusBar() {
  const g = useGates();
  const arm = useStore((s) => s.arm);
  const dualSim = useStore((s) => s.dualSim);
  const armName = dualSim ? "机械臂 " + arm : "机械臂";
  const [stateText, stateColor] = STATE_TEXT[g.state];
  const isSim = useStore((s) => s.status?.is_sim ?? true);
  const changingMotionMode = useStore((s) => s.changingMotionMode);
  const set = useStore((s) => s.set);
  const hand = g.state === "GRAVITY_COMP";
  const pillBase = { height: 34, padding: "0 14px", display: "flex", alignItems: "center", gap: 8, borderRadius: "var(--r)" } as const;
  return (
    <header className="status-bar" style={{
      minHeight: "var(--bar-h)", flex: "none", display: "grid", gridTemplateColumns: "minmax(0, 1fr) auto minmax(0, 1fr)", alignItems: "center", gap: 12, padding: "8px 12px",
      background: "var(--bar)", borderBottom: "1px solid var(--line)", position: "relative", zIndex: 6,
    }}>
      <div className="status-devices">
        <div title={`由${boardName()}启动参数决定，网页不能切换`} style={{
          ...pillBase, background: isSim ? "var(--accent)" : "var(--warn)", color: isSim ? "var(--accent-ink)" : "var(--warn-ink)",
        }}>
          <b style={{ fontSize: 15, letterSpacing: ".06em" }}>{isSim ? "仿真" : "真机"}</b>
          <span className="mono" style={{ fontSize: "var(--fs-xs)", fontWeight: 600 }}>{isSim ? "SIM" : "REAL"}</span>
        </div>
        <CameraLevelButton className="camera-level-shortcut" />
        <CameraLevelButton className="camera-level-shortcut" rollOnly />
      </div>
      <AIChatButton />
      <div className="status-actions">
        {g.stop && <button className="btn warn" type="button" onClick={() => run("pause")}>{g.stop}</button>}
        {hand && <button className="btn" type="button" disabled={!g.handOff || changingMotionMode}
          onClick={() => void pickMotionMode(useStore.getState().mode)}>退出手推</button>}
        {g.online && (
          <div style={{ ...pillBase, background: "var(--raised)", border: "1px solid " + stateColor,
            padding: "0 10px", whiteSpace: "nowrap" }}>
            <span className="dot" aria-hidden="true" style={{ background: stateColor }} />
            <b style={{ color: stateColor }}>{armName} · {stateText}</b>
          </div>
        )}
        <button className="btn" type="button" aria-haspopup="dialog" onClick={() => set({ overlay: "settings" })}>设置</button>
      </div>
    </header>
  );
}

export function FaultBanner() {
  const fault = useStore((s) => (s.conn === "online" && s.status?.state === "FAULT" ? s.status.fault ?? null : null));
  const g = useGates();
  if (!fault && g.state !== "FAULT") return null;
  return (
    <div style={{
      position: "absolute", top: "var(--bar-h)", left: 0, right: 0, minHeight: 46, zIndex: 5, display: "flex", flexWrap: "wrap",
      alignItems: "center", gap: 14, padding: "6px 16px", background: "var(--danger-deep)", color: "#fff", boxShadow: "0 6px 18px rgba(0,0,0,.4)",
    }}>
      <span style={{ height: 24, padding: "0 9px", display: "flex", alignItems: "center", borderRadius: 4, background: "#fff", color: "var(--danger-deep)", fontWeight: 700 }}>故障</span>
      <span className="mono">{fault?.code ?? ""}</span>
      <span style={{ fontSize: "var(--fs-md)" }}>{fault?.message ?? ""}</span>
      <span className="grow" />
      <button className="btn" type="button" disabled={!g.ackFault} onClick={() => run("ack_fault")}
        style={{ height: 30, background: "#fff", color: "#2a0f0c", borderColor: "#fff", fontWeight: 600 }}>确认故障</button>
    </div>
  );
}
