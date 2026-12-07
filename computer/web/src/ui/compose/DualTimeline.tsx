// The two tracks of the open project share one preview clock.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import type { Project } from "../../contracts";
import {
  EDIT_TRACKS, canInsertBlankAfter, clearPlayback, commit, evenSplit, insertBlankAfter, matchingTrackUpload, pausePlayback, play, projectForTrack, seek, select, setTrackOffset,
  switchEditTrack, trackTiming, transient, useCompose, type Sel,
} from "../../logic/compose";
import { isProjectLocked, useChat } from "../../logic/chat";
import { type Arm, useStore } from "../../logic/store";
import { NodePhoto } from "./NodePhoto";
import { segTones } from "./segments";

const GUTTER = 122;
const TAIL = 108;
const PREVIEW_WIDTH = 80;
const PREVIEW_GAP = 4;
const MIN_THUMB_WIDTH = 54;
const PAIR_WIDTH = 2 * MIN_THUMB_WIDTH + PREVIEW_GAP + 2;
const MAX_CONTENT_WIDTH = 4_000_000;
const TICK_STEPS = [0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600];

const SMALL = { height: 23, padding: "0 7px", fontSize: "var(--fs-xs)" };

type Timing = ReturnType<typeof trackTiming>;
type Point = Timing["nodes"][number];

function previewLayout(points: Point[], offset: number, pixelsPerSecond: number) {
  const startPoint = points[0];
  if (points.length === 1) {
    const timeX = (offset + startPoint.time) * pixelsPerSecond;
    return [{ first: startPoint, last: null, startTime: startPoint.time, startX: timeX, endX: timeX,
      left: timeX, width: PREVIEW_WIDTH }];
  }

  return points.slice(0, -1).map((first, index) => {
    const last = points[index + 1];
    const startTime = first.time + first.dwell;
    const startX = (startTime + offset) * pixelsPerSecond;
    const endX = (last.time + offset) * pixelsPerSecond;
    return { first, last, startTime, startX, endX, left: startX, width: Math.max(0, endX - startX) };
  });
}

function TrackRunCursor({ arm, trajectoryId, offset, duration, pps, follow }: {
  arm: Arm;
  trajectoryId?: string;
  offset: number;
  duration: number;
  pps: number;
  follow: (arm: Arm, position: number) => void;
}) {
  const elapsed = useStore((s) => {
    const status = s.armStatuses[arm];
    if (!trajectoryId || status?.traj_id !== trajectoryId) return null;
    return status.state === "MOVING_TO_START" ? 0 : status.traj_time ?? null;
  });
  const time = elapsed === null ? null : offset + Math.min(duration, Math.max(0, elapsed));
  useEffect(() => {
    if (time !== null) follow(arm, time * pps);
  }, [arm, follow, pps, time]);
  if (time === null) return null;
  return <div className="dual-playhead dual-execution-head" role="img" style={{ left: time * pps }}
    aria-label={"机械臂 " + arm + " 执行位置 " + time.toFixed(1) + " 秒"}>
    <span className="mono" aria-hidden="true">{time.toFixed(1)} s</span>
  </div>;
}

function TrackRow({ arm, project, timing, offset, pps, width, visibleFrom, visibleTo, trajectoryId, zoomTo, follow }: {
  arm: Arm;
  project: Project | null;
  timing: Timing | null;
  offset: number;
  pps: number;
  width: number;
  visibleFrom: number;
  visibleTo: number;
  trajectoryId?: string;
  zoomTo: (start: number, end: number) => void;
  follow: (arm: Arm, position: number) => void;
}) {
  const active = useCompose((s) => s.editArm === arm);
  const selection = useCompose((s) => s.selection);
  const playhead = useCompose((s) => s.playhead);
  const plan = useCompose((s) => active && s.planRev === s.rev ? s.plan : null);
  const locked = useChat(() => isProjectLocked(project?.id));
  const tones = useMemo(() => project ? segTones(project) : null, [project]);
  const points = timing?.nodes ?? [];
  const ref = project?.nodes?.[0]?.pose;
  const current = playhead === null ? undefined : points.reduce<Point | undefined>((picked, point) => offset + point.time <= playhead ? point : picked, undefined);
  const x = (t: number) => (t + offset) * pps;
  const previews = previewLayout(points, offset, pps);

  const choose = (selection: Sel, at: number, extend = false) => {
    if (!switchEditTrack(arm)) return;
    seek(at);
    const current = useCompose.getState().selection;
    if (extend && selection.kind === "edge" && current?.kind === "edge") {
      useCompose.setState({ rangeEnd: selection.id });
    } else {
      select([selection]);
    }
  };

  const resize = (point: Point, field: "duration" | "dwell") => (event: ReactPointerEvent<HTMLElement>) => {
    if (event.button !== 0 || !active || locked || !project) return;
    event.stopPropagation();
    event.preventDefault();
    const edge = point.edge;
    if (field === "duration" && !edge) return;
    const x0 = event.clientX;
    const initial = field === "duration" ? edge!.duration : point.dwell;
    const min = field === "duration" ? Math.max(0.1,
      plan?.intervals?.find((p) => p.from === edge!.from && p.to === edge!.to)?.min_duration ?? 0.1) : 0;
    const stillEditing = () => {
      const st = useCompose.getState();
      return st.editArm === arm && st.project?.id === project.id;
    };
    const move = (e: PointerEvent) => {
      if (e.pointerId !== event.pointerId || !stillEditing()) return;
      const next = Math.max(min, Math.round((initial + (e.clientX - x0) / pps) * 10) / 10);
      transient((p) => {
        if (field === "duration") p.edges = (p.edges ?? []).map((e) => e.id === edge!.id ? { ...e, duration: next } : e);
        else p.nodes = (p.nodes ?? []).map((n) => n.id === point.node.id ? { ...n, dwell: next } : n);
      });
    };
    const done = (e: PointerEvent) => {
      if (e.pointerId !== event.pointerId) return;
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", done);
      window.removeEventListener("pointercancel", done);
      if (stillEditing()) commit();
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", done);
    window.addEventListener("pointercancel", done);
  };

  return (
    <div className={"dual-track" + (active ? " editing" : "")}>
      <div className="dual-track-label">
        <button className={"btn sm" + (active ? " on" : "")} type="button"
          aria-pressed={active} onClick={() => switchEditTrack(arm)}>机械臂 {arm}</button>
        <span className="dual-track-project" title={project?.name}>{project?.name ?? "未打开工程"}</span>
        <label className="row dual-track-offset">
          起始
          <input key={offset} className="num" type="number" min={0} max={3600} step={0.1} defaultValue={offset}
            disabled={!project || locked} aria-label={"机械臂 " + arm + " 起始时间"} title="调整整条轨道在时间轴上的起点"
            onBlur={(e) => {
              const value = e.currentTarget.valueAsNumber;
              if (Number.isFinite(value)) setTrackOffset(arm, value);
              else e.currentTarget.value = String(offset);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
              if (e.key === "Escape") { e.currentTarget.value = String(offset); e.currentTarget.blur(); }
            }} />
          秒
        </label>
      </div>
      <div className="dual-track-content" style={{ width }}>
        {!points.length && (
          <span className="dual-track-empty">
            {!project ? "从工程库打开或新建一个双机械臂工程"
              : (project.nodes?.length ?? 0) > 0 ? "把节点连成一条链后显示时间"
              : "在画布中设定当前画面为节点"}
          </span>
        )}
        {previews.map(({ first, last, startTime, startX, endX, left, width }) => {
          if (left + width < visibleFrom - PREVIEW_WIDTH || left > visibleTo + PREVIEW_WIDTH) return null;
          const blank = first.edge?.type === "blank";
          const trackName = blank ? "空白" : last ? "轨迹 " + first.motionNumber : first.node.name;
          const tone = first.edge && tones?.get(first.edge.id);
          const collapsed = last !== null && width < PAIR_WIDTH;
          const thumbWidth = last ? Math.min(PREVIEW_WIDTH, Math.floor((width - PREVIEW_GAP - 2) / 2)) : PREVIEW_WIDTH - 2;
          const firstTime = startTime + offset;
          const lastTime = (last?.time ?? startTime) + offset;
          const collapsedTitle = trackName + " · " + first.node.name + " → " + (last?.node.name ?? "") +
            " · " + Number(firstTime.toFixed(3)) + "–" + Number(lastTime.toFixed(3)) + " 秒 · 放大查看首尾";
          const shots = last
            ? [{ point: first, time: startTime, prefix: "首" }, { point: last, time: last.time, prefix: "尾" }]
            : [{ point: first, time: startTime, prefix: "" }];
          return (
            <div key={first.node.id}>
              {collapsed ? (
                <button type="button" className="dual-track-preview-folded" style={{ left, width }}
                  aria-label={collapsedTitle} title={collapsedTitle} onClick={() => zoomTo(firstTime, lastTime)}>
                  <span className="dual-track-preview-name" aria-hidden="true">{width >= 44 ? trackName : ""}</span>
                  <NodePhoto pose={first.node.pose} name={first.node.name} storedThumb={first.node.thumb} reference={ref} arm={arm} inTimeline crop />
                  {width >= 58 && <span className="dual-track-folded-caption">首 · {first.node.name}</span>}
                </button>
              ) : (
              <div className="dual-track-preview-pair" role="group" aria-label={last ? trackName + "首尾缩略图" : trackName}
                style={{ left, width, borderColor: tone?.edge }}>
                <span className="dual-track-preview-name">{trackName}</span>
                <div className="dual-track-preview-shots">
                  {shots.map(({ point, time, prefix }) => {
                    const name = point.node.name;
                    const label = prefix ? prefix + " · " + name : name;
                    const chosen = active && selection?.id === point.node.id;
                    const title = trackName + " · " + label + " · " + Number((time + offset).toFixed(3)) + " 秒";
                    return (
                      <button key={point.node.id} type="button" className={"dual-track-thumb" + (chosen || point === current ? " on" : "")}
                        style={{ width: thumbWidth }} title={title}
                        onClick={() => void choose({ kind: "node", id: point.node.id }, time + offset)}>
                        <NodePhoto pose={point.node.pose} name={name} storedThumb={point.node.thumb} reference={ref} arm={arm} inTimeline />
                        <span>{label}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
              )}
              <i className="dual-track-node-tick" style={{ left: startX }} aria-hidden="true" />
              {last && <i className="dual-track-node-tick" style={{ left: endX }} aria-hidden="true" />}
            </div>
          );
        })}
        {points.map((p, i) => {
          const next = points[i + 1];
          const tone = p.edge && tones?.get(p.edge.id);
          const moveStart = p.time + p.dwell;
          const edge = p.edge;
          const sel = active && selection?.kind === "edge" && selection.id === edge?.id;
          const issue = edge && plan?.issues?.some((item) => item.edge_id === edge.id);
          const label = edge?.type === "blank" ? "空白 / " + edge.duration.toFixed(1) + " 秒" : "轨迹 " + p.motionNumber;
          return (
            <div key={p.node.id}>
              {p.dwell > 0 && (
                <div className="dual-track-clip dwell" style={{ left: x(p.time), width: p.dwell * pps }}>
                  <button type="button" title={p.node.name + " 停留 " + p.dwell.toFixed(1) + " 秒"}
                    onClick={() => void choose({ kind: "node", id: p.node.id }, p.time + offset)}>停留</button>
                  {active && !locked && p.dwell * pps >= 18 && <i title="拖动改停留时长" onPointerDown={resize(p, "dwell")} />}
                </div>
              )}
              {edge && next && (
                <div className={"dual-track-clip" + (sel ? " on" : "")} style={{
                  left: x(moveStart), width: edge.duration * pps,
                  background: tone?.fill,
                  boxShadow: "inset 0 0 0 1px " + (issue ? "var(--danger)" : sel ? "var(--text)" : tone?.edge ?? "var(--line-3)"),
                }}>
                  <button type="button" title={edge.type === "blank" ? label : p.node.name + " → " + next.node.name + " · " + edge.duration.toFixed(1) + " 秒"}
                    onClick={(ev) => void choose({ kind: "edge", id: edge.id }, moveStart + offset, ev.shiftKey)}
                    onDoubleClick={() => zoomTo(moveStart + offset, next.time + offset)}>
                    {label}
                  </button>
                  {active && !locked && edge.duration * pps >= 18 && <i title="拖动改区间时长" onPointerDown={resize(p, "duration")} />}
                </div>
              )}
            </div>
          );
        })}
        <TrackRunCursor arm={arm} trajectoryId={trajectoryId} offset={offset}
          duration={timing?.duration ?? 0} pps={pps} follow={follow} />
      </div>
    </div>
  );
}

export function DualTimeline() {
  const editing = useCompose((s) => s.editArm);
  const controlledArm = useStore((s) => s.arm);
  const current = useCompose((s) => s.project);
  const uploadedTracks = useCompose((s) => s.uploadedTracks);
  const currentTrajectory = useCompose((s) => s.planRev === s.rev ? s.plan?.trajectory?.id : undefined);
  const plan = useCompose((s) => s.plan);
  const planning = useCompose((s) => s.planning);
  const selection = useCompose((s) => s.selection);
  const rangeEnd = useCompose((s) => s.rangeEnd);
  const playhead = useCompose((s) => s.playhead);
  const playing = useCompose((s) => s.playing);
  const scroller = useRef<HTMLDivElement>(null);
  const ruler = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState(620);
  const [zoomLevel, setZoomLevel] = useState(0);
  const [scrollLeft, setScrollLeft] = useState(0);
  const pendingZoom = useRef<{ time: number; viewportX: number } | null>(null);
  const [split, setSplit] = useState(false);
  const locked = useChat(() => isProjectLocked(current?.id));
  useEffect(() => {
    const viewport = scroller.current!;
    const update = () => setAvailable(viewport.clientWidth);
    const observer = new ResizeObserver(update);
    observer.observe(viewport);
    update();
    return () => observer.disconnect();
  }, []);
  useEffect(() => { setSplit(false); }, [editing, current?.id]);

  const rows = useMemo(() => {
    const rows = EDIT_TRACKS.map((arm) => {
      const project = projectForTrack(arm, { editArm: editing, project: current });
      const trajectoryId = matchingTrackUpload(project, uploadedTracks[arm], arm) ?? (arm === editing ? currentTrajectory : undefined);
      return { arm, project, trajectoryId, timing: project ? trackTiming(project) : null, offset: project?.start_offset ?? 0 };
    });
    return rows;
  }, [editing, current, uploadedTracks, currentTrajectory]);
  const selected = rows.find((row) => row.arm === editing);
  const chosenPoint = selection?.kind === "node" ? selected?.timing?.nodes.find(({ node }) => node.id === selection.id) : undefined;
  const alignOffset = chosenPoint && playhead !== null ? playhead - chosenPoint.time : null;
  const ids = (selected?.timing?.nodes ?? []).flatMap((p) => p.edge && p.edge.type !== "blank" ? [p.edge.id] : []);
  const selectedEdge = selection?.kind === "edge" ? selection.id : null;
  const canInsert = !locked && selectedEdge !== null && canInsertBlankAfter(current, selectedEdge);
  const first = selectedEdge ? ids.indexOf(selectedEdge) : -1;
  const last = rangeEnd ? ids.indexOf(rangeEnd) : -1;
  const chosen = first >= 0 && last >= 0 ? ids.slice(Math.min(first, last), Math.max(first, last) + 1) : ids;
  const end = Math.max(...rows.map(({ timing, offset }) => timing?.nodes.length ? timing.duration + offset : 0));
  const range = Math.max(end, 5);
  const viewportWidth = Math.max(1, available - GUTTER);
  const basePps = Math.max(1, viewportWidth - TAIL) / range;
  const ppsLimit = Math.max(basePps, Math.min(20_000, MAX_CONTENT_WIDTH / range));
  const maxLevel = Math.max(0, Math.floor(Math.log2(ppsLimit / basePps) * 4) / 4);
  const level = Math.min(zoomLevel, maxLevel);
  const pps = basePps * 2 ** level;
  const width = Math.max(viewportWidth, Math.ceil(range * pps + TAIL));

  const followRun = useCallback((arm: Arm, position: number) => {
    const viewport = scroller.current;
    if (!viewport || useStore.getState().arm !== arm) return;
    if (position < viewport.scrollLeft || position > viewport.scrollLeft + viewportWidth - 10) {
      viewport.scrollLeft = Math.max(0, position - viewportWidth * 0.2);
    }
  }, [viewportWidth]);

  const changeZoom = useCallback((requested: number, anchorTime?: number, viewportX?: number) => {
    const viewport = scroller.current;
    if (!viewport) return;
    const next = Math.min(maxLevel, Math.max(0, requested));
    const headX = playhead === null ? -1 : playhead * pps - viewport.scrollLeft;
    const x = viewportX ?? (anchorTime !== undefined || headX < 0 || headX > viewportWidth ? viewportWidth / 2 : headX);
    const time = anchorTime ?? (viewport.scrollLeft + x) / pps;
    if (next === level) {
      if (anchorTime !== undefined) viewport.scrollLeft = time * pps - x;
      return;
    }
    pendingZoom.current = { time, viewportX: x };
    setZoomLevel(next);
  }, [level, maxLevel, playhead, pps, viewportWidth]);

  useLayoutEffect(() => {
    const viewport = scroller.current;
    if (!viewport) return;
    if (pendingZoom.current) {
      const { time, viewportX } = pendingZoom.current;
      pendingZoom.current = null;
      viewport.scrollLeft = time * pps - viewportX;
    }
    setScrollLeft(viewport.scrollLeft);
  }, [pps, width]);

  useEffect(() => {
    const viewport = scroller.current;
    if (!viewport) return;
    const wheel = (e: WheelEvent) => {
      if ((!e.ctrlKey && !e.metaKey) || e.deltaY === 0) return;
      e.preventDefault();
      const x = Math.min(viewportWidth, Math.max(0, e.clientX - viewport.getBoundingClientRect().left - GUTTER));
      changeZoom(level + (e.deltaY < 0 ? 0.5 : -0.5), undefined, x);
    };
    viewport.addEventListener("wheel", wheel, { passive: false });
    return () => viewport.removeEventListener("wheel", wheel);
  }, [changeZoom, level, viewportWidth]);

  const zoomTo = (start: number, stop: number) => {
    if (stop <= start) return;
    const desired = Math.max(PAIR_WIDTH + 2, Math.min(PAIR_WIDTH + 36, viewportWidth * 0.8)) / (stop - start);
    const target = Math.ceil(Math.log2(desired / basePps) * 4) / 4;
    changeZoom(Math.max(level, target), (start + stop) / 2);
  };

  const jump = (time: number) => {
    seek(time);
    const viewport = scroller.current;
    if (viewport && (time * pps < viewport.scrollLeft || time * pps > viewport.scrollLeft + viewportWidth)) {
      viewport.scrollLeft = time * pps - viewportWidth / 2;
    }
  };

  const step = TICK_STEPS.find((s) => s * pps >= 54) ?? Math.ceil(54 / pps);
  const firstTick = Math.max(0, Math.floor(scrollLeft / (pps * step)) - 1);
  const lastTick = Math.min(Math.floor(range / step), Math.ceil((scrollLeft + viewportWidth) / (pps * step)) + 1);
  const scrub = (clientX: number) => seek((clientX - ruler.current!.getBoundingClientRect().left) / pps);
  const issue = !planning && plan && !plan.ok ? plan.issues?.[0]?.message : undefined;
  const timePrecision = pps >= 1000 ? 3 : pps >= 100 ? 2 : 1;
  return (
    <section className="dual-timeline card" aria-label="双轨时间轴">
      <div className="dual-timeline-tools row">
        <b>双轨时间轴</b>
        <span className="row" style={{ gap: 4 }}>
          <button className="btn sm" type="button" style={SMALL} disabled={!end} onClick={() => jump(0)}>起点</button>
          <button className="btn sm" type="button" style={SMALL} disabled={!end}
            title={"预览当前遥控选择的机械臂 " + controlledArm}
            onClick={() => playing ? pausePlayback() : play(1)}>{playing ? "暂停预览" : "播放预览"}</button>
          <button className="btn sm" type="button" style={SMALL} disabled={!end} onClick={() => jump(end)}>终点</button>
        </span>
        <span className="mono">{(playhead ?? 0).toFixed(timePrecision)} / {end.toFixed(timePrecision)} 秒</span>
        {(planning || issue) && <span className="dual-track-project" title={issue}>{planning ? "编排中…" : issue}</span>}
        <span className="grow" />
        <button className="btn sm" type="button" style={SMALL} disabled={!canInsert}
          title="选中相邻两段轨迹中的前一段"
          onClick={() => { if (selectedEdge) insertBlankAfter(selectedEdge); }}>插入空白</button>
        <button className="btn sm" type="button" style={SMALL} disabled={alignOffset === null || alignOffset < 0 || alignOffset > 3600}
          title="选一个节点，再把播放头移到要对齐的位置"
          onClick={() => { if (alignOffset !== null) setTrackOffset(editing, Number(alignOffset.toFixed(3))); }}>
          对齐到播放头
        </button>
        {playhead !== null && <button className="btn sm ghost" type="button" style={SMALL}
          onClick={clearPlayback}>清除预览</button>}
        {split && chosen.length ? (
          <form className="row" onSubmit={(e) => {
            e.preventDefault();
            const seconds = Number(new FormData(e.currentTarget).get("seconds"));
            if (seconds > 0) evenSplit(chosen, seconds);
            setSplit(false);
          }}>
            <input className="num" style={{ width: 58, height: 23 }} type="number" min={0.1} step={0.1}
              name="seconds" aria-label="匀速分配总时长" placeholder="秒" autoFocus required
              onKeyDown={(e) => { if (e.key === "Escape") setSplit(false); }} />
            <button className="btn sm" style={SMALL} type="submit">分配</button>
          </form>
        ) : <button className="btn sm" type="button" style={SMALL} disabled={locked || !plan?.intervals?.length || !chosen.length}
          onClick={() => setSplit(true)}>匀速分配</button>}
        <div className="row dual-timeline-zoom" role="group" aria-label="缩放时间轴">
          <button className="btn sm" type="button" style={SMALL} aria-label="缩小时间轴" disabled={level === 0}
            onClick={() => changeZoom(level - 0.5)}>−</button>
          <input type="range" min={0} max={maxLevel} step={0.25} aria-label="时间轴缩放" value={level}
            onChange={(e) => changeZoom(+e.currentTarget.value)} />
          <button className="btn sm" type="button" style={SMALL} aria-label="放大时间轴" disabled={level === maxLevel}
            onClick={() => changeZoom(level + 0.5)}>＋</button>
          <button className="btn sm" type="button" style={SMALL} disabled={level === 0}
            onClick={() => changeZoom(0, 0, 0)}>全览</button>
        </div>
      </div>
      <div ref={scroller} className="dual-timeline-scroll" onScroll={(e) => setScrollLeft(e.currentTarget.scrollLeft)}>
        <div className="dual-timeline-grid" style={{ width: GUTTER + width, "--track-gutter": GUTTER + "px" } as React.CSSProperties}>
          <div className="dual-ruler-label">时间</div>
          <div ref={ruler} className="dual-ruler" role="slider" tabIndex={0} aria-label="时间轴播放头"
            aria-valuemin={0} aria-valuemax={end} aria-valuenow={Math.min(playhead ?? 0, end)}
            onKeyDown={(e) => {
              const t = playhead ?? 0;
              const next = { ArrowLeft: t - 0.1, ArrowRight: t + 0.1, Home: 0, End: end }[e.key];
              if (next !== undefined) { e.preventDefault(); seek(next); }
            }}
            onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); scrub(e.clientX); }}
            onPointerMove={(e) => { if (e.currentTarget.hasPointerCapture(e.pointerId)) scrub(e.clientX); }}>
            {Array.from({ length: Math.max(0, lastTick - firstTick + 1) }, (_, i) => (firstTick + i) * step).map((t) => (
              <span key={t} className="mono" style={{ left: t * pps }}>{Number(t.toFixed(3))}s</span>
            ))}
          </div>
          {rows.map((row) => <TrackRow key={row.arm} {...row} pps={pps} width={width}
            visibleFrom={scrollLeft} visibleTo={scrollLeft + viewportWidth} zoomTo={zoomTo} follow={followRun} />)}
          {playhead !== null && <i className="dual-playhead" style={{ left: GUTTER + Math.min(playhead, end) * pps }} />}
        </div>
      </div>
    </section>
  );
}
