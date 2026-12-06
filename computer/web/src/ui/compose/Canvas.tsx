// The node canvas (React Flow), drawn entirely from the open project:
// - drag a node: its canvas_xy changes live, and the whole drag is one undo step;
// - drag from a node's right handle to another node: a new edge, only if the canvas stays one chain;
// - drop a key pose from the right-hand column: a new node at that spot;
// - click selects a node or an edge (Inspector shows it); Shift+click adds to the selection, Shift+drag on the
//   background draws a selection box; deleting is the keyboard's job (useComposeKeys in ComposeArea);
// - Option/Alt+drag leaves the node where it is and drags a copy; ⌘C / ⌘V copy and paste nodes;
// - right click (long press on a touch screen) opens a menu for the node, the edge or the background;
// - F fits the canvas in view, Space plays or pauses the ghost arm. No key ever moves the real arm.

import "@xyflow/react/dist/style.css";
import {
  Background, BaseEdge, Handle, MarkerType, Panel, Position, ReactFlow, getSmoothStepPath, getStraightPath, useReactFlow,
  type Edge as RFEdge, type EdgeProps, type Node as RFNode, type NodeChange, type NodeProps,
} from "@xyflow/react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Edge, Pose } from "../../contracts";
import {
  GRID, type Sel, addEdge, addNode, addNodeFromArm, arrange, canConnect, canInsertBlankAfter, chainOrder, commit, copyNodes, copyOf, hasClipboard, insertBlankAfter, isBlankCopy, isEnd,
  pasteNodes, pausePlayback, play, removeSelected, select, selected, setEdgeType, snapXY, transient, updateNode, updateNodeFromArm,
  useCompose,
} from "../../logic/compose";
import { useStore } from "../../logic/store";
import { Menu, type MenuItem } from "../Menu";
import { NO_TONE, segTones } from "./segments";
import { boardName } from "../../logic/board";
import { NodePhoto } from "./NodePhoto";

export const TYPE_NAME: Record<Edge["type"], string> = { joint: "关节运动", linear: "直线", spline: "平滑曲线", orbit: "围绕目标", blank: "空白" };
const SHORT_NAME: Record<Edge["type"], string> = { joint: "关节", linear: "直线", spline: "平滑", orbit: "围绕目标", blank: "空白" };
const TYPES = ["joint", "linear", "spline", "orbit"] as const;

// Each route type is its own kind of line (user doc, 画布): joint a dashed right-angle line, linear a
// thin straight line, spline a thick curve, orbit a dotted arc. The colour is the segment's.
const STROKE: Record<Edge["type"], { strokeWidth: number; strokeDasharray?: string; strokeLinecap?: "round" }> = {
  joint: { strokeWidth: 1.5, strokeDasharray: "7 5" },
  linear: { strokeWidth: 1.5 },
  spline: { strokeWidth: 3 },
  blank: { strokeWidth: 1.7, strokeDasharray: "3 4" },
  orbit: { strokeWidth: 2, strokeDasharray: "1 5", strokeLinecap: "round" },
};
const DANGER = "#e0624f"; // --danger, spelled out because marker ids are built from the colour
const SELECTED = "#e4e6e8"; // --text
const NODE_W = 150; // px
const NODE_H = NODE_W * 9 / 16 + 64; // image and caption
const LONG_PRESS = 500; // ms, a still finger on a touch screen opens the menu
const FIT = { padding: 0.2, maxZoom: 1.2, duration: 200 };

/** Leave keys to editing fields, dialogs and the remote controls when they have focus. */
export function acceptsComposeShortcut(e: KeyboardEvent): boolean {
  const el = e.target;
  return el instanceof HTMLElement && !e.defaultPrevented && !useStore.getState().overlay &&
    !el.isContentEditable && !el.closest("input, textarea, select, [role=dialog], [role=menu], [data-teleop-keyboard]");
}

/** The line's path and where its label goes (above the line). Each shape stays readable even when
 *  the two nodes are level, which is how 整理 lays them out. */
function routePath(type: Edge["type"], p: Pick<EdgeProps, "sourceX" | "sourceY" | "targetX" | "targetY" | "sourcePosition" | "targetPosition">): [string, number, number] {
  const { sourceX: sx, sourceY: sy, targetX: tx, targetY: ty } = p;
  const mx = (sx + tx) / 2;
  const top = Math.min(sy, ty);
  if (type === "linear" || type === "blank") {
    const [d, lx, ly] = getStraightPath({ sourceX: sx, sourceY: sy, targetX: tx, targetY: ty });
    return [d, lx, ly - 12];
  }
  if (type === "spline") {
    // a gentle S between the two ends
    const dx = (tx - sx) / 3;
    return [`M${sx},${sy} C${sx + dx},${sy - 18} ${tx - dx},${ty + 18} ${tx},${ty}`, mx, top - 20];
  }
  if (type === "orbit") {
    // an arc lifted above both ends; the label sits on its top
    const cy = top - Math.max(40, Math.abs(tx - sx) * 0.45);
    const apex = (sy + 2 * cy + ty) / 4;
    return [`M${sx},${sy} Q${mx},${cy} ${tx},${ty}`, mx, apex - 12];
  }
  if (Math.abs(ty - sy) < 8) {
    // level ends: a square step up and back down in the middle third
    const a = sx + (tx - sx) / 3, b = tx - (tx - sx) / 3, up = top - 16;
    return [`M${sx},${sy} H${a} V${up} H${b} V${ty} H${tx}`, mx, up - 12];
  }
  const [d, lx, ly] = getSmoothStepPath({ ...p, borderRadius: 0, offset: 20 });
  return [d, lx, ly - 12];
}

type SegData = { type: Edge["type"]; color: string; issue: string | null; sel: boolean; text: string };

function SegEdge({ markerEnd, data, ...p }: EdgeProps<RFEdge<SegData>>) {
  const d = data!;
  const [path, labelX, labelY] = routePath(d.type, p);
  const color = d.issue ? DANGER : d.sel ? SELECTED : d.color;
  return (
    <>
      <BaseEdge path={path} markerEnd={markerEnd} style={{ stroke: color, ...STROKE[d.type] }}
        label={d.text} labelX={labelX} labelY={labelY}
        labelStyle={{ fill: d.issue ? DANGER : d.sel ? SELECTED : "#9aa1a9", fontSize: 10.5 }} labelShowBg
        labelBgStyle={{ fill: "#121416", fillOpacity: 0.85 }} labelBgPadding={[4, 2]} labelBgBorderRadius={0} />
      {d.issue && <path d={path} fill="none" stroke="transparent" strokeWidth={16}><title>{d.issue}</title></path>}
    </>
  );
}

const edgeTypes = { seg: SegEdge };

/** Bottom-left key to the four kinds of line. */
function Legend() {
  const sample: Record<Edge["type"], string> = { joint: "M0 9H8V3H18V9H26", linear: "M0 6H26", spline: "M0 6C9 0 17 12 26 6", orbit: "M0 10Q13 -4 26 10", blank: "M0 6H26" };
  return (
    <div className="row" style={{ gap: 14, fontSize: 10.5, color: "var(--text-faint)", pointerEvents: "none" }}>
      {[...TYPES, "blank" as const].map((t) => (
        <span key={t} className="row" style={{ gap: 5 }}>
          <svg width={26} height={12} style={{ overflow: "visible" }}>
            <path d={sample[t]} fill="none" stroke="#9aa1a9" {...STROKE[t]} strokeDasharray={t === "joint" ? "3 2" : STROKE[t].strokeDasharray} strokeWidth={Math.min(STROKE[t].strokeWidth, 2.5)} />
          </svg>
          {TYPE_NAME[t]}
        </span>
      ))}
    </div>
  );
}

type ShotData = {
  name: string; pose: Pose; thumb?: string | null; index: number | null; stop: boolean; dwell: number; tone: string; issue: string | null;
};

/** A node: number, name, what it does; a bar on top in the colour of the segment that leaves it. */
function ShotNode({ data, selected }: NodeProps<RFNode<ShotData>>) {
  const frame = data.issue ? "var(--danger)" : selected ? SELECTED : null;
  const what = data.issue ?? (data.stop ? (data.dwell > 0 ? `停留 ${data.dwell.toFixed(1)} s` : "停") : "经过不停");
  const handle = { background: "#5a626b", border: 0, width: 7, height: 7, borderRadius: 0 };
  return (
    <div title={data.issue ?? undefined} style={{
      width: NODE_W, background: "#22262b", color: "var(--text)",
      borderTop: `3px solid ${data.issue ? "var(--danger)" : data.tone}`,
      boxShadow: frame ? `0 0 0 1px ${frame}` : "none", lineHeight: 1.35,
    }}>
      <Handle type="target" position={Position.Left} style={handle} />
      <div style={{ width: "100%", aspectRatio: "16 / 9", background: "var(--selected)" }}>
        {data.thumb && <img src={data.thumb} alt="" draggable={false}
          style={{ display: "block", width: "100%", height: "100%", objectFit: "cover" }} />}
      </div>
      <div style={{ padding: "6px 10px 7px", border: "1px solid #3a4047", borderTop: 0 }}>
        <div className="mono" style={{ fontSize: 10, color: "var(--text-faint)" }}>
          {data.index === null ? "··" : String(data.index + 1).padStart(2, "0")}
        </div>
        <div style={{ fontSize: 13, fontWeight: 500, margin: "1px 0", color: data.issue ? "var(--danger)" : "var(--text-strong)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
          {data.name}
        </div>
        <div style={{ fontSize: 10, color: data.issue ? "var(--danger)" : "var(--text-faint)", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
          {what}
        </div>
      </div>
      <NodePhoto pose={data.pose} name={data.name} compact />
      <Handle type="source" position={Position.Right} style={{ ...handle, background: "#8a9199" }} />
    </div>
  );
}

const nodeTypes = { shot: ShotNode };

export function Canvas() {
  const project = useCompose((s) => s.project);
  const selection = useCompose((s) => s.selection);
  const multi = useCompose((s) => s.multi);
  const plan = useCompose((s) => s.plan);
  const arm = useCompose((s) => s.editArm);
  const keyposes = useStore((s) => s.keyposes);
  const keyposesMatch = useStore((s) => !s.dualSim || s.arm === arm);
  const online = useStore((s) => s.armConnections[arm]?.state === "online");
  const armReady = useStore((s) => s.armConnections[arm]?.state === "online" &&
    !!s.armStatuses[arm] && s.armStatuses[arm]?.state !== "DISCONNECTED");
  const { screenToFlowPosition, fitView } = useReactFlow();
  const wrap = useRef<HTMLDivElement>(null);
  const pointer = useRef<{ x: number; y: number } | null>(null); // mouse over the canvas, for paste
  const boxing = useRef(false); // a selection box is being dragged
  const copies = useRef(new Map<string, string>()); // Option-drag: dragged node id → id of its copy
  const press = useRef<{ x: number; y: number; timer: number } | null>(null); // touch long press
  const [menu, setMenu] = useState<{ x: number; y: number; on: Sel | null } | null>(null);
  const closeMenu = useCallback(() => setMenu(null), []);

  /** Flow position for a paste or a new node: under the mouse, else the middle of what is visible. */
  const dropPoint = (at?: { x: number; y: number }): [number, number] => {
    const r = wrap.current!.getBoundingClientRect();
    const f = screenToFlowPosition(at ?? pointer.current ?? { x: r.left + r.width / 2, y: r.top + r.height / 2 });
    return snapXY(f.x - NODE_W / 2, f.y - NODE_H / 2);
  };
  const dropRef = useRef(dropPoint);
  dropRef.current = dropPoint;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const p = useCompose.getState().project;
      if (!p || !acceptsComposeShortcut(e) || e.altKey) return;
      const mod = e.metaKey || e.ctrlKey;
      const key = e.key.toLowerCase();
      if (mod && key === "a") select((p.nodes ?? []).map((n) => ({ kind: "node", id: n.id })));
      else if (mod && key === "c") { if (!copyNodes()) return; }
      else if (mod && key === "v") { if (!hasClipboard()) return; pasteNodes(dropRef.current()); }
      else if (!mod && !e.shiftKey && key === "f") void fitView(FIT);
      else if (!mod && e.key === " ") {
        if (e.target instanceof HTMLButtonElement) return; // preserve button activation
        if (useCompose.getState().playing) pausePlayback();
        else play(1);
      } else return;
      e.preventDefault();
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [fitView]);
  const projectId = project?.id;
  const nodeCount = project?.nodes?.length ?? 0;
  const seen = useRef({ id: "", count: 0 });
  // a newly opened project, or a node added (it may land outside the view): show all of it
  useEffect(() => {
    const before = seen.current;
    seen.current = { id: projectId ?? "", count: nodeCount };
    if (!projectId || (before.id === projectId && nodeCount <= before.count)) return;
    if (copies.current.size) return; // a copy being dragged is under the pointer already; do not move the view mid-drag
    const options = before.id === projectId ? FIT : { ...FIT, duration: 0 };
    const id = requestAnimationFrame(() => void fitView(options));
    return () => cancelAnimationFrame(id);
  }, [projectId, nodeCount, fitView]);

  const { nodes, edges } = useMemo(() => {
    if (!project) return { nodes: [], edges: [] };
    const order = chainOrder(project);
    const index = new Map(order?.map((n, i) => [n.id, i]) ?? []);
    const nodeIssue = new Map<string, string>();
    const edgeIssue = new Map<string, string>();
    for (const i of plan?.issues ?? []) {
      if (i.node_id && !nodeIssue.has(i.node_id)) nodeIssue.set(i.node_id, i.message);
      if (i.edge_id && !edgeIssue.has(i.edge_id)) edgeIssue.set(i.edge_id, i.message);
    }
    const chosen = new Set(selected({ selection, multi }).map((x) => `${x.kind} ${x.id}`));
    const tones = segTones(project);
    const leaving = new Map((project.edges ?? []).map((e) => [e.from, tones.get(e.id)!.line]));
    const nodes: RFNode<ShotData>[] = (project.nodes ?? []).map((n) => ({
      id: n.id, type: "shot", position: { x: n.canvas_xy?.[0] ?? 0, y: n.canvas_xy?.[1] ?? 0 },
      selected: chosen.has(`node ${n.id}`),
      data: {
        name: n.name, pose: n.pose, thumb: n.thumb, index: index.get(n.id) ?? null, stop: !!n.stop || isEnd(project, n.id), dwell: n.dwell ?? 0,
        tone: leaving.get(n.id) ?? NO_TONE, issue: nodeIssue.get(n.id) ?? null,
      },
    }));
    const edges: RFEdge<SegData>[] = (project.edges ?? []).map((e) => {
      const issue = edgeIssue.get(e.id) ?? null;
      const sel = chosen.has(`edge ${e.id}`);
      const color = tones.get(e.id)!.line;
      return {
        id: e.id, source: e.from, target: e.to, selected: sel, type: "seg",
        markerEnd: { type: MarkerType.ArrowClosed, color: issue ? DANGER : sel ? SELECTED : color, width: 11, height: 11, markerUnits: "userSpaceOnUse" },
        data: { type: e.type, color, issue, sel, text: `${SHORT_NAME[e.type]} / ${e.duration.toFixed(1)} s` },
      };
    });
    return { nodes, edges };
  }, [project, selection, multi, plan]);

  if (!project) {
    return <div className="dim" style={{ flex: 1, display: "flex", alignItems: "center", justifyContent: "center" }}>在上面选一个工程，或新建一个</div>;
  }

  const onNodesChange = (changes: NodeChange<RFNode<ShotData>>[]) => {
    // a selection box reports the nodes it covers as it grows and shrinks
    if (boxing.current && changes.some((c) => c.type === "select")) {
      const now = new Map(selected().map((x) => [`${x.kind} ${x.id}`, x]));
      for (const c of changes) {
        if (c.type !== "select") continue;
        if (c.selected) now.set(`node ${c.id}`, { kind: "node", id: c.id });
        else now.delete(`node ${c.id}`);
      }
      select([...now.values()]);
    }
    // every selected node moves in the same drag; with Option held the copies move instead
    const moved = new Map<string, [number, number]>();
    for (const c of changes) if (c.type === "position" && c.position) moved.set(copies.current.get(c.id) ?? c.id, [c.position.x, c.position.y]);
    if (moved.size) transient((d) => { d.nodes = (d.nodes ?? []).map((n) => (moved.has(n.id) ? { ...n, canvas_xy: moved.get(n.id)! } : n)); });
    if (changes.some((c) => c.type === "position" && c.dragging === false)) commit();
  };

  /** Option/Alt held when a drag starts: each dragged node stays put and a copy of it is dragged. One undo step. */
  const onNodeDragStart = (ev: React.MouseEvent | React.TouchEvent | MouseEvent | TouchEvent, _: RFNode<ShotData>, dragged: RFNode<ShotData>[]) => {
    copies.current.clear();
    if (!ev.altKey) return;
    const made = dragged.flatMap((r) => {
      const n = project.nodes?.find((x) => x.id === r.id);
      return n ? [copyOf(n, [n.canvas_xy?.[0] ?? 0, n.canvas_xy?.[1] ?? 0])] : [];
    });
    dragged.forEach((r, i) => made[i] && copies.current.set(r.id, made[i].id));
    transient((d) => { d.nodes = [...(d.nodes ?? []), ...made]; });
  };
  const onNodeDragStop = () => {
    if (copies.current.size) select([]);
    copies.current.clear();
    commit();
  };

  const pick = (ev: { shiftKey: boolean }, x: Sel) => {
    if (!ev.shiftKey) return select([x]);
    const cur = selected();
    const has = cur.some((y) => y.kind === x.kind && y.id === x.id);
    select(has ? cur.filter((y) => !(y.kind === x.kind && y.id === x.id)) : [...cur, x]);
  };

  /** Open the menu; what is under the pointer becomes the selection unless it is already part of it. */
  const openMenu = (x: number, y: number, on: Sel | null) => {
    if (on && !selected().some((s) => s.kind === on.kind && s.id === on.id)) select([on]);
    setMenu({ x, y, on });
  };
  const onContext = (on: Sel | null) => (ev: MouseEvent | React.MouseEvent) => {
    ev.preventDefault();
    openMenu(ev.clientX, ev.clientY, on);
  };

  // touch: a finger held still for LONG_PRESS opens the same menu
  const endPress = () => { if (press.current) clearTimeout(press.current.timer); press.current = null; };
  const startPress = (ev: React.PointerEvent) => {
    endPress();
    if (ev.pointerType !== "touch") return;
    const el = (ev.target as Element).closest(".react-flow__node, .react-flow__edge");
    const id = el?.getAttribute("data-id");
    const on: Sel | null = el && id ? { kind: el.classList.contains("react-flow__node") ? "node" : "edge", id } : null;
    const { clientX: x, clientY: y } = ev;
    press.current = { x, y, timer: window.setTimeout(() => { press.current = null; openMenu(x, y, on); }, LONG_PRESS) };
  };

  const menuItems = (): (MenuItem | null)[] => {
    const on = menu?.on;
    const needArm = armReady ? undefined : `要连着${boardName()}`;
    if (!on) {
      const at = dropPoint(menu!);
      return [
        { label: "设定当前画面为节点", disabled: !armReady, title: needArm, onClick: () => addNodeFromArm(at) },
        { label: "粘贴", disabled: !hasClipboard(), onClick: () => pasteNodes(at) },
        null,
        { label: "整理", onClick: () => { arrange(); requestAnimationFrame(() => void fitView(FIT)); } },
        { label: "适应窗口", onClick: () => void fitView(FIT) },
      ];
    }
    const all = selected();
    if (all.length > 1) {
      const nodeIds = all.filter((x) => x.kind === "node").map((x) => x.id);
      return [
        { label: `复制 ${nodeIds.length} 个节点`, disabled: !nodeIds.length, onClick: () => void copyNodes(nodeIds) },
        null,
        { label: `删除选中的 ${all.length} 个`, danger: true, onClick: removeSelected },
      ];
    }
    if (on.kind === "node") {
      const n = project.nodes?.find((x) => x.id === on.id);
      if (!n) return [];
      return [
        { label: "用当前姿态更新", disabled: !armReady || isBlankCopy(project, n.id),
          title: isBlankCopy(project, n.id) ? "空白尾节点沿用起点姿态" : needArm, onClick: () => updateNodeFromArm(n.id) },
        { label: "复制", onClick: () => void copyNodes([n.id]) },
        { label: "重命名", onClick: () => requestAnimationFrame(() => {
          const field = document.querySelector<HTMLInputElement>('input[aria-label="节点名字"]');
          field?.focus();
          field?.select();
        }) },
        ...(isEnd(project, n.id) ? [] : [{ label: n.stop ? "取消停留" : "设为停留", onClick: () => updateNode(n.id, { stop: !n.stop }) }]),
        null,
        { label: "删除", danger: true, onClick: removeSelected },
      ];
    }
    const e = project.edges?.find((x) => x.id === on.id);
    if (!e) return [];
    if (e.type === "blank") return [{ label: "删除空白", danger: true, onClick: removeSelected }];
    const noTarget = !e.target_id && !(project.targets ?? []).length;
    return [
      ...(canInsertBlankAfter(project, e.id) ? [{ label: "在此后插入空白", onClick: () => insertBlankAfter(e.id) }, null] : []),
      ...TYPES.map((t): MenuItem => ({
        label: TYPE_NAME[t], checked: e.type === t, disabled: t === "orbit" && noTarget, title: t === "orbit" && noTarget ? "先加一个目标点" : undefined,
        onClick: () => void setEdgeType(e.id, t),
      })),
      null,
      { label: "删除", danger: true, onClick: removeSelected },
    ];
  };

  const onDrop = (ev: React.DragEvent) => {
    const id = ev.dataTransfer.getData("text/keypose-id");
    const kp = keyposesMatch ? keyposes.find((k) => k.id === id) : undefined;
    if (!kp) return;
    ev.preventDefault();
    addNode({
      name: kp.name, q: kp.q, pose: kp.pose, thumb: kp.thumb, reproduce: "joint", stop: false, dwell: 0,
      canvas_xy: dropPoint({ x: ev.clientX, y: ev.clientY }),
    });
  };

  return (
    <div ref={wrap} style={{ flex: 1, minWidth: 0, minHeight: 0, position: "relative" }}
      onPointerMove={(e) => {
        pointer.current = { x: e.clientX, y: e.clientY };
        if (press.current && Math.hypot(e.clientX - press.current.x, e.clientY - press.current.y) > 8) endPress();
      }}
      onPointerLeave={() => { pointer.current = null; }}
      onPointerDownCapture={startPress} onPointerUpCapture={endPress} onPointerCancelCapture={endPress}
      onDragOver={(e) => { if (e.dataTransfer.types.includes("text/keypose-id")) e.preventDefault(); }} onDrop={onDrop}>
      <ReactFlow
        nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} colorMode="dark" fitView minZoom={0.3} maxZoom={2}
        snapToGrid snapGrid={[GRID, GRID]}
        deleteKeyCode={null} selectionKeyCode="Shift" multiSelectionKeyCode={null}
        onSelectionStart={() => { boxing.current = true; }} onSelectionEnd={() => { boxing.current = false; }}
        onNodesChange={onNodesChange} onNodeDragStart={onNodeDragStart} onNodeDragStop={onNodeDragStop}
        onNodeClick={(ev, n) => pick(ev, { kind: "node", id: n.id })}
        onEdgeClick={(ev, e) => pick(ev, { kind: "edge", id: e.id })}
        onPaneClick={() => select([])}
        onNodeContextMenu={(ev, n) => onContext({ kind: "node", id: n.id })(ev)}
        onEdgeContextMenu={(ev, e) => onContext({ kind: "edge", id: e.id })(ev)}
        onPaneContextMenu={onContext(null)}
        isValidConnection={(c) => canConnect(project, c.source, c.target)}
        onConnect={(c) => addEdge(c.source, c.target)}
        proOptions={{ hideAttribution: true }}
        style={{ background: "transparent" }}
      >
        <Background color="#2c3238" gap={GRID} />
        <Panel position="bottom-left" style={{ pointerEvents: "none" }}><Legend /></Panel>
        <Panel position="top-left" className="row">
          <button className="btn sm" type="button" title="按链的顺序排成一行"
            onClick={() => { arrange(); requestAnimationFrame(() => void fitView(FIT)); }}>整理</button>
          <button className="btn primary sm" type="button" disabled={!armReady} title={online ? "" : `要连着${boardName()}`}
            onClick={() => addNodeFromArm()}>设定当前画面为节点</button>
        </Panel>
      </ReactFlow>
      {menu && <Menu x={menu.x} y={menu.y} label="画布菜单" items={menuItems()} onClose={closeMenu} />}
      {(project.nodes ?? []).length === 0 && (
        <div className="dim" style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", pointerEvents: "none" }}>
          从节点库拖入常用节点，或点「设定当前画面为节点」
        </div>
      )}
    </div>
  );
}
