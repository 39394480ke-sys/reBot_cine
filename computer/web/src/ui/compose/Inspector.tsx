// Shared right sidebar: key poses, target points, or the canvas selection.

import { useEffect, useState, type ReactNode } from "react";
import type { Edge, Node } from "../../contracts";
import {
  addNode, addTarget, copyOf, isEnd, nextSlot, removeSelected, removeTarget, select, selected, setEdgeType, updateEdge, updateNode,
  updateNodeFromArm, updateTarget, useCompose,
  useTrack,
} from "../../logic/compose";
import { useStore } from "../../logic/store";
import { TYPE_NAME } from "./Canvas";
import { boardName } from "../../logic/board";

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

/** Gripper at this node, as an opening like the 找机位 slider (100% open, 0% closed); unticked = leave
 * the gripper as it is. It changes linearly from the previous node's value, during this node's dwell
 * when it has one, else along the incoming edge. */
function GripperField({ n }: { n: Node }) {
  const on = n.gripper != null;
  const opening = on ? Math.round((1 - n.gripper!) * 100) : 50;
  return (
    <label className="row" style={{ justifyContent: "space-between" }}>
      <span title="有停留时在停留期间变到这个开度，没有就在到这个节点的路上线性变；不勾就是不动夹爪">夹爪</span>
      <span className="row" style={{ gap: 4 }}>
        <input type="checkbox" aria-label="这个节点控制夹爪" checked={on}
          onChange={(e) => updateNode(n.id, { gripper: e.target.checked ? 0.5 : null })} />
        {on && (
          <>
            <span className="dim">开度</span>
            <Field num width={52} label="夹爪开度" value={opening}
              onCommit={(v) => { const x = num(v, 0); if (x !== null) updateNode(n.id, { gripper: (100 - Math.min(100, x)) / 100 }); }} />
            <span className="dim">%</span>
          </>
        )}
      </span>
    </label>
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
  return (
    <div className="col" style={{ gap: 10 }}>
      <b>连线</b>
      <span className="dim">{name(e.from)} → {name(e.to)}</span>
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4 }}>
        {(Object.keys(TYPE_NAME) as Edge["type"][]).map((t) => (
          <button key={t} type="button" className={`btn sm ${e.type === t ? "on" : ""}`} disabled={t === "orbit" && noTarget}
            onClick={() => setEdgeType(e.id, t)}>{TYPE_NAME[t]}</button>
        ))}
      </div>
      {noTarget && <button className="btn sm" type="button" onClick={onTargets}>去加目标点</button>}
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
