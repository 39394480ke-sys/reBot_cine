// Shared right sidebar: key poses, target points, or the canvas selection.

import { useEffect, useState, type ReactNode } from "react";
import type { Edge, Node } from "../../contracts";
import {
  addGripperStep, addNode, addTarget, GRIPPER_STEP_DURATION, isStay, copyOf, isEnd, nextSlot, removeSelected, removeTarget, select, selected, setEdgeType, updateEdge, updateNode,
  updateNodeFromArm, updateTarget, useCompose,
  useTrack,
} from "../../logic/compose";
import { useStore } from "../../logic/store";
import { TYPE_NAME } from "./Canvas";
import { boardName } from "../../logic/board";
import { gates } from "../../logic/gating";
import { run } from "../../logic/link";

/** Text or number field that commits on Enter or blur, not on every key. */
function Field({ value, onCommit, num, width, label }: {
  value: string | number; onCommit: (v: string) => void; num?: boolean; width?: number; label?: string;
}) {
  const [v, setV] = useState(String(value));
  useEffect(() => setV(String(value)), [value]);
  const done = () => { if (v !== String(value)) onCommit(v); };
  return (
    <input className={num ? "num" : "txt"} aria-label={label} value={v} style={{ width: width ?? "100%", height: num ? 26 : 30 }}
      onChange={(e) => setV(e.target.value)} onBlur={done}
      onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); if (e.key === "Escape") setV(String(value)); }} />
  );
}

const num = (s: string, min = -Infinity) => { const x = parseFloat(s); return Number.isFinite(x) ? Math.max(min, x) : null; };

/** Gripper at this node, as an opening like the 找机位 slider (100% open, 0% closed). It changes
 * linearly from the previous node's value: during this node's dwell when it has one, else along the
 * incoming edge, so on a stay (previous node at the same place) it opens or closes in place. Only on
 * an arm with a gripper (or a node that already sets one). */
function GripperField({ n }: { n: Node }) {
  const has = useStore((s) => !!s.status?.gripper_available);
  const st = useStore((s) => s);
  const g = gates(st.conn, st.status, st.clientId, st.cameras, st.tab, st.mode, st.target);
  const opening = n.gripper != null ? Math.round((1 - n.gripper) * 100) : null;
  const [drag, setDrag] = useState<number | null>(null);
  if (!has && opening === null) return null;
  const set = (o: number) => updateNode(n.id, { gripper: (100 - Math.max(0, Math.min(100, o))) / 100 });
  const shown = drag ?? opening ?? 50;
  const tryIt = async () => {
    if (n.gripper == null) return;
    const r = await run("gripper_close", { closure: n.gripper });
    useStore.getState().showToast(r.ok ? `夹爪到 ${opening}% 的指令已发送` : r.message || "夹爪指令没发出去", !r.ok);
  };
  return (
    <div className="col" style={{ gap: 6, padding: 8, borderRadius: "var(--r-sm)", background: "#202428" }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <span title="从上一个节点的开度线性变到这个开度：这个节点有停留就在停留期间变，没有就在进来的那条连线上变（原地停留那条就是原地开合）">夹爪</span>
        <b className="mono" style={{ fontSize: "var(--fs-xs)" }}>{opening === null ? "不控制" : `开度 ${shown}%`}</b>
      </div>
      {opening === null ? (
        <button className="btn sm" type="button" onClick={() => set(100)}>这个节点控制夹爪</button>
      ) : (
        <>
          <input type="range" min={0} max={100} step={1} value={shown} aria-label="这个节点的夹爪开度"
            onChange={(e) => setDrag(+e.target.value)}
            onPointerUp={() => { if (drag !== null) set(drag); setDrag(null); }}
            onKeyUp={() => { if (drag !== null) set(drag); setDrag(null); }}
            onBlur={() => { if (drag !== null) set(drag); setDrag(null); }} />
          <div className="row lbl" style={{ justifyContent: "space-between", fontSize: "var(--fs-xs)" }}><span>夹紧</span><span>张开</span></div>
          <div className="row" style={{ gap: 4 }}>
            <button className={`btn sm ${opening === 0 ? "on" : ""}`} type="button" style={{ flex: 1 }} onClick={() => set(0)}>夹紧</button>
            <button className={`btn sm ${opening === 100 ? "on" : ""}`} type="button" style={{ flex: 1 }} onClick={() => set(100)}>张开</button>
            <button className="btn sm ghost" type="button" title="这个节点不改夹爪，沿用前后节点" onClick={() => updateNode(n.id, { gripper: null })}>不控制</button>
          </div>
          <button className="btn sm primary" type="button" onClick={() => addGripperStep(n.id)}
            title={`在这个节点后面加一个同一位置的节点，停 ${GRIPPER_STEP_DURATION} s 把夹爪${(n.gripper ?? 0) >= 0.5 ? "张开" : "夹紧"}`}>
            加一步：原地{(n.gripper ?? 0) >= 0.5 ? "张开" : "夹紧"}
          </button>
          <button className="btn sm" type="button" disabled={!g.gripper} title={g.gripper ? "现在就让夹爪到这个开度" : g.gripperHint} onClick={tryIt}>试一下</button>
        </>
      )}
    </div>
  );
}

/** 前往：让机械臂按关节角移到这个节点（和关键姿态的「前往」一样走 move_to_joints），移动中变成「停止」。 */
function GotoNode({ n }: { n: Node }) {
  const st = useStore((s) => s);
  const g = gates(st.conn, st.status, st.clientId, st.cameras, st.tab, st.mode, st.target);
  const stopping = g.mine && g.state === "MOVING_TO_POSE";
  const hint = !g.online ? `要连着${boardName()}` : !g.mine ? "要先获取控制权" : !g.gotoJoints ? "保持状态下才能前往" : "机械臂按关节角移到这个节点";
  const go = async () => {
    const r = await run("move_to_joints", { q: n.q });
    if (!r.ok) useStore.getState().showToast(r.message || "前往没发出去", true);
  };
  return (
    <button className={`btn sm ${stopping ? "warn" : "primary"}`} type="button" disabled={!stopping && !g.gotoJoints}
      title={stopping ? "" : hint} onClick={() => stopping ? run("pause") : go()}>
      {stopping ? "停止" : "前往这个节点"}
    </button>
  );
}

function NodePanel({ n }: { n: Node }) {
  const project = useTrack()!;
  const status = useStore((s) => s.status);
  const online = useStore((s) => s.conn === "online");
  const end = isEnd(project, n.id);
  const stop = !!n.stop || end;
  const copy = () => { const { id: _, ...rest } = copyOf(n, nextSlot(project)); addNode(rest); };
  return (
    <div className="col" style={{ gap: 10 }}>
      <b>节点</b>
      <Field label="节点名字" value={n.name} onCommit={(v) => v.trim() && updateNode(n.id, { name: v.trim() })} />
      <label className="row" style={{ justifyContent: "space-between" }}>
        <span>停留</span>
        <input type="checkbox" checked={stop} disabled={end} title={end ? "首末节点总是停" : undefined} onChange={(e) => updateNode(n.id, { stop: e.target.checked })} />
      </label>
      {stop && (
        <label className="row" style={{ justifyContent: "space-between" }}>
          <span>停留时长</span>
          <span className="row" style={{ gap: 4 }}>
            <Field num width={70} label="停留时长" value={(n.dwell ?? 0).toFixed(1)}
              onCommit={(v) => { const x = num(v, 0); if (x !== null) updateNode(n.id, { dwell: x }); }} />
            <span className="dim">s</span>
          </span>
        </label>
      )}
      <GripperField n={n} />
      <span className="lbl">复现方式</span>
      <div className="seg">
        <button type="button" className={(n.reproduce ?? "joint") === "joint" ? "on" : ""} onClick={() => updateNode(n.id, { reproduce: "joint" })}>按关节角</button>
        <button type="button" className={n.reproduce === "pose" ? "on" : ""} onClick={() => updateNode(n.id, { reproduce: "pose" })}>按相机位姿</button>
      </div>
      <span className="mono" style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)", lineHeight: 1.5 }}>
        光心 {n.pose.pos.map((v) => (v * 1000).toFixed(0)).join(", ")} mm
      </span>
      <GotoNode n={n} />
      <button className="btn sm" type="button" disabled={!online || !status} title={online ? "" : `要连着${boardName()}`} onClick={() => updateNodeFromArm(n.id)}>用当前姿态更新</button>
      <div className="row">
        <button className="btn sm" type="button" style={{ flex: 1 }} onClick={copy}>复制节点</button>
        <button className="btn sm outline-danger" type="button" style={{ flex: 1 }} onClick={removeSelected}>删除</button>
      </div>
    </div>
  );
}

function EdgePanel({ e, onTargets }: { e: Edge; onTargets: () => void }) {
  const project = useTrack()!;
  const name = (id: string) => project.nodes?.find((n) => n.id === id)?.name ?? id;
  const targets = project.targets ?? [];
  const noTarget = !e.target_id && !targets.length;
  const stay = isStay(project, e);
  return (
    <div className="col" style={{ gap: 10 }}>
      <b>{stay ? "原地停留" : "连线"}</b>
      <span className="dim">{name(e.from)} → {name(e.to)}</span>
      {stay && <span className="dim" style={{ fontSize: "var(--fs-xs)", lineHeight: 1.5 }}>两个节点在同一位置：机械臂停住不动，夹爪在这段时间里从前一个节点的开度线性变到后一个的。</span>}
      {!stay && <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4 }}>
        {(Object.keys(TYPE_NAME) as Edge["type"][]).map((t) => (
          <button key={t} type="button" className={`btn sm ${e.type === t ? "on" : ""}`} disabled={t === "orbit" && noTarget}
            onClick={() => setEdgeType(e.id, t)}>{TYPE_NAME[t]}</button>
        ))}
      </div>}
      {!stay && noTarget && <button className="btn sm" type="button" onClick={onTargets}>去加目标点</button>}
      {e.type === "orbit" && (
        <label className="row" style={{ justifyContent: "space-between" }}>
          <span>绕哪个目标</span>
          <select aria-label="目标点" value={e.target_id ?? ""} onChange={(ev) => updateEdge(e.id, { target_id: ev.target.value })}>
            {targets.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
        </label>
      )}
      <label className="row" style={{ justifyContent: "space-between" }}>
        <span>时长</span>
        <span className="row" style={{ gap: 4 }}>
          <Field num width={70} label="时长" value={e.duration.toFixed(2)}
            onCommit={(v) => { const x = num(v, 0.1); if (x !== null) updateEdge(e.id, { duration: x }); }} />
          <span className="dim">s</span>
        </span>
      </label>
      <button className="btn sm outline-danger" type="button" onClick={removeSelected}>删除连线</button>
    </div>
  );
}

function Targets() {
  const project = useTrack()!;
  const lockTarget = useStore((s) => s.target);
  const [xyz, setXyz] = useState(["0.30", "0.00", "0.15"]);
  const used = new Set((project.edges ?? []).map((e) => e.target_id).filter(Boolean));
  const targets = project.targets ?? [];
  const nextName = `目标 ${targets.length + 1}`;
  const manual = xyz.map((v) => parseFloat(v));
  return (
    <div className="col" style={{ gap: 8 }}>
      {targets.map((t) => (
        <div key={t.id} className="col" style={{ gap: 4, padding: 8, borderRadius: "var(--r-sm)", background: "#202428" }}>
          <div className="row">
            <Field label="目标点名字" value={t.name} onCommit={(v) => v.trim() && updateTarget(t.id, { name: v.trim() })} />
            <button className="btn sm ghost" type="button" disabled={used.has(t.id)} title={used.has(t.id) ? "有连线在绕它" : "删除"}
              onClick={() => removeTarget(t.id)}>×</button>
          </div>
          <span className="mono" style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)" }}>
            {t.pos.map((v) => v.toFixed(3)).join(", ")} m
          </span>
        </div>
      ))}
      <button className="btn sm" type="button" disabled={!lockTarget} title={lockTarget ? "" : "找机位页还没设目标锁定的目标点"}
        onClick={() => lockTarget && addTarget(nextName, [...lockTarget] as [number, number, number])}>存入目标锁定的目标点</button>
      <div className="row" style={{ gap: 4 }}>
        {["X", "Y", "Z"].map((l, i) => (
          <label key={l} style={{ position: "relative", minWidth: 0, flex: 1 }}>
            <span className="dim" style={{ position: "absolute", left: 6, top: "50%", transform: "translateY(-50%)", pointerEvents: "none" }}>{l}</span>
            <input className="num" aria-label={`目标 ${l}`} style={{ width: "100%", paddingLeft: 20 }} value={xyz[i]}
              onChange={(e) => setXyz(xyz.map((v, j) => (j === i ? e.target.value : v)))} />
          </label>
        ))}
        <span className="dim">m</span>
      </div>
      <button className="btn sm" type="button" disabled={manual.some((v) => !Number.isFinite(v))}
        onClick={() => addTarget(nextName, manual as [number, number, number])}>添加</button>
    </div>
  );
}

export function Inspector({ keyposes }: { keyposes: ReactNode }) {
  const project = useTrack();
  const selection = useCompose((s) => s.selection);
  const count = useCompose((s) => selected(s).length);
  const tab = useStore((s) => s.tab);
  const [list, setList] = useState<"keyposes" | "targets">("keyposes");
  const node = selection?.kind === "node" ? project?.nodes?.find((n) => n.id === selection.id) : undefined;
  const edge = selection?.kind === "edge" ? project?.edges?.find((e) => e.id === selection.id) : undefined;
  const properties = tab === "compose" && (count > 1 || !!node || !!edge);
  const showTargets = () => {
    setList("targets");
    select([]);
  };
  return (
    <aside className="card" aria-label="右侧栏" style={{ flex: "1 1 220px", maxWidth: 260, minWidth: 0, minHeight: 0, padding: 12, display: "flex", flexDirection: "column", gap: 10, overflow: "auto", position: "relative" }}>
      {tab === "find" ? keyposes : properties ? (
        <>
          <button className="btn sm ghost" type="button" aria-label="关闭" title="关闭" style={{ position: "absolute", top: 6, right: 6, width: 28, padding: 0 }} onClick={() => select([])}>
            <svg width={16} height={16} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.5} aria-hidden="true">
              <path d="m4 4 8 8M12 4l-8 8" />
            </svg>
          </button>
          {count > 1 ? (
            <div className="col" style={{ gap: 10 }}>
              <b>选中了 {count} 个</b>
              <button className="btn sm outline-danger" type="button" onClick={removeSelected}>删除选中的</button>
            </div>
          ) : node ? <NodePanel n={node} /> : edge ? <EdgePanel e={edge} onTargets={showTargets} /> : null}
        </>
      ) : (
        <>
          <div className="seg" role="tablist" aria-label="右侧栏内容">
            <button type="button" role="tab" aria-selected={list === "keyposes"} className={list === "keyposes" ? "on" : ""} onClick={() => setList("keyposes")}>关键姿态</button>
            <button type="button" role="tab" aria-selected={list === "targets"} className={list === "targets" ? "on" : ""} onClick={() => setList("targets")}>目标点</button>
          </div>
          {list === "keyposes" ? keyposes : project && <Targets />}
        </>
      )}
    </aside>
  );
}
