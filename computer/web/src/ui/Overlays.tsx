// Dialogs, the settings drawer and the toast.

import { useEffect, useState } from "react";
import { CameraLibrary } from "./CameraLibrary";
import { Library } from "./compose/Library";
import { useGates } from "./useGates";
import { reconnect, run } from "../logic/link";
import { sync } from "../logic/local";
import { type Frame, type Mode, useStore } from "../logic/store";
import { pickMotionMode } from "../logic/teleop";
import { boardName } from "../logic/board";

const close = () => useStore.getState().set({ overlay: null });

function useEscape() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);
}

function DisableDialog() {
  useEscape();
  const confirm = async () => {
    close();
    await run("disable");
  };
  return (
    <div className="backdrop" onClick={close}>
      <div className="dlg" onClick={(e) => e.stopPropagation()}>
        <h4>停放并停用机械臂？</h4>
        <span style={{ fontSize: 15, lineHeight: 1.6 }}>机械臂会先低速回到停放位，再解除电机保持。途中可点「停止停放」，让机械臂停在原地并保持姿态。</span>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" type="button" onClick={close}>取消</button>
          <button className="btn danger" type="button" onClick={confirm}>停放并停用</button>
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
    const r = await run("save_keypose", { name: name.trim() || "未命名" });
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
          {([["camera", "相机"], ["base", "基座"]] as [Frame, string][]).map(([k, l]) => (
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

function SettingsDrawer() {
  useEscape();
  const g = useGates();
  const address = useStore((s) => s.piAddress);
  const conn = useStore((s) => s.conn);
  const isSim = useStore((s) => s.status?.is_sim ?? true);
  const frustum = useStore((s) => s.frustum);
  const grid = useStore((s) => s.grid);
  const cross = useStore((s) => s.cross);
  const simMode = useStore((s) => s.status?.is_sim === true);
  const simMoving = useStore((s) => s.simMoving);
  const set = useStore((s) => s.set);
  const line = { display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 } as const;
  return (
    <div className="backdrop" style={{ background: "rgba(6,8,10,.4)", display: "block" }} onClick={close}>
      <div onClick={(e) => e.stopPropagation()} style={{
        position: "absolute", top: 0, right: 0, bottom: 0, width: 420, maxWidth: "100%", background: "var(--card)",
        borderLeft: "1px solid var(--line-2)", boxShadow: "-20px 0 60px rgba(0,0,0,.5)", display: "flex", flexDirection: "column",
      }}>
        <div className="row" style={{ height: "var(--bar-h)", flex: "none", padding: "0 12px 0 16px", borderBottom: "1px solid var(--line)" }}>
          <b style={{ fontSize: "var(--fs-md)" }}>设置</b><span className="grow" />
          <button className="btn sm" type="button" onClick={close}>关闭</button>
        </div>
        <div style={{ flex: 1, overflow: "auto", padding: "18px 16px", display: "flex", flexDirection: "column", gap: 22 }}>
          <FindPositionSettings />
          <div className="col" style={{ gap: 10 }}>
            <span className="lbl">连接</span>
            <div style={line}><span>{boardName()}地址</span><span className="mono" title="地址记在 Mac 的 data/computer/settings.json" style={{ color: "#c3c8cd" }}>{address}</span></div>
            <div style={{ ...line, justifyContent: "flex-end" }}>
              <button className="btn" type="button" onClick={reconnect}>重新连接</button>
            </div>
            <div style={line}>
              <span>状态</span>
              <span className="row"><span className="dot" style={{ background: g.online ? "var(--ok)" : "var(--warn)" }} />{conn === "online" ? "已连接" : "重连中…"}</span>
            </div>
            <div style={line}><span>运行模式</span><span className="dim" title={`由${boardName()}启动参数决定`}>{isSim ? "仿真" : "真机"}</span></div>
          </div>
          <div className="col" style={{ gap: 10 }}>
            <span className="lbl">显示</span>
            <button type="button" onClick={() => set({ frustum: !frustum })}
              style={{ ...line, border: 0, background: "transparent", padding: 0, cursor: "pointer" }}>
              三维视图显示相机视锥<span className={`sw ${frustum ? "on" : ""}`} />
            </button>
          </div>
          <div className="col" style={{ gap: 10 }}>
            <span className="lbl">监视器</span>
            <button type="button" role="switch" aria-checked={grid} onClick={() => set({ grid: !grid })}
              style={{ ...line, border: 0, background: "transparent", padding: 0, cursor: "pointer" }}>
              九宫格<span className={`sw ${grid ? "on" : ""}`} />
            </button>
            <button type="button" role="switch" aria-checked={cross} onClick={() => set({ cross: !cross })}
              style={{ ...line, border: 0, background: "transparent", padding: 0, cursor: "pointer" }}>
              中心十字<span className={`sw ${cross ? "on" : ""}`} />
            </button>
          </div>
          {simMode && (
            <div className="col" style={{ gap: 10 }}>
              <span className="lbl">仿真场景</span>
              <button type="button" role="switch" aria-checked={simMoving} onClick={() => set({ simMoving: !simMoving })}
                title="仿真相机画面里的目标物沿固定路线绕圈，一圈 20 秒；关掉就停在原地"
                style={{ ...line, border: 0, background: "transparent", padding: 0, cursor: "pointer" }}>
                仿真目标物移动<span className={`sw ${simMoving ? "on" : ""}`} />
              </button>
            </div>
          )}
          <CameraLibrary />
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
      {overlay === "disable" && <DisableDialog />}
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
