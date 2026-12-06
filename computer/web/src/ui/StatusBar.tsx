// Top status bar and the fault banner under it.

import { ModeStrip } from "./AIChat";
import { GripperControls } from "./Gripper";
import { useGates } from "./useGates";
import { STATE_TEXT, cameraLabel, isCalibrated } from "../logic/gating";
import { run } from "../logic/link";
import { useStore } from "../logic/store";
import { boardName } from "../logic/board";
import { switchArm } from "../logic/arms";

/** A / B: which arm the page shows; the other one shows its state. Hidden with one arm. */
function ArmSwitch() {
  const arms = useStore((s) => s.arms);
  const arm = useStore((s) => s.arm);
  const brief = useStore((s) => s.armBrief);
  if (arms.length < 2) return null;
  return (
    <>
      <div role="radiogroup" aria-label="机械臂" style={{ display: "flex", gap: 2, padding: 2, border: "1px solid var(--line-2)", borderRadius: "var(--r)" }}>
        {arms.map((a) => {
          const cur = a.id === arm;
          const b = brief[a.id];
          const [text, color] = b?.conn === "online" && b.state ? STATE_TEXT[b.state] : STATE_TEXT.OFFLINE;
          const fault = !cur && b?.state === "FAULT";
          return (
            <button key={a.id} type="button" role="radio" aria-checked={cur} onClick={() => void switchArm(a.id)}
              title={cur ? `正在操作 ${a.name} 臂（${a.host}）` : `切到 ${a.name} 臂（${a.host}）：${text}`}
              style={{
                height: 30, minWidth: 44, padding: "0 12px", display: "flex", alignItems: "center", justifyContent: "center", gap: 7,
                border: fault ? "1px solid var(--danger)" : 0, borderRadius: "calc(var(--r) - 2px)", fontWeight: 700,
                background: cur ? "var(--text)" : fault ? "var(--danger-deep)" : "transparent",
                color: cur ? "var(--bg)" : fault ? "#fff" : "var(--text-dim)", cursor: cur ? "default" : "pointer",
              }}>
              <span style={{ fontSize: 15 }}>{a.name}</span>
              {!cur && <>
                <span className="dot" style={{ background: fault ? "#fff" : color }} />
                <span style={{ fontSize: "var(--fs-sm)", fontWeight: 600, color: fault ? "#fff" : color }}>{text}</span>
              </>}
            </button>
          );
        })}
      </div>
      <span className="sep" />
    </>
  );
}

function CameraMenu({ canSwitch }: { canSwitch: boolean }) {
  const open = useStore((s) => s.camMenu);
  const cameras = useStore((s) => s.cameras);
  const current = useStore((s) => s.status?.camera.name ?? null);
  const set = useStore((s) => s.set);
  const pick = async (name: string) => {
    set({ camMenu: false });
    if (name !== current) await run("set_camera", { name });
  };
  return (
    <div style={{ position: "relative" }}>
      <button className="btn" type="button" onClick={() => set({ camMenu: !open })}>
        <span className="lbl">相机</span>{current ? cameraLabel(current) : "—"}
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <path d="M2 3.5 5 6.5 8 3.5" fill="none" stroke="var(--text-dim)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open && (
        <div style={{
          position: "absolute", top: 40, left: 0, width: 300, padding: 6, background: "var(--raised)", border: "1px solid var(--line-2)",
          borderRadius: "var(--r-card)", boxShadow: "var(--shadow)", zIndex: 30,
        }}>
          <div className="lbl" style={{ padding: "8px 10px 6px" }}>当前挂载的相机</div>
          {cameras.map((c) => {
            const cur = c.name === current;
            const cal = isCalibrated(c);
            return (
              <button key={c.name} type="button" disabled={!canSwitch && !cur} onClick={() => pick(c.name)}
                style={{
                  width: "100%", height: 38, padding: "0 10px", display: "flex", alignItems: "center", justifyContent: "space-between",
                  border: 0, borderRadius: "var(--r-sm)", background: cur ? "var(--hover)" : "transparent",
                  color: !canSwitch && !cur ? "var(--text-off)" : "var(--text)", cursor: canSwitch ? "pointer" : "not-allowed",
                }}>
                <span>{cameraLabel(c.name)}</span>
                <span className="mono" style={{ fontSize: "var(--fs-xs)", color: cal ? "var(--text-dim)" : "var(--warn)" }}>
                  {cur ? "当前" : cal ? "已校准" : "未校准"}
                </span>
              </button>
            );
          })}
          <div style={{ margin: "6px 4px 2px", padding: "8px 6px 4px", borderTop: "1px solid var(--line)", fontSize: "var(--fs-sm)", lineHeight: 1.5, color: canSwitch ? "var(--text-dim)" : "var(--warn)" }}>
            {canSwitch ? "切换后三维视图的相机视锥随之更新。" : "只在「未使能」或「保持」时能切换，并且要持有控制权。"}
          </div>
        </div>
      )}
    </div>
  );
}

export function StatusBar() {
  const g = useGates();
  const isSim = useStore((s) => s.status?.is_sim ?? true);
  const conn = useStore((s) => s.conn);
  const address = useStore((s) => s.piAddress);
  const tab = useStore((s) => s.tab);
  const pad = useStore((s) => s.padConnected);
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
        <ArmSwitch />
        <div title={`由${boardName()}启动参数决定，网页不能切换`} style={{
          ...pillBase, background: isSim ? "var(--accent)" : "var(--warn)", color: isSim ? "var(--accent-ink)" : "var(--warn-ink)",
        }}>
          <b style={{ fontSize: 15, letterSpacing: ".06em" }}>{isSim ? "仿真" : "真机"}</b>
          <span className="mono" style={{ fontSize: "var(--fs-xs)", fontWeight: 600 }}>{isSim ? "SIM" : "REAL"}</span>
        </div>
        {conn === "online" && <div style={{ ...pillBase, minWidth: 112, background: "var(--raised)", border: `1px solid ${stateColor}` }}>
          <span className="dot" style={{ background: stateColor }} />
          <b style={{ fontSize: 15, color: stateColor }}>{stateText}</b>
        </div>}
        <span className="sep" />
        <button className="btn ghost" type="button" title={address} onClick={() => set({ overlay: "settings" })}>
          <span className="dot" style={{ background: conn === "online" ? "var(--ok)" : "var(--warn)" }} />
          {conn === "online" ? "已连接" : conn === "connecting" ? "连接中…" : "重连中…"}
        </button>
        <div className="row" style={{ padding: "0 4px" }}>
          {g.control === "mine" && <button className="btn sm" type="button" onClick={() => run("release_control")}>释放控制权</button>}
          {g.control === "none" && <>
            <button className="btn sm primary" type="button" disabled={!g.online} onClick={() => run("acquire_control")}>获取控制权</button>
          </>}
          {g.control === "other" && (
            <span style={{ height: 26, padding: "0 10px", display: "flex", alignItems: "center", borderRadius: 13, border: "1px solid var(--warn)", color: "var(--warn)", fontWeight: 600 }}>
              只读 · 另一页面持有
            </span>
          )}
        </div>
        <div className="row" title={pad ? "已连接" : "未连接"} style={{ padding: "0 4px" }}>
          <span className="lbl">手柄</span>
          <span className="dot" style={{ background: pad ? "var(--ok)" : "var(--text-off)" }} />
        </div>
        <CameraMenu canSwitch={g.setCamera} />
      </div>
      <ModeStrip tab={tab} onFind={() => set({ tab: "find" })}
        onCompose={() => set({ tab: "compose", screenHeld: null, source: null })} />
      <div className="status-actions">
        <GripperControls />
        {g.stop && <button className="btn warn" type="button" onClick={() => run("pause")}>{g.stop}</button>}
        <div className="col" style={{ alignItems: "flex-end", gap: 2 }}>
          <button className="btn" type="button" disabled={!(hand ? g.handOff : g.handOn)}
            onClick={() => run(hand ? "gravity_comp_off" : "gravity_comp_on")}>
            手推<span className={`sw ${hand ? "on" : ""}`} />
          </button>
          {g.handNeedsCalib && <span style={{ fontSize: "var(--fs-xs)", color: "var(--warn)" }}>当前相机未做负载校准</span>}
        </div>
        <div style={{ display: "flex", border: "1px solid var(--line)", borderRadius: "var(--r)", overflow: "hidden" }}>
          <button type="button" disabled={!g.enable} onClick={() => run("enable")}
            style={{ ...pairBtn(g.enable), ...(g.enable ? { background: "var(--text)", color: "var(--bg)" } : {}) }}>使能</button>
          <button type="button" disabled={!g.disable} title={g.disable ? "" : g.disableHint} onClick={() => set({ overlay: "disable" })}
            style={{ ...pairBtn(g.disable), borderLeft: "1px solid var(--line)" }}>失能</button>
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
