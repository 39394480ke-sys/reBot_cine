// Lower half: project execution controls, then "找机位" or "编排".

import { isProjectLocked, useChat } from "../logic/chat";
import { TurntableBadge } from "./Turntable";
import { useState } from "react";
import { TeleopArea } from "./Teleop";
import { useGates } from "./useGates";
import { Inspector } from "./compose/Inspector";
import { ComposeArea, ProjectBar, useAutosave } from "./compose/ComposeArea";
import { totalTime, trackOf, useCompose, validPlan } from "../logic/compose";
import { run } from "../logic/link";
import { deleteKeypose, renameKeypose } from "../logic/local";
import { useStore } from "../logic/store";
import { boardName } from "../logic/board";
import { abortTogether, pauseTogether, resumeTogether, startTogether, useTogether } from "../logic/together";

function nodeName(id: string) {
  const p = useCompose.getState().project;
  return (p ? trackOf(p).nodes ?? [] : []).find((n) => n.id === id)?.name ?? id;
}

// Execution of the project open on the "编排" tab: its plan is uploaded to the Pi and run there.
// Uploading needs the project's camera to be the one mounted (user doc, 执行控制).
function ExecBar({ compact = false }: { compact?: boolean }) {
  const g = useGates();
  const t = useStore((s) => s.status?.traj_time ?? null);
  const piTraj = useStore((s) => s.status?.traj_id ?? null);
  const mounted = useStore((s) => s.status?.camera.name ?? null);
  const showToast = useStore((s) => s.showToast);
  const arm = useStore((s) => s.arm);
  const armName = useStore((s) => s.arms.find((a) => a.id === s.arm)?.name ?? "");
  const project = useCompose((s) => s.project);
  const track = project?.tracks[arm]; // the shown arm runs its own track
  const plan = useCompose((s) => s.plan);
  const planning = useCompose((s) => s.planning || s.planRev !== s.rev);
  const valid = useCompose((s) => validPlan(s));
  const traj = valid?.trajectory ?? null; // only the plan of the current project version
  const total = totalTime(valid);
  const uploaded = !!traj && piTraj === traj.id;
  const mismatch = !!track && !!mounted && track.camera.name !== mounted;
  const twoArms = useStore((s) => s.arms.length >= 2);
  const together = useTogether((s) => s.active);
  const busy = useTogether((s) => s.busy);
  // in a synced run the buttons act on both arms (dual-arm design, 六之三)
  const states = useStore((s) => s.arms.map((a) => s.armBrief[a.id]?.state ?? null).join());
  const any = (x: string) => states.split(",").includes(x);
  const canPause = together ? any("RUNNING") : g.pause;
  const canResume = together ? any("PAUSED") && !busy : g.resume;
  const canAbort = together ? any("PAUSED") || (any("HOLD") && !any("RUNNING")) : g.abort;
  const allHold = states.split(",").every((x) => x === "HOLD");

  // checked again at the click: the project may have changed since the button was drawn
  const upload = async () => {
    const t = validPlan()?.trajectory;
    if (!t) return showToast("工程改过了，等编排完再下发");
    const r = await run("upload", t as unknown as Record<string, unknown>);
    if (r.ok) showToast(r.message || "已下发", false);
  };
  const start = async () => {
    const t = validPlan()?.trajectory;
    if (!t || useStore.getState().status?.traj_id !== t.id) return showToast(`${boardName()}上的轨迹不是当前工程这一版，先下发`);
    const r = await run("start");
    if (r.ok && r.message) showToast(r.message, false);
  };

  let info = ""; // only a problem, or "已下发"; the buttons show the rest
  let infoColor = "var(--text-dim)";
  if (project && !track) info = `这个工程没有 ${armName} 臂的轨`;
  else if (project && planning) info = "编排中…";
  else if (project && plan && !plan.ok) {
    info = plan.issues?.[0]?.message ?? "编排没通过";
    infoColor = "var(--danger)";
  } else if (project && mismatch) {
    info = `工程用的相机是 ${track!.camera.name}，当前挂载的是 ${mounted}`;
    infoColor = "var(--warn)";
  } else if (project && traj && uploaded) info = "已下发";

  let where = "";
  if (traj && t !== null && uploaded) {
    const i = Math.round(t / traj.dt);
    const sec = (traj.sections ?? []).find((x) => i >= x.start_index && i <= x.end_index);
    if (sec) where = sec.kind === "dwell" ? `停在 ${nodeName(sec.start_node)}` : `${nodeName(sec.start_node)} → ${nodeName(sec.end_node)}`;
  }

  return (
    <div className="execution-bar">
      {!compact && <>
        <span style={{ maxWidth: 160, fontSize: "var(--fs-sm)", color: infoColor, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
          title={info}>{info}</span>
        <button className="btn" type="button" disabled={!g.upload || !traj || mismatch} onClick={upload}>下发轨迹</button>
        <button className="btn primary" type="button" disabled={!g.start || !uploaded || together} onClick={start}>开始</button>
        {twoArms && <button className="btn primary" type="button" disabled={!allHold || together || busy} onClick={startTogether}
          title="两台都下发了当前版本、都在起点保持、本页面持有两台的控制权时可点">两台同时开始</button>}
      </>}
      <button type="button" disabled={!canPause} onClick={() => (together ? pauseTogether() : run("pause"))} style={{
        width: 120, height: 40, borderRadius: 7, border: 0, fontSize: "var(--fs-lg)", fontWeight: 700, letterSpacing: ".12em",
        background: canPause ? "var(--warn)" : "var(--hover)", color: canPause ? "var(--warn-ink)" : "var(--text-off)",
        cursor: canPause ? "pointer" : "not-allowed",
      }}>{together ? "两台暂停" : "暂停"}</button>
      <button className="btn" type="button" disabled={!canResume} onClick={() => (together ? resumeTogether() : run("resume"))}>{together ? "两台继续" : "继续"}</button>
      <button className="btn outline-danger" type="button" disabled={!canAbort} onClick={() => (together ? abortTogether() : run("abort"))}>{together ? "两台中止" : "中止"}</button>
      <span className="mono" style={{ minWidth: 30, fontSize: "var(--fs-sm)", color: "var(--text-dim)" }}>
        {t === null ? "—" : `${t.toFixed(1)}${total !== null && uploaded ? ` / ${total.toFixed(1)}` : ""} s ${where}`}
      </span>
    </div>
  );
}

function KeyPoses({ heading = true }: { heading?: boolean }) {
  const g = useGates();
  const poses = useStore((s) => s.keyposes);
  const set = useStore((s) => s.set);
  const tab = useStore((s) => s.tab);
  const ghost = useCompose((s) => s.ghostKey);
  const online = useStore((s) => s.conn === "online");
  const [renaming, setRenaming] = useState<string | null>(null);
  const selected = poses.find((p) => p.id === ghost);
  const stopping = g.mine && g.state === "MOVING_TO_POSE";
  const gotoHint = !g.online ? `要连着${boardName()}` : !g.mine ? "要先获取控制权"
    : !g.gotoKeypose ? "保持状态下才能前往" : "";
  const rename = async () => {
    const n = renaming?.trim();
    setRenaming(null);
    if (selected && n && n !== selected.name) await renameKeypose(selected, n);
  };
  const remove = async () => {
    if (!selected) return;
    if (!confirm(`删除关键姿态"${selected.name}"？\n用过它的工程不受影响：节点里存的是当时的关节角和位姿。`)) return;
    if (await deleteKeypose(selected.id)) useCompose.setState({ ghostQ: null, ghostKey: null });
  };
  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", gap: 10, minHeight: 0 }}>
      {heading && <b>关键姿态</b>}
      <button className="btn primary" type="button" style={{ height: 36 }} disabled={!g.saveKeypose} title={g.saveKeypose ? undefined : "保持或手推时可存"} onClick={() => set({ overlay: "save" })}>
        存为关键姿态
      </button>
      <div style={{ flex: 1, minHeight: 0, overflow: "auto", display: "flex", flexDirection: "column", gap: 4 }}>
        {poses.length === 0 && <span className="dim" style={{ fontSize: "var(--fs-sm)" }}>还没有关键姿态</span>}
        {poses.map((p, i) => (
          <div key={p.id} draggable={tab === "compose"} title={tab === "compose" ? "拖进画布变成节点；点一下在三维里显示影子" : "点一下在三维里显示影子"}
            onDragStart={(e) => e.dataTransfer.setData("text/keypose-id", p.id)}
            onClick={() => useCompose.setState({ ghostQ: ghost === p.id ? null : [...p.q], ghostKey: ghost === p.id ? null : p.id, playhead: null })}
            style={{ height: 36, flex: "none", display: "flex", alignItems: "center", gap: 10, padding: "0 10px", borderRadius: "var(--r-sm)",
              background: ghost === p.id ? "var(--selected)" : "#202428", cursor: tab === "compose" ? "grab" : "pointer" }}>
            <span className="mono" style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)" }}>{String(i + 1).padStart(2, "0")}</span>
            {renaming !== null && ghost === p.id ? (
              <input className="txt" aria-label="关键姿态新名字" autoFocus value={renaming} style={{ height: 26, flex: 1, minWidth: 0 }}
                onClick={(e) => e.stopPropagation()} onChange={(e) => setRenaming(e.target.value)} onBlur={rename}
                onKeyDown={(e) => { if (e.key === "Enter") void rename(); if (e.key === "Escape") setRenaming(null); }} />
            ) : (
              <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{p.name}</span>
            )}
          </div>
        ))}
      </div>
      {(selected || stopping) && <button className={`btn ${stopping ? "warn" : "primary"}`} type="button"
        style={{ height: 36, width: "100%" }} disabled={!stopping && !g.gotoKeypose}
        title={stopping ? "" : gotoHint}
        onClick={() => stopping ? run("pause") : selected && run("move_to_keypose", { id: selected.id })}>
        {stopping ? "停止" : "前往"}
      </button>}
      {selected && (
        <div className="row" style={{ gap: 6 }}>
          <button className="btn sm" type="button" style={{ flex: 1 }} disabled={!online} title={online ? "" : `要连着${boardName()}`}
            onClick={() => setRenaming(selected.name)}>重命名</button>
          <button className="btn sm outline-danger" type="button" style={{ flex: 1 }} disabled={!online} title={online ? "" : `要连着${boardName()}`}
            onClick={remove}>删除</button>
        </div>
      )}
    </div>
  );
}

export function Lower() {
  useAutosave();
  const projectId = useCompose(s => s.project?.id);
  const locked = useChat(() => isProjectLocked(projectId));
  const tab = useStore((s) => s.tab);
  const state = useStore((s) => s.status?.state);
  const executing = state === "RUNNING" || state === "PAUSED";
  return (
    <div style={{ flex: 1, minHeight: 0, display: "flex", flexDirection: "column" }}>
      {tab === "compose" ? <ProjectBar execution={<><ExecBar /><TurntableBadge /></>} /> : executing && (
        <div className="find-execution"><ExecBar compact /></div>
      )}
      <div style={{ position: "relative", flex: 1, minHeight: 0, overflow: tab === "find" ? "auto" : "hidden", display: "flex", flexWrap: tab === "find" ? "wrap" : "nowrap", gap: 12, padding: 12 }}>
        <div inert={tab === "compose" && locked} style={{ display: "contents" }}>
          {tab === "find" ? <TeleopArea /> : <ComposeArea />}
          <Inspector keyposes={<KeyPoses heading={tab === "find"} />} />
        </div>
        {tab === "compose" && locked && <div title="AI 正在修改" aria-label="AI 正在修改" style={{ position: "absolute", inset: 0, zIndex: 25, cursor: "not-allowed" }} />}
      </div>
    </div>
  );
}
