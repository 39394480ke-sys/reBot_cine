// Right sidebar for canvas properties and the optional node library.

import { useEffect, useState, type ReactNode } from "react";
import type { Edge, Node } from "../../contracts";
import {
  addNode, addTarget, canInsertBlankAfter, copyOf, insertBlankAfter, isBlankCopy, isEnd, nextSlot, removeSelected, removeTarget, select, selected, setEdgeType, updateEdge, updateNode,
  updateNodeFromArm, updateTarget, useCompose,
} from "../../logic/compose";
import { useStore } from "../../logic/store";
import { useChat } from "../../logic/chat";
import { prepareNodeMove } from "../../logic/proposals";
import { ProposalCard } from "../ProposalCard";
import { useGates } from "../useGates";
import { TYPE_NAME } from "./Canvas";
import { boardName } from "../../logic/board";
import { NodePhoto } from "./NodePhoto";
import { NodeGripper } from "../GripperControls";
import { armHasCamera } from "../../logic/tableScene";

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

function NodeMove({ projectId, nodeId }: { projectId: string; nodeId: string }) {
  const g = useGates();
  const [preparing, setPreparing] = useState(false);
  const [proposalId, setProposalId] = useState<string | null>(null);
  const proposal = useChat((s) => s.history.proposals?.find((p) => p.id === proposalId));
  const busy = preparing || proposal?.status === "pending" || proposal?.status === "executing";
  const arm = useCompose((s) => s.editArm);
  const sameArm = useStore((s) => !s.dualSim || s.arm === arm);
  const hint = !sameArm ? "先在三维视图选择机械臂 " + arm : !g.online ? `要连着${boardName()}` : !g.mine ? "先获取控制权"
    : !g.gotoJoints ? "机械臂启用并停稳后可前往" : undefined;
  const preview = async () => {
    setPreparing(true);
    setProposalId(null);
    try {
      setProposalId(await prepareNodeMove(projectId, nodeId));
    } catch (error) {
      useStore.getState().showToast(error instanceof Error ? error.message : "检查移动路径失败");
    } finally {
      setPreparing(false);
    }
  };
  return (
    <div className="col">
      <button className="btn sm primary" type="button" disabled={!sameArm || !g.gotoJoints || busy} title={hint} onClick={preview}>
        {preparing ? "正在检查路径…" : "前往此节点"}
      </button>
      {proposal && <ProposalCard proposal={proposal} />}
    </div>
  );
}

function NodePanel({ n }: { n: Node }) {
  const project = useCompose((s) => s.project)!;
  const arm = useCompose((s) => s.editArm);
  const hasCamera = useStore((s) => armHasCamera(s.dualSim, arm));
  const ready = useStore((s) => s.armConnections[arm]?.state === "online" &&
    !!s.armStatuses[arm] && s.armStatuses[arm]?.state !== "DISCONNECTED");
  const end = isEnd(project, n.id);
  const linked = isBlankCopy(project, n.id);
  const stop = !!n.stop || end;
  const copy = () => { const { id: _, ...rest } = copyOf(n, nextSlot(project)); addNode(rest); };
  return (
    <div className="col" style={{ gap: 10 }}>
      <b>节点</b>
      <Field label="节点名字" value={n.name} onCommit={(v) => v.trim() && updateNode(n.id, { name: v.trim() })} />
      <NodePhoto pose={n.pose} name={n.name} storedThumb={n.thumb} />
      <NodeGripper node={n} />
      <NodeMove key={`${project.id}/${n.id}/${n.q.join(",")}`} projectId={project.id} nodeId={n.id} />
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
      <span className="mono" style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)", lineHeight: 1.5 }}>
        {hasCamera ? "光心" : "末端"} {n.pose.pos.map((v) => (v * 1000).toFixed(0)).join(", ")} mm
      </span>
      <button className="btn sm" type="button" disabled={linked || !ready} title={linked ? "空白尾节点沿用起点姿态" : ready ? "" : `要连着${boardName()}`} onClick={() => updateNodeFromArm(n.id)}>用当前姿态更新</button>
      <div className="row">
        <button className="btn sm" type="button" style={{ flex: 1 }} onClick={copy}>复制节点</button>
        <button className="btn sm outline-danger" type="button" style={{ flex: 1 }} onClick={removeSelected}>删除</button>
      </div>
    </div>
  );
}

function EdgePanel({ e, onTargets }: { e: Edge; onTargets: () => void }) {
  const project = useCompose((s) => s.project)!;
  const name = (id: string) => project.nodes?.find((n) => n.id === id)?.name ?? id;
  const targets = project.targets ?? [];
  const noTarget = !e.target_id && !targets.length;
  return (
    <div className="col" style={{ gap: 10 }}>
      <b>{e.type === "blank" ? "空白" : "连线"}</b>
      <span className="dim">{name(e.from)} → {name(e.to)}</span>
      {e.type === "blank" ? (
        <span className="lbl">保持起点的姿态，时间到后从副本节点继续。</span>
      ) : (
        <>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 4 }}>
            {(["joint", "linear", "spline", "orbit"] as const).map((t) => (
              <button key={t} type="button" className={"btn sm " + (e.type === t ? "on" : "")} disabled={t === "orbit" && noTarget}
                onClick={() => setEdgeType(e.id, t)}>{TYPE_NAME[t]}</button>
            ))}
          </div>
          {noTarget && <button className="btn sm" type="button" onClick={onTargets}>去加目标点</button>}
        </>
      )}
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
      {canInsertBlankAfter(project, e.id) && <button className="btn sm" type="button"
        onClick={() => insertBlankAfter(e.id)}>在此后插入空白</button>}
      <button className="btn sm outline-danger" type="button" onClick={removeSelected}>
        {e.type === "blank" ? "删除空白" : "删除连线"}
      </button>
    </div>
  );
}

function Targets() {
  const project = useCompose((s) => s.project)!;
  const arm = useCompose((s) => s.editArm);
  const lockTarget = useStore((s) => !s.dualSim || arm === s.arm ? s.target : null);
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
      <button className="btn sm" type="button" disabled={!lockTarget} title={lockTarget ? "" : "请先在遥控区设定目标点"}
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

export type LibraryTab = "keyposes" | "targets";

export function Inspector({ keyposes, libraryTab, onLibraryTab, onCloseLibrary }: {
  keyposes: ReactNode;
  libraryTab: LibraryTab | null;
  onLibraryTab: (tab: LibraryTab) => void;
  onCloseLibrary: () => void;
}) {
  const project = useCompose((s) => s.project);
  const selection = useCompose((s) => s.selection);
  const count = useCompose((s) => selected(s).length);
  const node = selection?.kind === "node" ? project?.nodes?.find((n) => n.id === selection.id) : undefined;
  const edge = selection?.kind === "edge" ? project?.edges?.find((e) => e.id === selection.id) : undefined;
  const properties = count > 1 || !!node || !!edge;
  if (!properties && libraryTab === null) return null;
  const dismiss = properties ? () => select([]) : onCloseLibrary;
  return (
    <aside id={properties ? undefined : "node-library"} className="card"
      aria-label={properties ? "属性" : undefined} aria-labelledby={properties ? undefined : "node-library-title"}
      style={{ flex: "1 1 220px", maxWidth: 260, minWidth: 0, minHeight: 0, padding: 12, display: "flex", flexDirection: "column", gap: 10, overflow: "auto", position: "relative" }}>
      <button className="btn sm ghost" type="button" aria-label={properties ? "关闭属性" : "关闭节点库"} title="关闭"
        style={{ position: "absolute", top: 6, right: 6, width: 28, padding: 0 }} onClick={dismiss}>
        <svg width={16} height={16} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.5} aria-hidden="true">
          <path d="m4 4 8 8M12 4l-8 8" />
        </svg>
      </button>
      {properties ? (
        <>
          {count > 1 ? (
            <div className="col" style={{ gap: 10 }}>
              <b>选中了 {count} 个</b>
              <button className="btn sm outline-danger" type="button" onClick={removeSelected}>删除选中的</button>
            </div>
          ) : node ? <NodePanel n={node} /> : edge ? <EdgePanel e={edge} onTargets={() => onLibraryTab("targets")} /> : null}
        </>
      ) : (
        <>
          <h3 id="node-library-title" style={{ margin: 0, fontSize: "var(--fs)" }}>节点库</h3>
          <div className="seg" role="tablist" aria-labelledby="node-library-title">
            <button type="button" role="tab" aria-selected={libraryTab === "keyposes"} className={libraryTab === "keyposes" ? "on" : ""} onClick={() => onLibraryTab("keyposes")}>常用节点</button>
            <button type="button" role="tab" aria-selected={libraryTab === "targets"} className={libraryTab === "targets" ? "on" : ""} onClick={() => onLibraryTab("targets")}>目标点</button>
          </div>
          {libraryTab === "keyposes" ? keyposes : project && <Targets />}
        </>
      )}
    </aside>
  );
}
