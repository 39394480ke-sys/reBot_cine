// Top status bar and the fault banner under it.

import { AIChatButton } from "./AIChat";
import { useGates } from "./useGates";
import { STATE_TEXT } from "../logic/gating";
import { run } from "../logic/link";
import { useStore } from "../logic/store";
import { boardName } from "../logic/board";
import { pickMotionMode } from "../logic/teleop";

export function StatusBar() {
  const g = useGates();
  const isSim = useStore((s) => s.status?.is_sim ?? true);
  const conn = useStore((s) => s.conn);
  const changingMotionMode = useStore((s) => s.changingMotionMode);
  const set = useStore((s) => s.set);
  const [stateText, stateColor] = STATE_TEXT[g.state];
  const hand = g.state === "GRAVITY_COMP";
  const pillBase = { height: 34, padding: "0 14px", display: "flex", alignItems: "center", gap: 8, borderRadius: "var(--r)" } as const;
  const pairBtn = (on: boolean) => ({
    height: 32, padding: "0 14px", border: 0, fontWeight: 600, cursor: on ? "pointer" : "not-allowed",
    background: "var(--raised)", color: on ? "var(--text)" : "var(--text-off)",
  });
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
      </div>
      <AIChatButton />
      <div className="status-actions">
        {g.stop && <button className="btn warn" type="button" onClick={() => run("pause")}>{g.stop}</button>}
        {hand && <button className="btn" type="button" disabled={!g.handOff || changingMotionMode}
          onClick={() => void pickMotionMode(useStore.getState().mode)}>退出手推</button>}
        <div style={{ display: "flex", alignItems: "center", justifyContent: "flex-end", flexWrap: "wrap", gap: 8, maxWidth: "100%" }}>
          {conn === "online" && <div aria-label={`机械臂状态：${stateText}`} style={{ ...pillBase, background: "var(--raised)", border: `1px solid ${stateColor}`, whiteSpace: "nowrap", padding: "0 10px" }}>
            <span className="dot" style={{ background: stateColor }} />
            <b style={{ fontSize: 15, color: stateColor }}>{stateText}</b>
          </div>}
          {g.control === "mine" && <button className="btn sm" type="button" onClick={() => run("release_control")}>释放控制权</button>}
          {g.control === "none" && <button className="btn sm primary" type="button" disabled={!g.online} onClick={() => run("acquire_control")}>获取控制权</button>}
          {g.control === "other" && (
            <span style={{ height: 26, padding: "0 10px", display: "flex", alignItems: "center", borderRadius: 13, border: "1px solid var(--warn)", color: "var(--warn)", fontWeight: 600, whiteSpace: "nowrap" }}>
              只读 · 另一页面持有
            </span>
          )}
          <div style={{ display: "flex", border: "1px solid var(--line)", borderRadius: "var(--r)", overflow: "hidden", whiteSpace: "nowrap" }}>
            <button type="button" disabled={!g.enable} onClick={() => run("enable")}
              style={{ ...pairBtn(g.enable), ...(g.enable ? { background: "var(--text)", color: "var(--bg)" } : {}) }}>启用</button>
            <button type="button" disabled={!g.disable} title={g.disable ? "" : g.disableHint} onClick={() => set({ overlay: "disable" })}
              style={{ ...pairBtn(g.disable), borderLeft: "1px solid var(--line)" }}>停放并停用</button>
          </div>
        </div>
        <button className="btn" type="button" onClick={() => set({ overlay: "settings" })}>设置</button>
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
