// Timeline under the canvas (user doc, 编排页 时间轴):
// - ruler and playhead: click or drag on it, the ghost arm in the 3D view shows that moment;
// - "运动时间": one block per interval, in the tone of its canvas line (drag its right edge to change the duration, never below
//   the planner's minimum; later nodes move along) and one block per dwell;
// - "变速曲线": the planned speed, read only in v1, each interval in its colour;
// - 匀速分配: share a total time over the chosen intervals by path length.
// With two arms (dual-arm design, 七之二) "运动时间" has one lane per arm, A above B, on one time scale:
// the lane of the arm shown is the one edited, the other is drawn dimmed and read only. The speed
// curve and the ghost are the arm shown's.

import { useEffect, useRef, useState } from "react";
import type { Edge, Track } from "../../contracts";
import { chainOrder, commit, evenSplit, pausePlayback, play, seek, totalTime, transient, useCompose, useTrack } from "../../logic/compose";
import { type ArmId, useStore } from "../../logic/store";
import { segTones, type Tone } from "./segments";

const GRIPPER_COLOR = "#8fb8d8"; // gripper opening line and readout
const CLIP_H = 26; // px, the 运动时间 track
const CURVE_H = 34; // px, the 变速曲线 track
const SMALL = { height: 22, padding: "0 8px", fontSize: "var(--fs-xs)" }; // the timeline's own small buttons
const DWELL: Tone = { line: "#6b665a", fill: "#34322d", edge: "#4a463d" }; // a dwell is warm grey, the arm stands still
const MIN_DURATION = 0.1; // s, when there is no plan yet

interface Block { kind: "move" | "dwell"; id: string; label: string; t0: number; dur: number; tone: Tone; edge?: Edge }

/** The blocks of a track along its chain, from the stored durations; null when it is not one chain. */
function blocksOf(track: Track | undefined): Block[] | null {
  const order = track ? chainOrder(track) : null;
  if (!track || !order || order.length < 2) return null;
  const edgeAfter = new Map((track.edges ?? []).map((e) => [e.from, e]));
  const tones = segTones(track);
  const blocks: Block[] = [];
  let t = 0;
  order.forEach((n, i) => {
    const stop = i === 0 || i === order.length - 1 || !!n.stop;
    if (stop && (n.dwell ?? 0) > 0) {
      blocks.push({ kind: "dwell", id: n.id, label: `停 ${n.name}`, t0: t, dur: n.dwell!, tone: DWELL });
      t += n.dwell!;
    }
    const e = edgeAfter.get(n.id);
    if (e && i < order.length - 1) {
      blocks.push({ kind: "move", id: e.id, label: `${n.name} → ${order[i + 1].name}`, t0: t, dur: e.duration, tone: tones.get(e.id)!, edge: e });
      t += e.duration;
    }
  });
  return blocks;
}

const end = (blocks: Block[] | null) => (blocks?.length ? blocks[blocks.length - 1].t0 + blocks[blocks.length - 1].dur : 0);

/** Width of an element that may appear later (the timeline only shows once there is a chain). */
function useWidth() {
  const ref = useRef<HTMLDivElement | null>(null);
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [w, setW] = useState(600);
  useEffect(() => {
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, [el]);
  const attach = (node: HTMLDivElement | null) => { ref.current = node; setEl(node); };
  return [ref, attach, w] as const;
}

function tickStep(total: number, px: number) {
  for (const s of [0.5, 1, 2, 5, 10, 20, 30, 60]) if ((s / total) * px >= 48) return s;
  return 120;
}

// Transport icons, drawn so they look the same everywhere (the ⏮ ⏸ characters can turn into emoji).
const ICON: Record<string, string> = {
  start: "M3 2h2v12H3zM14 2v12L6 8z",
  back: "M13 2v12L4 8z",
  pause: "M4 2h3v12H4zM9 2h3v12H9z",
  play: "M3 2v12l9-6z",
  end: "M11 2h2v12h-2zM2 2v12l8-6z",
};

function Btn({ icon, label, on, disabled, onClick }: { icon: string; label: string; on?: boolean; disabled?: boolean; onClick: () => void }) {
  return (
    <button className={`btn sm ${on ? "on" : ""}`} type="button" title={label} aria-label={label} disabled={disabled} onClick={onClick}
      style={{ width: 24, height: 22, padding: 0 }}>
      <svg width={10} height={10} viewBox="0 0 16 16" fill="currentColor"><path d={ICON[icon]} /></svg>
    </button>
  );
}

/** Which arm a lane is: on its left end, above the blocks. */
function LaneTag({ name, current = false }: { name: string; current?: boolean }) {
  return (
    <span style={{
      position: "absolute", left: 0, top: 0, bottom: 0, width: 18, zIndex: 1, display: "flex", alignItems: "center", justifyContent: "center",
      fontSize: "var(--fs-xs)", fontWeight: 600, pointerEvents: "none",
      background: current ? "var(--text)" : "var(--line-2)", color: current ? "var(--bg)" : "var(--text-dim)",
    }}>{name}</span>
  );
}

/** 回到起点、倒放、暂停、正放、回到终点: plays the ghost arm only, the real arm does not move. */
function Transport() {
  const plan = useCompose((s) => s.plan);
  const playing = useCompose((s) => s.playing);
  const total = totalTime(plan);
  const off = total === null;
  return (
    <span className="row" style={{ gap: 2 }} title="只播放影子，真机不动">
      <Btn icon="start" label="回到起点" disabled={off} onClick={() => seek(0)} />
      <Btn icon="back" label="倒放" on={playing < 0} disabled={off} onClick={() => play(-1)} />
      <Btn icon="pause" label="暂停" disabled={off || playing === 0} onClick={pausePlayback} />
      <Btn icon="play" label="正放" on={playing > 0} disabled={off} onClick={() => play(1)} />
      <Btn icon="end" label="回到终点" disabled={off} onClick={() => seek(total ?? 0)} />
    </span>
  );
}

export function Timeline() {
  const project = useCompose((s) => s.project);
  const track = useTrack();
  const arm = useStore((s) => s.arm);
  const arms = useStore((s) => s.arms);
  const plan = useCompose((s) => s.plan);
  const planning = useCompose((s) => s.planning);
  const selection = useCompose((s) => s.selection);
  const rangeEnd = useCompose((s) => s.rangeEnd);
  const playhead = useCompose((s) => s.playhead);
  const runT = useStore((s) => (plan?.trajectory && s.status?.traj_id === plan.trajectory.id ? s.status?.traj_time ?? null : null));
  const [ref, attach, width] = useWidth();
  const [split, setSplit] = useState<string | null>(null); // total seconds being typed

  const dual = arms.length > 1;
  const mine = blocksOf(track ?? undefined);
  const lanes = dual ? arms.map((a) => ({ id: a.id as ArmId, name: a.name, blocks: a.id === arm ? mine : blocksOf(project?.tracks[a.id]) })) : [];
  if (!project || (!mine && !lanes.some((l) => l.blocks))) {
    return (
      <div className="dim" style={{ height: 100, flex: "none", display: "flex", alignItems: "center", justifyContent: "center", borderTop: "1px solid var(--line)" }}>
        {project ? "节点连成一条链以后，这里显示时间轴" : ""}
      </div>
    );
  }

  const minDur = new Map((plan?.intervals ?? []).map((iv) => [`${iv.from}>${iv.to}`, iv.min_duration]));
  const blocks: Block[] = mine ?? [];
  const total = Math.max(end(mine), ...lanes.map((l) => end(l.blocks)), 0.1);
  const px = Math.max(width, 100);
  const x = (s: number) => (s / total) * px;
  const step = tickStep(total, px);

  // selected range of intervals (edge ids in chain order)
  const moves = blocks.filter((b) => b.kind === "move").map((b) => b.id);
  const selEdge = selection?.kind === "edge" ? selection.id : null;
  const a = selEdge ? moves.indexOf(selEdge) : -1;
  const b = rangeEnd ? moves.indexOf(rangeEnd) : a;
  const chosen = a >= 0 && b >= 0 ? moves.slice(Math.min(a, b), Math.max(a, b) + 1) : moves;

  const setPlayhead = (clientX: number) => {
    const r = ref.current!.getBoundingClientRect();
    const s = Math.max(0, Math.min(total, ((clientX - r.left) / px) * total));
    seek(s);
  };
  const scrub = (ev: React.PointerEvent) => {
    (ev.target as Element).setPointerCapture(ev.pointerId);
    setPlayhead(ev.clientX);
  };

  const drag = (blk: Block) => (ev: React.PointerEvent) => {
    ev.stopPropagation();
    (ev.target as Element).setPointerCapture(ev.pointerId);
    const x0 = ev.clientX;
    const d0 = blk.dur;
    const lo = blk.kind === "move" ? minDur.get(`${blk.edge!.from}>${blk.edge!.to}`) ?? MIN_DURATION : 0;
    const scale = total / px; // s per px at the start of the drag
    const move = (e: PointerEvent) => {
      const d = Math.max(lo, Math.round((d0 + (e.clientX - x0) * scale) * 10) / 10);
      transient((p) => {
        if (blk.kind === "move") p.edges = (p.edges ?? []).map((x) => (x.id === blk.id ? { ...x, duration: d } : x));
        else p.nodes = (p.nodes ?? []).map((x) => (x.id === blk.id ? { ...x, dwell: d } : x));
      });
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      commit();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  // speed samples every 0.05 s over the whole timeline, cut into one path per block
  const speeds = plan?.preview?.speeds ?? [];
  const vmax = Math.max(1e-6, ...speeds);
  const curves = speeds.length ? blocks.map((blk) => {
    const i0 = Math.max(0, Math.floor(blk.t0 / 0.05));
    const i1 = Math.min(speeds.length - 1, Math.ceil((blk.t0 + blk.dur) / 0.05));
    const d = speeds.slice(i0, i1 + 1).map((v, k) => `${k ? "L" : "M"}${x(Math.min((i0 + k) * 0.05, total)).toFixed(1)} ${(CURVE_H - 3 - (v / vmax) * (CURVE_H - 7)).toFixed(1)}`).join(" ");
    return { key: blk.kind + blk.id, d, color: blk.tone.line };
  }) : [];
  // gripper channel of the planned trajectory, as opening (top of the curve area = open): the 3D
  // model has no gripper, so this line and the readout at the playhead are where a preview shows it
  const gkeys = plan?.trajectory?.gripper ?? [];
  const gy = (closure: number) => (3 + closure * (CURVE_H - 6)).toFixed(1);
  const gripperPath = gkeys.length
    ? gkeys.map((k, i) => `${i ? "L" : "M"}${x(Math.min(k.time, total)).toFixed(1)} ${gy(k.closure)}`).join(" ")
      + ` L${px} ${gy(gkeys[gkeys.length - 1].closure)}`
    : null;
  const gripperAt = (t: number | null) => {
    if (t === null || !gkeys.length || t < gkeys[0].time) return null;
    for (let i = 1; i < gkeys.length; i++) {
      const a = gkeys[i - 1], b = gkeys[i];
      if (t < b.time) return b.time > a.time ? a.closure + (b.closure - a.closure) * (t - a.time) / (b.time - a.time) : a.closure;
    }
    return gkeys[gkeys.length - 1].closure;
  };
  const gNow = gripperAt(runT ?? playhead);
  const firstIssue = plan && !plan.ok ? plan.issues?.[0]?.message : null;
  const chosenTotal = blocks.filter((x) => chosen.includes(x.id)).reduce((s, x) => s + x.dur, 0);
  const line = (s: number | null, color: string) => s !== null && (
    <div style={{ position: "absolute", top: 0, bottom: 0, left: x(s), width: 2, marginLeft: -1, background: color, pointerEvents: "none" }} />
  );

  return (
    <div role="group" aria-label="时间轴" style={{ flex: "none", borderTop: "1px solid var(--line)", padding: "5px 12px 8px", display: "flex", flexDirection: "column", gap: 4 }}>
      <div className="row" style={{ minHeight: 24, gap: 10 }}>
        <Transport />
        <span className="mono" style={{ fontSize: "var(--fs-sm)", whiteSpace: "nowrap" }}>
          {playhead !== null ? playhead.toFixed(1) : "—"}<span className="dim"> / {total.toFixed(1)} s</span>
        </span>
        {gkeys.length > 0 && (
          <span className="mono" title="编排出来的夹爪目标开度（100% 张开，0% 夹紧；不是实测）" style={{ fontSize: "var(--fs-xs)", color: GRIPPER_COLOR, whiteSpace: "nowrap" }}>
            夹爪 {gNow === null ? "不动" : `${Math.round((1 - gNow) * 100)}%`}
          </span>
        )}
        <span style={{ fontSize: "var(--fs-xs)", color: firstIssue ? "var(--danger)" : "var(--text-dim)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
          title={firstIssue ?? undefined}>
          {planning ? "编排中…" : firstIssue ?? ""}
        </span>
        <span className="grow" />
        {split === null ? (
          <button className="btn sm" type="button" style={SMALL} disabled={!plan?.intervals?.length}
            title={chosen.length === moves.length ? "全部区间" : `选中的 ${chosen.length} 个区间（Shift+点区间选范围）`}
            onClick={() => setSplit(chosenTotal.toFixed(1))}>匀速分配{chosen.length === moves.length ? "" : `（${chosen.length} 段）`}</button>
        ) : (
          <span className="row" style={{ gap: 4 }}>
            <span className="lbl" style={{ fontSize: "var(--fs-xs)" }}>总时长</span>
            <input className="num" aria-label="匀速分配总时长" autoFocus style={{ width: 56, height: 22 }} value={split} onChange={(e) => setSplit(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Escape") setSplit(null); if (e.key === "Enter") { const v = parseFloat(split); if (v > 0) evenSplit(chosen, v); setSplit(null); } }} />
            <span className="lbl" style={{ fontSize: "var(--fs-xs)" }}>s</span>
            <button className="btn sm" type="button" style={SMALL} onClick={() => { const v = parseFloat(split); if (v > 0) evenSplit(chosen, v); setSplit(null); }}>分配</button>
            <button className="btn sm ghost" type="button" style={SMALL} onClick={() => setSplit(null)}>取消</button>
          </span>
        )}
        {playhead !== null && <button className="btn sm ghost" type="button" style={SMALL} onClick={() => useCompose.setState({ playhead: null, playing: 0, ghostQ: null, ghostKey: null })}>隐藏影子</button>}
      </div>
      <div ref={attach} style={{ position: "relative", display: "flex", flexDirection: "column", gap: 4 }}>
        <div style={{ position: "relative", height: 14, cursor: "col-resize", touchAction: "none" }}
          onPointerDown={scrub} onPointerMove={(e) => e.buttons && setPlayhead(e.clientX)}>
          {Array.from({ length: Math.floor(total / step) + 1 }, (_, i) => i * step).filter((s) => x(s) < px - 24).map((s) => (
            <span key={s} className="mono" style={{ position: "absolute", left: x(s), fontSize: 10, lineHeight: "14px", color: "var(--text-faint)", borderLeft: "1px solid var(--line-2)", paddingLeft: 3, height: 14 }}>{s}s</span>
          ))}
        </div>
        {(dual ? lanes : [{ id: arm, name: "", blocks: mine }]).map((lane) => lane.id === arm ? (
        <div key={lane.id} role="group" aria-label={dual ? `运动时间 ${lane.name} 臂` : "运动时间"} className="row" style={{ gap: 0, height: CLIP_H }}>
          <div style={{ position: "relative", flex: 1, height: CLIP_H }}>
            {dual && <LaneTag name={lane.name} current />}
            {!mine && <span className="dim" style={{ position: "absolute", left: 24, lineHeight: `${CLIP_H}px`, fontSize: "var(--fs-xs)" }}>{lane.name} 臂这一轨还没连成一条链</span>}
            {blocks.map((blk) => {
              const sel = blk.kind === "move" && (chosen.length < moves.length ? chosen.includes(blk.id) : selEdge === blk.id);
              const issue = blk.kind === "move" && plan?.issues?.some((i) => i.edge_id === blk.id);
              return (
                <div key={blk.kind + blk.id} title={`${blk.label} ${blk.dur.toFixed(2)} s`}
                  onClick={(e) => {
                    if (blk.kind !== "move") return useCompose.setState({ selection: { kind: "node", id: blk.id }, rangeEnd: null });
                    if (e.shiftKey && selEdge) useCompose.setState({ rangeEnd: blk.id });
                    else useCompose.setState({ selection: { kind: "edge", id: blk.id }, rangeEnd: null });
                  }}
                  style={{
                    position: "absolute", left: x(blk.t0), width: Math.max(x(blk.dur) - 3, 4), top: 0, bottom: 0,
                    background: blk.tone.fill,
                    boxShadow: `inset 0 0 0 ${issue || sel ? 1.5 : 1}px ${issue ? "var(--danger)" : sel ? "var(--text)" : blk.tone.edge}`,
                    display: "flex", alignItems: "center", gap: 6, padding: `0 10px 0 ${dual && blk.t0 === 0 ? 24 : 8}px`, overflow: "hidden", cursor: "pointer", fontSize: "var(--fs-xs)",
                    color: blk.kind === "dwell" ? "#b5ab92" : "#d6d8db",
                  }}>
                  <span style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{blk.label}</span>
                  <span className="mono" style={{ marginLeft: "auto", opacity: 0.75 }}>{blk.dur.toFixed(1)} s</span>
                  <i onPointerDown={drag(blk)} title="拖动改时长" style={{ position: "absolute", right: 0, top: 0, bottom: 0, width: 7, cursor: "ew-resize" }} />
                </div>
              );
            })}
          </div>
        </div>
        ) : (
        <div key={lane.id} role="group" aria-label={`运动时间 ${lane.name} 臂（只读）`} className="row" style={{ gap: 0, height: CLIP_H }}
          title={`${lane.name} 臂的轨：切到 ${lane.name} 臂才能改`}>
          <div style={{ position: "relative", flex: 1, height: CLIP_H, opacity: 0.45 }}>
            <LaneTag name={lane.name} />
            {!lane.blocks && <span className="dim" style={{ position: "absolute", left: 24, lineHeight: `${CLIP_H}px`, fontSize: "var(--fs-xs)" }}>
              {project.tracks[lane.id] ? "还没连成一条链" : "这个工程没有这台臂的轨"}</span>}
            {(lane.blocks ?? []).map((blk) => (
              <div key={blk.kind + blk.id} style={{
                position: "absolute", left: x(blk.t0), width: Math.max(x(blk.dur) - 3, 4), top: 0, bottom: 0, background: blk.tone.fill,
                boxShadow: `inset 0 0 0 1px ${blk.tone.edge}`, display: "flex", alignItems: "center", gap: 6,
                padding: `0 10px 0 ${blk.t0 === 0 ? 24 : 8}px`, overflow: "hidden", fontSize: "var(--fs-xs)", color: blk.kind === "dwell" ? "#b5ab92" : "#d6d8db",
              }}>
                <span style={{ whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{blk.label}</span>
                <span className="mono" style={{ marginLeft: "auto", opacity: 0.75 }}>{blk.dur.toFixed(1)} s</span>
              </div>
            ))}
          </div>
        </div>
        ))}
        <div className="row" style={{ gap: 0, height: CURVE_H }}>
          <svg aria-label="变速曲线" width={px} height={CURVE_H} style={{ flex: "none", background: "var(--track)", borderRadius: 2, cursor: "col-resize", touchAction: "none" }}
            onPointerDown={scrub} onPointerMove={(e) => e.buttons && setPlayhead(e.clientX)}>
            {[0.25, 0.5, 0.75].map((f) => <line key={f} x1={0} x2={px} y1={CURVE_H * f} y2={CURVE_H * f} stroke="#1f2327" />)}
            {blocks.slice(1).map((blk) => <line key={blk.kind + blk.id} x1={x(blk.t0)} x2={x(blk.t0)} y1={0} y2={CURVE_H} stroke="#2b3036" />)}
            {curves.map((c) => <path key={c.key} d={c.d} fill="none" stroke={c.color} strokeWidth={1.5} />)}
            {gripperPath && <path d={gripperPath} fill="none" stroke={GRIPPER_COLOR} strokeWidth={1.2} strokeDasharray="4 3"><title>夹爪开度（上张开，下夹紧）</title></path>}
          </svg>
        </div>
        {line(playhead, "var(--text)")}
        {line(runT, "var(--accent)")}
      </div>
    </div>
  );
}
