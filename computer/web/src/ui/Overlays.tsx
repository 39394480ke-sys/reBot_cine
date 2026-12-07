// Dialogs, the settings drawer and the toast.

import { captureThumbnail } from "../logic/track";
import { useEffect, useState } from "react";
import { CameraLibrary } from "./CameraLibrary";
import { setSimTurntableSpeed, useSimTurntable } from "../logic/turntable";
import { Library } from "./compose/Library";
import { STATE_TEXT } from "../logic/gating";
import { useGates } from "./useGates";
import { disconnectSimArm, reconnect, run, runArmCommand } from "../logic/link";
import { sync } from "../logic/local";
import { type Arm, type Conn, type Frame, type Mode, useStore } from "../logic/store";
import { pickMotionMode } from "../logic/teleop";
import { armHasCamera } from "../logic/tableScene";
import { boardName } from "../logic/board";

const close = () => useStore.getState().set({ overlay: null });
const settingRow = { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 } as const;

function useEscape(dismiss = close) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && dismiss();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [dismiss]);
}

function DisableDialog({ arm, onClose }: { arm: Arm; onClose: () => void }) {
  const g = useGates(arm);
  const dualSim = useStore((s) => s.dualSim);
  const confirm = () => {
    if (!g.disable) return;
    onClose();
    void runArmCommand(arm, "disable");
  };
  return (
    <div className="backdrop" onClick={onClose}>
      <div className="dlg" role="dialog" aria-modal="true" aria-labelledby="disable-title" onClick={(e) => e.stopPropagation()}>
        <h4 id="disable-title">停放并停用机械臂{dualSim ? " " + arm : ""}？</h4>
        <span style={{ fontSize: 15, lineHeight: 1.6 }}>机械臂会先低速回到停放位，再解除电机保持。途中可点「停止停放」，让机械臂停在原地并保持姿态。</span>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" type="button" autoFocus onClick={onClose}>取消</button>
          <button className="btn danger" type="button" disabled={!g.disable} onClick={confirm}>停放并停用</button>
        </div>
      </div>
    </div>
  );
}

function SaveDialog() {
  useEscape();
  const count = useStore((s) => s.keyposes.length);
  const camera = useStore((s) => s.status?.camera.name ?? "");
  const [name, setName] = useState(`常用节点 ${count + 1}`);
  const save = async () => {
    close();
    const r = await run("save_keypose", { name: name.trim() || "未命名", thumb: captureThumbnail() ?? undefined });
    if (r.ok) await sync(true);
  };
  return (
    <div className="backdrop" onClick={close}>
      <div className="dlg" onClick={(e) => e.stopPropagation()}>
        <h4>存为常用节点</h4>
        <label className="lbl" htmlFor="pname">名称</label>
        <input id="pname" className="txt" autoFocus value={name} onChange={(e) => setName(e.target.value)}
          onFocus={(e) => e.target.select()} onKeyDown={(e) => e.key === "Enter" && save()} />
        <span className="lbl">记录当前实测关节角和相机位姿，以及挂载的相机 {camera === "none" ? "无相机" : camera}。</span>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" type="button" onClick={close}>取消</button>
          <button className="btn primary" type="button" onClick={save}>保存</button>
        </div>
      </div>
    </div>
  );
}

function FindPositionSettings() {
  const g = useGates();
  const hand = g.state === "GRAVITY_COMP";
  const changing = useStore((s) => s.changingMotionMode);
  const mode = useStore((s) => s.mode);
  const frame = useStore((s) => s.frame);
  const speed = useStore((s) => s.speed);
  const set = useStore((s) => s.set);
  const hasCamera = useStore((s) => armHasCamera(s.dualSim, s.arm));
  const handHint = g.handNeedsCalib ? "当前相机需先做负载校准"
    : !g.mine ? "需先连接并获取控制权" : "启用后处于保持状态才能手推";
  return (
    <section className="col" aria-labelledby="find-position-settings" style={{ gap: 10 }}>
      <b id="find-position-settings" style={{ fontSize: "var(--fs-md)" }}>找机位设置</b>
      <div className="col">
        <span className="lbl">运动模式</span>
        <div className="seg" role="group" aria-label="运动模式">
          <button type="button" className={hand ? "on" : ""} aria-pressed={hand}
            disabled={changing || (!hand && !g.handOn)} title={!hand && !g.handOn ? handHint : undefined}
            onClick={() => void pickMotionMode("hand")}>手动控制（手推）</button>
          {([["ee", "遥控控制"], ["target", "目标锁定"]] as [Mode, string][]).map(([k, l]) => (
            <button key={k} type="button" className={!hand && mode === k ? "on" : ""} aria-pressed={!hand && mode === k}
              disabled={changing || (hand && !g.handOff)} onClick={() => void pickMotionMode(k)}>{l}</button>
          ))}
        </div>
        {!hand && g.handNeedsCalib && <span className="lbl" style={{ color: "var(--warn)" }}>{handHint}</span>}
      </div>
      {hand && <span className="dim">手推中。选「遥控控制」或「目标锁定」退出手推。</span>}
      <div className="col">
        <span className="lbl">坐标系</span>
        <div className="seg" role="group" aria-label="坐标系" title={hand || mode !== "ee" ? "坐标系只用于遥控控制" : undefined}>
          {([["camera", hasCamera ? "相机" : "末端"], ["base", "基座"]] as [Frame, string][]).map(([k, l]) => (
            <button key={k} type="button" className={frame === k ? "on" : ""} aria-pressed={frame === k}
              disabled={hand || mode !== "ee" || changing} onClick={() => set({ frame: k })}>{l}</button>
          ))}
        </div>
      </div>
      <div className="col" style={{ gap: 4 }}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <label className="lbl" htmlFor="speed">总速度倍率</label>
          <b className="mono">{speed}%</b>
        </div>
        <input id="speed" type="range" min={5} max={100} step={5} value={speed} disabled={hand || changing} onChange={(e) => set({ speed: +e.target.value })} />
      </div>
    </section>
  );
}

const connectionText: Record<Conn, string> = {
  connecting: "连接中…", online: "已连接", offline: "未连接 · 重试中", disconnected: "已断开",
};

function ArmConnectionCard({ arm, dualSim, onDisable }: {
  arm: Arm;
  dualSim: boolean;
  onDisable: (arm: Arm) => void;
}) {
  const g = useGates(arm);
  const connection = useStore((s) => s.armConnections[arm]);
  const controlling = useStore((s) => s.arm === arm);
  const isSim = useStore((s) => s.armStatuses[arm]?.is_sim);
  const [stateText, stateColor] = STATE_TEXT[g.state];
  const conn = connection?.state;
  return (
    <div className="card col" role="group" aria-labelledby={"connection-arm-" + arm} style={{ gap: 10, padding: 12 }}>
      <div style={settingRow}>
        <b id={"connection-arm-" + arm}>{dualSim ? "机械臂 " + arm : "机械臂"}</b>
        {dualSim && controlling && <span className="lbl">当前遥控</span>}
        {!dualSim && isSim !== undefined && <span className="lbl">{isSim ? "仿真" : "真机"}</span>}
      </div>
      <div style={settingRow}>
        <span className="mono" title={boardName() + "地址"}>{connection?.address ?? "—"}</span>
        <span className="row">
          <span className="dot" style={{ background: g.online ? "var(--ok)" : "var(--warn)" }} />
          {conn ? connectionText[conn] : "正在读取配置…"}
        </span>
      </div>
      <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
        <button className="btn sm" type="button" disabled={!conn} onClick={() => reconnect(arm)}>
          {conn === "disconnected" ? "连接" : "重新连接"}
        </button>
        {dualSim && conn && conn !== "disconnected" && (
          <button className="btn sm" type="button" onClick={() => disconnectSimArm(arm)}>断开</button>
        )}
      </div>
      {g.online && (
        <div className="col" style={{ gap: 8, borderTop: "1px solid var(--line)", paddingTop: 8 }}>
          <div style={settingRow}>
            <b style={{ color: stateColor }}>{stateText}</b>
            <span className="lbl">
              {g.control === "mine" ? "本页面持有控制权" : g.control === "other" ? "另一页面持有控制权" : "未获取控制权"}
            </span>
          </div>
          <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
            {g.control === "mine" ? (
              <button className="btn sm" type="button" onClick={() => runArmCommand(arm, "release_control")}>释放控制权</button>
            ) : (
              <button className="btn sm" type="button" disabled={g.control === "other"}
                onClick={() => runArmCommand(arm, "acquire_control")}>获取控制权</button>
            )}
            <button className="btn sm primary" type="button" disabled={!g.enable}
              onClick={() => runArmCommand(arm, "enable")}>启用</button>
            <button className="btn sm outline-danger" type="button" disabled={!g.disable}
              title={g.disable ? undefined : g.disableHint} onClick={() => onDisable(arm)}>停放并停用</button>
            {g.stop && <button className="btn sm warn" type="button" onClick={() => runArmCommand(arm, "pause")}>{g.stop}</button>}
          </div>
        </div>
      )}
    </div>
  );
}

function ConnectionControls({ onDisable }: { onDisable: (arm: Arm) => void }) {
  const dualSim = useStore((s) => s.dualSim);
  const arms: Arm[] = dualSim ? [1, 2] : [1];
  return (
    <section className="col" aria-labelledby="connection-controls" style={{ gap: 10 }}>
      <b id="connection-controls" style={{ fontSize: "var(--fs-md)" }}>连接管理</b>
      {arms.map((arm) => <ArmConnectionCard key={arm} arm={arm} dualSim={dualSim} onDisable={onDisable} />)}
    </section>
  );
}

function SettingsDrawer() {
  const [disableArm, setDisableArm] = useState<Arm | null>(null);
  const cancelDisable = () => setDisableArm(null);
  useEscape(disableArm === null ? close : cancelDisable);
  const frustum = useStore((s) => s.frustum);
  const grid = useStore((s) => s.grid);
  const cross = useStore((s) => s.cross);
  const simMode = useStore((s) => s.status?.is_sim === true);
  const hasCamera = useStore((s) => armHasCamera(s.dualSim, s.arm));
  const simMoving = useStore((s) => s.simMoving);
  const tableScene = useStore((s) => s.tableScene);
  const simSpin = useSimTurntable((s) => s.speed !== 0);
  const set = useStore((s) => s.set);
  if (disableArm !== null) return <DisableDialog arm={disableArm} onClose={cancelDisable} />;
  return (
    <div className="backdrop" style={{ background: "rgba(6,8,10,.4)", display: "block" }} onClick={close}>
      <div role="dialog" aria-modal="true" aria-labelledby="settings-title" onClick={(e) => e.stopPropagation()} style={{
        position: "absolute", top: 0, right: 0, bottom: 0, width: 420, maxWidth: "100%", background: "var(--card)",
        borderLeft: "1px solid var(--line-2)", boxShadow: "-20px 0 60px rgba(0,0,0,.5)", display: "flex", flexDirection: "column",
      }}>
        <div className="row" style={{ height: "var(--bar-h)", flex: "none", padding: "0 12px 0 16px", borderBottom: "1px solid var(--line)" }}>
          <b id="settings-title" style={{ fontSize: "var(--fs-md)" }}>设置</b><span className="grow" />
          <button className="btn sm" type="button" autoFocus onClick={close}>关闭</button>
        </div>
        <div style={{ flex: 1, overflow: "auto", padding: "18px 16px", display: "flex", flexDirection: "column", gap: 22 }}>
          <ConnectionControls onDisable={setDisableArm} />
          <div style={{ borderTop: "1px solid var(--line)" }} />
          <FindPositionSettings />
          <div className="col" style={{ gap: 10 }}>
            <span className="lbl">显示</span>
            <button type="button" onClick={() => set({ frustum: !frustum })}
              style={{ ...settingRow, border: 0, background: "transparent", padding: 0, cursor: "pointer" }}>
              三维视图显示相机视锥<span className={`sw ${frustum ? "on" : ""}`} />
            </button>
          </div>
          <div className="col" style={{ gap: 10 }}>
            <span className="lbl">监视器</span>
            <button type="button" role="switch" aria-checked={grid} onClick={() => set({ grid: !grid })}
              style={{ ...settingRow, border: 0, background: "transparent", padding: 0, cursor: "pointer" }}>
              九宫格<span className={`sw ${grid ? "on" : ""}`} />
            </button>
            <button type="button" role="switch" aria-checked={cross} onClick={() => set({ cross: !cross })}
              style={{ ...settingRow, border: 0, background: "transparent", padding: 0, cursor: "pointer" }}>
              中心十字<span className={`sw ${cross ? "on" : ""}`} />
            </button>
          </div>
          {simMode && (
            <div className="col" style={{ gap: 10 }}>
              <span className="lbl">仿真场景</span>
              <button type="button" role="switch" aria-checked={tableScene ? simSpin : simMoving}
                onClick={() => tableScene ? setSimTurntableSpeed(simSpin ? 0 : 100) : set({ simMoving: !simMoving })}
                title={tableScene ? "仿真转盘一圈 20 秒" : "仿真目标物沿固定路线绕圈，一圈 20 秒"}
                style={{ ...settingRow, border: 0, background: "transparent", padding: 0, cursor: "pointer" }}>
                {tableScene ? "仿真转盘转动" : "仿真目标物移动"}<span className={`sw ${(tableScene ? simSpin : simMoving) ? "on" : ""}`} />
              </button>
            </div>
          )}
          {hasCamera && <CameraLibrary />}
        </div>
      </div>
    </div>
  );
}

export function Overlays() {
  const overlay = useStore((s) => s.overlay);
  const toast = useStore((s) => s.toast);
  return (
    <>
      {overlay === "save" && <SaveDialog />}
      {overlay === "settings" && <SettingsDrawer />}
      {overlay === "library" && <Library />}
      {toast && (
        <div role="status" style={{
          position: "fixed", left: "50%", bottom: 20, transform: "translateX(-50%)", zIndex: 50, maxWidth: "min(640px, calc(100% - 32px))",
          padding: "10px 16px", borderRadius: "var(--r-card)", background: "var(--raised-2)", boxShadow: "var(--shadow)",
          border: `1px solid ${toast.bad ? "var(--danger)" : "var(--line-2)"}`,
        }}>{toast.text}</div>
      )}
    </>
  );
}
