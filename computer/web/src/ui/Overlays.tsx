// Dialogs, the settings drawer and the toast.

import { captureThumbnail } from "../logic/track";
import { useEffect, useState } from "react";
import { CameraLibrary } from "./CameraLibrary";
import { Library } from "./compose/Library";
import { useGates } from "./useGates";
import { DEADZONE } from "../logic/gamepad";
import { reconnect, run } from "../logic/link";
import { sync } from "../logic/local";
import { useStore } from "../logic/store";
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
        <h4>失能</h4>
        <span style={{ fontSize: 15, lineHeight: 1.6 }}>机械臂会先低速移到停放姿态，再断开使能。途中可以点"停止回停放位"停在原地。</span>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn" type="button" onClick={close}>取消</button>
          <button className="btn danger" type="button" onClick={confirm}>回停放位并失能</button>
        </div>
      </div>
    </div>
  );
}

function SaveDialog() {
  useEscape();
  const count = useStore((s) => s.keyposes.length);
  const camera = useStore((s) => s.status?.camera.name ?? "");
  const [name, setName] = useState(`姿态 ${count + 1}`);
  const save = async () => {
    close();
    const r = await run("save_keypose", { name: name.trim() || "未命名", thumb: captureThumbnail() ?? undefined });
    if (r.ok) await sync(true);
  };
  return (
    <div className="backdrop" onClick={close}>
      <div className="dlg" onClick={(e) => e.stopPropagation()}>
        <h4>存为关键姿态</h4>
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

function PadDialog() {
  useEscape();
  const cell = { padding: "10px 12px", borderTop: "1px solid var(--line)" };
  const hd = { ...cell, borderTop: 0, background: "#202428", fontSize: "var(--fs-sm)", color: "var(--text-dim)" };
  const rows: [string, string, string][] = [
    ["左摇杆", "画面平移", "方位角 / 仰角"],
    ["RT / LT", "前 / 后（按得越深越快）", "靠近 / 远离"],
    ["右摇杆", "转头 / 俯仰", "不用"],
    ["RB / LB", "右滚 / 左滚（匀速）", "滚转（匀速）"],
  ];
  const keys: [string, string, string][] = [
    ["W / S", "画面上 / 下", "升 / 降（仰角）"],
    ["A / D", "画面左 / 右", "左 / 右（方位角）"],
    ["Q / E", "前推 / 后移", "靠近 / 远离"],
  ];
  const table = (title: string, list: [string, string, string][]) => (
    <div style={{ display: "grid", gridTemplateColumns: "110px minmax(0,1fr) minmax(0,1fr)", border: "1px solid var(--line)", borderRadius: "var(--r)", overflow: "hidden" }}>
      <span style={hd}>{title}</span><span style={hd}>末端模式</span><span style={hd}>目标锁定</span>
      {list.map(([k, a, b]) => (
        <span key={k} style={{ display: "contents" }}>
          <span className="mono" style={{ ...cell, fontWeight: 600 }}>{k}</span>
          <span style={cell}>{a}</span>
          <span style={{ ...cell, color: b === "不用" ? "var(--text-faint)" : undefined }}>{b}</span>
        </span>
      ))}
    </div>
  );
  return (
    <div className="backdrop" onClick={close}>
      <div className="dlg" style={{ width: 600 }} onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h4>手柄和键盘对照</h4>
          <button className="btn sm" type="button" onClick={close}>关闭</button>
        </div>
        {table("Xbox 手柄", rows)}
        {table("键盘", keys)}
        <span className="lbl" style={{ lineHeight: 1.6 }}>
          摇杆推出死区（{DEADZONE}）、扳机按下、肩键或键盘按住就开始动；全部松开减速停下。键盘按住就是摇杆推满的速度，快慢用总速度倍率调；
          几个键一起按时按向量相加（W+D 斜 45°）。关节模式下手柄和键盘都不起作用；网页失去焦点时当作全部松开。
          使能、失能、手推只在网页上操作。屏幕、手柄和键盘同时用时，先开始操作的那个生效。
        </span>
      </div>
    </div>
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
          <div className="col" style={{ gap: 10 }}>
            <span className="lbl">连接</span>
            <div style={line}><span>{boardName()}地址</span><span className="mono" title="地址记在 Mac 的 data/computer/arms.json，在启动器里改" style={{ color: "#c3c8cd" }}>{address}</span></div>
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
      {overlay === "pad" && <PadDialog />}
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
