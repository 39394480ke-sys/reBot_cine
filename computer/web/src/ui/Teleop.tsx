// Teleop area: mode column, the two 6-DOF panels (or the joint sliders), and the lock notice.

import { useState } from "react";
import { useGates } from "./useGates";
import { MAX_GAP, type View, triangulate, viewOf } from "../logic/triangulate";
import { Slider, Stick } from "./Controls";
import { GripperControls } from "./Gripper";
import { TurntableControls } from "./Turntable";
import { TURNTABLE_HOST } from "../logic/turntable";
import { pointAhead } from "../logic/teleop";
import { type Frame, type Mode, useStore } from "../logic/store";
import { run } from "../logic/link";
import { boardName } from "../logic/board";

const LABELS = {
  camera: {
    p1: "位置平移", distTop: "前 / +", distBot: "后 / −",
    pu: "上", pd: "下", pl: "左", pr: "右",
    ru: "抬头", rd: "低头", rl: "左转", rr: "右转",
    rollL: "左滚 / −", rollR: "右滚 / +",
  },
  base: {
    p1: "位置平移", distName: "X 前后", distTop: "前 · +X", distBot: "后 · −X", pan: "Y 左右 / Z 上下",
    pu: "上 · +Z", pd: "下 · −Z", pl: "左 · +Y", pr: "右 · −Y",
    rot: "绕 Z 转（左右）/ 绕 Y 转（上下）", ru: "上", rd: "下", rl: "左", rr: "右",
    roll: "绕 X 转", rollL: "左 / −", rollR: "右 / +",
  },
  target: {
    p1: "绕目标运动", distTop: "靠近", distBot: "远离",
    pu: "升", pd: "降", pl: "向左绕", pr: "向右绕",
    ru: "抬头", rd: "低头", rl: "左转", rr: "右转",
    rollL: "左滚 / −", rollR: "右滚 / +",
  },
};

function ModeColumn({ locked }: { locked: boolean }) {
  const mode = useStore((s) => s.mode);
  const frame = useStore((s) => s.frame);
  const speed = useStore((s) => s.speed);
  const source = useStore((s) => s.source);
  const set = useStore((s) => s.set);
  // the turntable hangs off one arm's board: only that arm shows it (switching away stops it)
  const turntableHere = useStore((s) => s.arms.find((x) => x.id === s.arm)?.host === TURNTABLE_HOST);
  const pill = (on: boolean) => ({
    flex: 1, height: 30, display: "flex", alignItems: "center", justifyContent: "center", borderRadius: "var(--r-sm)",
    border: `1px solid ${on ? "var(--accent)" : "var(--line)"}`, background: on ? "var(--accent)" : "transparent",
    color: on ? "var(--accent-ink)" : "var(--text-faint)", fontWeight: 600,
  });
  const pick = (m: Mode) => set({ mode: m, screenHeld: null, source: null });
  return (
    <div className="card" style={{ flex: "1 1 230px", maxWidth: 260, display: "flex", flexDirection: "column", gap: 12, padding: 12 }}>
      <div className="col" style={{ gap: 12, opacity: locked ? 0.55 : 1 }}>
      <div className="col">
        <span className="lbl">遥控模式</span>
        <div className="seg">
          {([["joint", "关节"], ["ee", "末端"], ["target", "目标锁定"]] as [Mode, string][]).map(([k, l]) => (
            <button key={k} type="button" className={mode === k ? "on" : ""} onClick={() => pick(k)}>{l}</button>
          ))}
        </div>
      </div>
      {mode === "ee" && (
        <div className="col">
          <span className="lbl">坐标系</span>
          <div className="seg">
            {([["camera", "相机"], ["base", "基座"]] as [Frame, string][]).map(([k, l]) => (
              <button key={k} type="button" className={frame === k ? "on" : ""} onClick={() => set({ frame: k })}>{l}</button>
            ))}
          </div>
        </div>
      )}
      {mode === "target" && <TargetPicker />}
      <div className="col" style={{ gap: 4 }}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <label className="lbl" htmlFor="speed">总速度倍率</label>
          <b className="mono">{speed}%</b>
        </div>
        <input id="speed" type="range" min={5} max={100} step={5} value={speed} onChange={(e) => set({ speed: +e.target.value })} />
      </div>
      <GripperControls />
      </div>
      {turntableHere && <TurntableControls />}
      <div className="grow" />
      <div className="col">
        <span className="lbl">输入</span>
        <div className="row" style={{ gap: 6 }}>
          <span style={pill(source === "screen")}>屏幕</span>
          <span style={pill(source === "pad")}>手柄</span>
          <span style={pill(source === "keyboard")}>键盘</span>
          <span style={pill(source === "track")}>跟踪</span>
          <button className="btn" type="button" style={{ height: 30, padding: "0 10px" }} onClick={() => set({ overlay: "pad" })}>手柄对照</button>
        </div>
      </div>
    </div>
  );
}

function TargetPicker() {
  const how = useStore((s) => s.targetHow);
  const dist = useStore((s) => s.aheadDist);
  const xyz = useStore((s) => s.manualXyz);
  const target = useStore((s) => s.target);
  const online = useStore((s) => s.conn === "online" && !!s.status);
  const set = useStore((s) => s.set);
  const [view1, setView1] = useState<View | null>(null);
  const [fix, setFix] = useState<{ text: string; bad: boolean } | null>(null);
  const record = (which: 1 | 2) => {
    const st = useStore.getState();
    if (!st.status) return st.showToast(`要连着${boardName()}`);
    const v = viewOf(st.status.camera_pose);
    set({ targetHow: "views" });
    if (which === 1) {
      setView1(v);
      setFix({ text: "视角 1 已记录。换一个角度对准同一个物体，再点视角 2", bad: false });
      return;
    }
    if (!view1) return st.showToast("先记录视角 1");
    const r = triangulate(view1, v);
    if (!r.ok) return setFix({ text: r.reason, bad: true });
    set({ target: r.target });
    const gap = `两条视线相距 ${(r.gap * 1000).toFixed(0)} mm，夹角 ${((r.angle * 180) / Math.PI).toFixed(0)}°`;
    setFix(r.gap > MAX_GAP
      ? { text: `${gap}，超过 ${MAX_GAP * 100} cm，可能有一次没对准，建议重来`, bad: true }
      : { text: `目标点已设好。${gap}`, bad: false });
  };
  const row = (on: boolean) => ({
    display: "flex", alignItems: "center", gap: 6, height: 34, padding: "0 8px", borderRadius: "var(--r-sm)",
    border: `1px solid ${on ? "var(--line-3)" : "var(--line)"}`, background: on ? "var(--hover)" : "transparent",
  });
  const radio = (on: boolean) => ({
    width: 10, height: 10, borderRadius: 5, border: `2px solid ${on ? "var(--warn)" : "var(--line-3)"}`, display: "inline-block",
  });
  const choose = { display: "flex", alignItems: "center", gap: 6, border: 0, background: "transparent", padding: 0, cursor: "pointer", whiteSpace: "nowrap", flex: "none" } as const;
  const apply = () => {
    const st = useStore.getState();
    if (how === "ahead") {
      const d = parseFloat(dist);
      if (!st.status || !(d > 0)) return st.showToast(`距离要大于 0，并且要连着${boardName()}`);
      set({ target: pointAhead(st.status.camera_pose.pos, st.status.camera_pose.quat, d) });
    } else {
      const p = xyz.map(parseFloat);
      if (p.some((v) => !Number.isFinite(v))) return st.showToast("坐标要填数字（米）");
      set({ target: [p[0], p[1], p[2]] });
    }
  };
  return (
    <div className="col">
      <span className="lbl">目标点（基座坐标，米）</span>
      <div style={row(how === "ahead")}>
        <button type="button" style={choose} onClick={() => set({ targetHow: "ahead" })}><span style={radio(how === "ahead")} />镜头正前方</button>
        <input className="num" aria-label="距离（米）" style={{ width: 52 }} value={dist} onChange={(e) => set({ aheadDist: e.target.value })} />
        <span>米</span>
      </div>
      <div style={row(how === "manual")}>
        <button type="button" style={choose} onClick={() => set({ targetHow: "manual" })}><span style={radio(how === "manual")} />手动</button>
        {(["X", "Y", "Z"] as const).map((l, i) => (
          <input key={l} className="num" aria-label={l} style={{ width: 0, flex: 1, minWidth: 0 }} value={xyz[i]}
            onChange={(e) => { const v = [...xyz] as [string, string, string]; v[i] = e.target.value; set({ manualXyz: v }); }} />
        ))}
      </div>
      <div style={row(how === "views")}>
        <button type="button" style={choose} onClick={() => set({ targetHow: "views" })}><span style={radio(how === "views")} />两个视角</button>
        <button className="btn sm" type="button" style={{ flex: 1, padding: "0 6px" }} disabled={!online}
          title="把物体对到画面正中心（十字）再点" onClick={() => record(1)}>{view1 ? "视角 1 ✓" : "记录视角 1"}</button>
        <button className="btn sm" type="button" style={{ flex: 1, padding: "0 6px" }} disabled={!online || !view1}
          title="换一个角度（最好拉开 30° 以上）对准同一个物体再点" onClick={() => record(2)}>记录视角 2</button>
      </div>
      {how === "views" && fix && (
        <span style={{ fontSize: "var(--fs-xs)", lineHeight: 1.5, color: fix.bad ? "var(--warn)" : "var(--text-dim)" }}>{fix.text}</span>
      )}
      {how !== "views" && <button className="btn sm" type="button" onClick={apply}>设为目标点</button>}
      <span className="mono" style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)" }}>
        {target ? `当前目标 ${target.map((v) => v.toFixed(3)).join(", ")}` : "还没有目标点"}
      </span>
    </div>
  );
}

function SixDofPanels({ enabled }: { enabled: boolean }) {
  const mode = useStore((s) => s.mode);
  const frame = useStore((s) => s.frame);
  const input = useStore((s) => s.input);
  const padLive = useStore((s) => s.source === "pad" || s.source === "keyboard"); // knobs follow the pad or keys
  const setInput = useStore((s) => s.setInput);
  const L = LABELS[mode === "target" ? "target" : frame];
  const target = mode === "target";
  return (
    <>
      <div className="card" style={{ flex: "1 1 340px", minWidth: 0, display: "flex", flexDirection: "column", padding: "10px 14px" }}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <b>{L.p1}</b>
        </div>
        <div style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center", gap: 36, flexWrap: "wrap" }}>
          <div className="col" style={{ alignItems: "center" }}>
            {!target && frame === "base" && <span style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)" }}>{LABELS.base.distName}</span>}
            <span style={{ fontSize: "var(--fs-sm)", fontWeight: 500 }}>{L.distTop}</span>
            <Slider id="dist" vertical value={input.dist} onValue={(v) => setInput({ dist: v })} enabled={enabled}
              live={padLive && !!input.dist} knob={38} style={{ width: 50, height: 190, borderRadius: 25 }} />
            <span style={{ fontSize: "var(--fs-sm)", fontWeight: 500 }}>{L.distBot}</span>
          </div>
          <div className="col" style={{ alignItems: "center", gap: 2 }}>
            {!target && frame === "base" && <span style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)" }}>{LABELS.base.pan}</span>}
            <Stick id="pan" value={input.pan} onValue={(v) => setInput({ pan: v })} enabled={enabled}
              live={padLive && !!(input.pan[0] || input.pan[1])} size={180} knob={56} labels={[L.pu, L.pd, L.pl, L.pr]} />
          </div>
        </div>
      </div>
      <div className="card" style={{ flex: "1 1 320px", minWidth: 0, display: "flex", flexDirection: "column", padding: "10px 14px" }}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <b style={{ fontSize: "var(--fs-md)" }}>绕相机光心旋转</b>
        </div>
        <div className="col" style={{ flex: 1, alignItems: "center", justifyContent: "center" }}>
          {!target && frame === "base" && <span style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)" }}>{LABELS.base.rot}</span>}
          <Stick id="rot" value={input.rot} onValue={(v) => setInput({ rot: v })} enabled={enabled} dim={target}
            live={padLive && !!(input.rot[0] || input.rot[1])} size={136} knob={48} labels={[L.ru, L.rd, L.rl, L.rr]}>
            {target && (
              <div style={{
                position: "absolute", left: "50%", top: "50%", transform: "translate(-50%, -50%)", padding: "6px 10px",
                borderRadius: "var(--r-sm)", background: "var(--hover)", border: "1px solid var(--line-2)", fontSize: "var(--fs-sm)", whiteSpace: "nowrap",
              }}>镜头自动对准目标</div>
            )}
          </Stick>
          {!target && frame === "base" && <span style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)", marginTop: 4 }}>{LABELS.base.roll}</span>}
          <Slider id="roll" value={input.roll} onValue={(v) => setInput({ roll: v })} enabled={enabled}
            live={padLive && !!input.roll} knob={34} ends={[L.rollL, L.rollR]} style={{ width: 290, height: 44, borderRadius: 22 }} />
        </div>
      </div>
    </>
  );
}

function JointPanel({ enabled }: { enabled: boolean }) {
  const joints = useStore((s) => s.input.joints);
  const names = useStore((s) => s.robotConfig?.joint_names);
  const setInput = useStore((s) => s.setInput);
  return (
    <div className="card" style={{ flex: 1, minWidth: 0, display: "flex", flexDirection: "column", padding: "10px 14px 12px" }}>
      <div className="row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
        <b>关节速度</b>
        <span className="lbl">离中间越远转得越快 · 松手回中停止 · 关节模式只用屏幕，手柄不起作用</span>
      </div>
      <div style={{ flex: 1, display: "grid", gridTemplateColumns: "repeat(2, minmax(0, 1fr))", columnGap: 28, rowGap: 8, alignContent: "center", paddingTop: 8 }}>
        {joints.map((v, i) => (
          <div key={i} className="col">
            <div className="row">
              <span className="mono" style={{ fontSize: "var(--fs-sm)", color: "var(--text-dim)", fontWeight: 600 }}>J{i + 1}</span>
              <span>{names?.[i]}</span>
            </div>
            <Slider id={`j${i}`} value={v} enabled={enabled} live={false} knob={32} ends={["−", "+"]}
              onValue={(x) => { const j = [...useStore.getState().input.joints]; j[i] = x; setInput({ joints: j }); }}
              style={{ height: 42, borderRadius: 21 }} />
          </div>
        ))}
      </div>
    </div>
  );
}

export function TeleopArea() {
  const g = useGates();
  const mode = useStore((s) => s.mode);
  const set = useStore((s) => s.set);
  const locked = g.lockMsg !== "";
  return (
    <>
      <ModeColumn locked={locked && !g.mine} />
      <div style={{ flex: "999 1 560px", minWidth: 0, position: "relative", display: "flex", minHeight: 300 }}>
        <div style={{
          flex: 1, minWidth: 0, display: "flex", flexWrap: "wrap", gap: 12,
          ...(locked ? { opacity: 0.4, filter: "grayscale(1)", pointerEvents: "none" } : {}),
        }}>
          {mode === "joint" ? <JointPanel enabled={g.teleop} /> : <SixDofPanels enabled={g.teleop} />}
        </div>
        {locked && (
          <div style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center" }}>
            <div className="row" style={{
              gap: 12, padding: "12px 16px", borderRadius: "var(--r-card)", background: "var(--raised-2)",
              border: "1px solid var(--line-2)", boxShadow: "0 8px 24px rgba(0,0,0,.45)",
            }}>
              <b style={{ fontSize: "var(--fs-md)" }}>{g.lockMsg}</b>
              {g.online && g.control === "none" && (
                <button className="btn primary" type="button" style={{ height: 30 }} onClick={() => run("acquire_control")}>获取控制权</button>
              )}
              {g.ackFault && (
                <button className="btn" type="button" style={{ height: 30 }} onClick={() => run("ack_fault")}>确认故障</button>
              )}
              {g.mine && g.state === "DISABLED" && (
                <button className="btn primary" type="button" style={{ height: 30 }} onClick={() => run("enable")}>使能</button>
              )}
              {g.lockMsg.startsWith("切回") && (
                <button className="btn" type="button" style={{ height: 30 }} onClick={() => set({ tab: "find" })}>找机位</button>
              )}
            </div>
          </div>
        )}
      </div>
    </>
  );
}
