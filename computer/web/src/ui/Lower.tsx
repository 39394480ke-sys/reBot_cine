// Project execution, the editing workspace, and camera-position controls.

import { isProjectLocked, useChat } from "../logic/chat";
import { useEffect, useRef, useState } from "react";
import { TeleopArea } from "./Teleop";
import { useGates } from "./useGates";
import { Inspector, type LibraryTab } from "./compose/Inspector";
import { DualTimeline } from "./compose/DualTimeline";
import { ComposeArea, ProjectBar, useAutosave } from "./compose/ComposeArea";
import { matchingTrackUpload, rememberTrackUpload, select, totalTime, useCompose, validPlan } from "../logic/compose";
import { currentLink, run, statusAge } from "../logic/link";
import { CameraLevelButton } from "./CameraLevelButton";
import { checkPoseClearance, deleteKeypose, renameKeypose } from "../logic/local";
import { useStore, ZERO_INPUT } from "../logic/store";
import { boardName } from "../logic/board";
import type { DeviceStatus } from "../logic/deviceProtocol";
import { armHasCamera } from "../logic/tableScene";
import { gripperKeys, rememberGripperTrack } from "../logic/gripper";
import { useGrippers } from "../logic/gripperData";
import { abortTogether, pauseTogether, resumeTogether, startTogether, togetherBlocker, useTogether } from "../logic/together";

function nodeName(id: string) {
  return useCompose.getState().project?.nodes?.find((n) => n.id === id)?.name ?? id;
}

// The open project's plan is uploaded to the Pi and run there.
// Uploading needs the project's camera to be the one mounted (user doc, 执行控制).
function ExecBar() {
  const g = useGates();
  const editArm = useCompose((s) => s.editArm);
  const sameArm = useStore((s) => !s.dualSim || s.arm === editArm);
  const t = useStore((s) => s.status?.traj_time ?? null);
  const piTraj = useStore((s) => s.status?.traj_id ?? null);
  const mounted = useStore((s) => s.status?.camera.name ?? null);
  const showToast = useStore((s) => s.showToast);
  const project = useCompose((s) => s.project);
  const plan = useCompose((s) => s.plan);
  const planning = useCompose((s) => s.planning || s.planRev !== s.rev);
  const valid = useCompose((s) => validPlan(s));
  const traj = valid?.trajectory ?? null; // only the plan of the current project version
  const total = totalTime(valid);
  const stopMove = g.state === "MOVING_TO_POSE" && !!g.stop;
  const arm = useStore((s) => s.arm);
  const dual = useStore((s) => s.dualSim);
  const pairStatus = useStore((s) => s.armStatuses);
  const uploadedTracks = useCompose((s) => s.uploadedTracks);
  const phase = useTogether((s) => s.phase);
  const together = phase !== "idle";
  const pairBlock = dual ? togetherBlocker() : "";
  const pairRunning = phase === "running";
  const pairPaused = phase === "paused";
  const uploadedId = useGrippers(() => matchingTrackUpload(project, uploadedTracks[arm], arm));
  const uploaded = sameArm && !!traj && !!uploadedId && piTraj === uploadedId;
  const dualSimRun = dual && pairStatus[1]?.is_sim === true && pairStatus[2]?.is_sim === true;
  const mismatch = !!project && !!mounted && project.camera.name !== mounted;

  // checked again at the click: the project may have changed since the button was drawn
  const upload = async () => {
    const { arm, dualSim } = useStore.getState();
    const editor = useCompose.getState();
    if (!editor.project || (dualSim && arm !== editor.editArm)) return;
    const result = validPlan(editor);
    const t = result?.trajectory;
    if (!t || !result) return showToast("工程改过了，等编排完再下发");
    const keys = gripperKeys(editor.project, arm, result);
    const status = useStore.getState().armStatuses[arm] as DeviceStatus | null;
    const payload = status?.gripper_available && keys.length ? { ...t, gripper: keys } : { ...t };
    const r = await run("upload", payload);
    if (r.ok) {
      rememberTrackUpload(arm, editor.project, t.id, t.q[0]);
      rememberGripperTrack(arm, t, keys);
      showToast(r.message || "已下发", false);
    }
  };
  const start = async () => {
    if (!sameArm) return;
    const editor = useCompose.getState();
    const state = useStore.getState();
    const id = matchingTrackUpload(editor.project, editor.uploadedTracks[state.arm], state.arm);
    if (!validPlan(editor)?.trajectory || !id || state.status?.traj_id !== id) return showToast(`${boardName()}上的轨迹不是当前工程这一版，先下发`);
    const r = await run("start");
    if (r.ok && r.message) showToast(r.message, false);
  };

  let info = ""; // only a problem, or "已下发"; the buttons show the rest
  let infoColor = "var(--text-dim)";
  if (phase === "starting") info = "正在启动两台机械臂…";
  else if (phase === "paused") info = "双臂联动已暂停";
  else if (project && !sameArm) info = "下发前，在三维视图选择机械臂 " + editArm;
  else if (project && planning) info = "编排中…";
  else if (project && plan && !plan.ok) {
    info = plan.issues?.[0]?.message ?? "编排没通过";
    infoColor = "var(--danger)";
  } else if (project && mismatch) {
    info = `工程用的相机是 ${project.camera.name}，当前挂载的是 ${mounted}`;
    infoColor = "var(--warn)";
  } else if (project && traj && uploaded) info = "已下发";

  let where = "";
  if (traj && t !== null && uploaded) {
    const i = Math.round(t / traj.dt);
    const sec = (traj.sections ?? []).find((x) => i >= x.start_index && i <= x.end_index);
    if (sec?.kind === "dwell" && sec.start_node !== sec.end_node) where = "空白 · 停在 " + nodeName(sec.start_node);
    else if (sec) where = sec.kind === "dwell" ? `停在 ${nodeName(sec.start_node)}` : `${nodeName(sec.start_node)} → ${nodeName(sec.end_node)}`;
  }

  return (
    <div className="card execution-bar" role="group" aria-label="轨迹执行">
      <div className="execution-actions">
        <button className="btn sm" type="button" disabled={together || !sameArm || !g.upload || !traj || mismatch} onClick={upload}>下发轨迹</button>
        <button className="btn sm primary" type="button" disabled={together || !g.start || !uploaded} onClick={start}>开始</button>
        {dual && <button className="btn sm" type="button" disabled={together || !!pairBlock}
          title={pairBlock || (dualSimRun ? "本机双仿真并行启动" : "两台对时后同时开始")}
          onClick={() => void startTogether()}>两台同时开始</button>}
        <button className={`btn sm${g.pause || stopMove ? " warn" : ""}`} type="button"
          disabled={together ? !pairRunning : !g.pause && !stopMove} onClick={() => together ? void pauseTogether() : void run("pause")}>
          {together ? "两台暂停" : stopMove ? "停止移动" : "暂停"}</button>
        <button className="btn sm" type="button" disabled={together ? !pairPaused : !g.resume}
          onClick={() => together ? void resumeTogether() : void run("resume")}>{together ? "两台继续" : "继续"}</button>
        <button className="btn sm outline-danger" type="button" disabled={together ? !pairPaused : !g.abort}
          onClick={() => together ? void abortTogether() : void run("abort")}>{together ? "两台中止" : "中止"}</button>
      </div>
      {(info || t !== null) && (
        <div className="execution-status">
          {info && <span className="execution-info" style={{ color: infoColor }} title={info}>{info}</span>}
          {t !== null && <span className="mono">
            {`${t.toFixed(1)}${total !== null && uploaded ? ` / ${total.toFixed(1)}` : ""} s ${where}`}
          </span>}
        </div>
      )}
    </div>
  );
}

function KeyPoses() {
  const g = useGates();
  const editArm = useCompose((s) => s.editArm);
  const sameArm = useStore((s) => !s.dualSim || s.arm === editArm);
  const poses = useStore((s) => s.keyposes);
  const set = useStore((s) => s.set);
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
    if (!confirm(`删除常用节点「${selected.name}」？\n工程中已使用的节点保留当时的关节角和位姿。`)) return;
    if (await deleteKeypose(selected.id)) useCompose.setState({ ghostQ: null, ghostKey: null });
  };
  if (!sameArm) return <span className="dim">在三维视图选择机械臂 {editArm} 后，可使用这台的常用节点。</span>;
  return (
    <div style={{ flex: 1, display: "flex", flexDirection: "column", gap: 10, minHeight: 0 }}>
      <button className="btn primary" type="button" style={{ height: 36 }} disabled={!g.saveKeypose} title={g.saveKeypose ? undefined : "保持或手推时可存"} onClick={() => set({ overlay: "save" })}>
        存为常用节点
      </button>
      <div style={{ flex: 1, minHeight: 0, overflow: "auto", display: "flex", flexDirection: "column", gap: 4 }}>
        {poses.length === 0 && <span className="dim" style={{ fontSize: "var(--fs-sm)" }}>还没有常用节点</span>}
        {poses.map((p, i) => (
          <div key={p.id} draggable title="拖进画布变成节点；点一下在三维里显示影子"
            onDragStart={(e) => e.dataTransfer.setData("text/keypose-id", p.id)}
            onClick={() => useCompose.setState({ ghostQ: ghost === p.id ? null : [...p.q], ghostKey: ghost === p.id ? null : p.id, playhead: null })}
            style={{ height: 36, flex: "none", display: "flex", alignItems: "center", gap: 10, padding: "0 10px", borderRadius: "var(--r-sm)",
              background: ghost === p.id ? "var(--selected)" : "#202428", cursor: "grab" }}>
            <span className="mono" style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)" }}>{String(i + 1).padStart(2, "0")}</span>
            {renaming !== null && ghost === p.id ? (
              <input className="txt" aria-label="常用节点新名字" autoFocus value={renaming} style={{ height: 26, flex: 1, minWidth: 0 }}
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

function PoseClearance({ name }: { name: string }) {
  const online = useStore((s) => s.conn === "online" && s.status?.state !== "DISCONNECTED");
  const [result, setResult] = useState<{ warning: string } | "waiting" | "clear" | "unavailable">("waiting");
  useEffect(() => {
    if (!online) return;
    let stopped = false, timer: number | undefined, pending: AbortController | undefined;
    const sample = async () => {
      const { status } = useStore.getState();
      const link = currentLink();
      let delay = 200;
      if (document.hidden || !status || !link || statusAge() > 500) {
        setResult("waiting");
      } else {
        const request = new AbortController();
        const started = performance.now();
        pending = request;
        const timeout = window.setTimeout(() => request.abort(), 1500);
        try {
          const issue = await checkPoseClearance(status.q, request.signal);
          if (!stopped) {
            if (link !== currentLink() || statusAge() > 500) setResult("waiting");
            else if (performance.now() - started > 500) setResult("unavailable");
            else setResult((old) => {
              if (!issue) return "clear";
              return typeof old === "object" && old.warning === issue.message ? old : { warning: issue.message };
            });
          }
        } catch {
          if (!stopped) setResult("unavailable");
          delay = 1000;
        } finally {
          window.clearTimeout(timeout);
          pending = undefined;
        }
      }
      if (!stopped) timer = window.setTimeout(() => void sample(), delay);
    };
    void sample();
    return () => { stopped = true; window.clearTimeout(timer); pending?.abort(); };
  }, [online]);

  const warning = online && typeof result === "object" ? result.warning : null;
  const text = !online ? "等待机械臂连接" : result === "unavailable" ? "间距检查暂不可用"
    : result === "waiting" ? "等待当前姿态" : "正在检查当前姿态的部件间距";
  return (
    <div className="row" style={{ flex: "none", flexWrap: "wrap", gap: "2px 8px", color: warning ? "var(--danger)" : "var(--text-dim)" }}>
      <b>调整机位 · {name}</b>
      {warning ? <span role="alert">间距不足：{warning}</span> : <span>{text}</span>}
    </div>
  );
}

const REMOTE_COLLAPSED_KEY = "rebot-cine.remote-collapsed";

export function Lower() {
  useAutosave();
  const [remoteCollapsed, setRemoteCollapsed] = useState(() => {
    try { return localStorage.getItem(REMOTE_COLLAPSED_KEY) === "true"; }
    catch { return false; }
  });
  const toggleButton = useRef<HTMLButtonElement>(null);
  const restoreFocus = useRef(false);
  useEffect(() => {
    if (!restoreFocus.current) return;
    restoreFocus.current = false;
    toggleButton.current?.focus({ preventScroll: true });
  }, [remoteCollapsed]);

  const toggleRemote = () => {
    const collapsed = !remoteCollapsed;
    if (collapsed) {
      const state = useStore.getState();
      if (state.source === "screen" || state.screenHeld) {
        state.set({ source: null, screenHeld: null, input: ZERO_INPUT });
      }
    }
    try { localStorage.setItem(REMOTE_COLLAPSED_KEY, String(collapsed)); }
    catch { /* browser storage is optional */ }
    restoreFocus.current = true;
    setRemoteCollapsed(collapsed);
  };

  const remoteToggle = (
    <button ref={toggleButton} className="btn sm" type="button" aria-controls="workbench-remote-panel"
      aria-expanded={!remoteCollapsed} onClick={toggleRemote}>
      {remoteCollapsed ? "展开遥控区" : "收起遥控区"}
    </button>
  );

  const [libraryTab, setLibraryTab] = useState<LibraryTab | null>(null);
  useEffect(() => useCompose.subscribe((current, previous) => {
    if ((current.selection || current.multi.length) &&
      (current.selection !== previous.selection || current.multi !== previous.multi)) {
      setLibraryTab(null);
    }
  }), []);

  const openLibrary = (tab: LibraryTab) => {
    select([]);
    setLibraryTab(tab);
  };
  const dual = useStore((s) => s.dualSim);
  const arm = useStore((s) => s.arm);
  const editArm = useCompose((s) => s.editArm);
  const projectId = useCompose(s => s.project?.id);
  const locked = useChat(() => isProjectLocked(projectId));
  const node = useCompose((s) => {
    const selection = s.selection;
    return selection?.kind === "node" ? s.project?.nodes?.find((n) => n.id === selection.id) : undefined;
  });
  return (
    <div className={remoteCollapsed ? "workbench workbench--remote-collapsed" : "workbench"}>
      <section className={"workbench-panel" + (dual ? " dual-workspace" : "")} aria-labelledby="workspace-title">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 id="workspace-title">工作区</h2>
          {remoteCollapsed && remoteToggle}
        </div>
        <ProjectBar nodeLibraryOpen={libraryTab !== null}
          toggleNodeLibrary={() => libraryTab ? setLibraryTab(null) : openLibrary("keyposes")} />
        <div className="workbench-editor">
          <div inert={locked} style={{ display: "contents" }}>
            <ComposeArea />
            <Inspector keyposes={<KeyPoses />} libraryTab={libraryTab} onLibraryTab={openLibrary}
              onCloseLibrary={() => setLibraryTab(null)} />
          </div>
          {locked && <div title="AI 正在修改" aria-label="AI 正在修改" style={{ position: "absolute", inset: 0, zIndex: 25, cursor: "not-allowed" }} />}
        </div>
        {dual && <DualTimeline />}
      </section>
      <section id="workbench-remote-panel" className="workbench-panel" aria-labelledby="remote-title"
        hidden={remoteCollapsed} data-teleop-keyboard tabIndex={0}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 id="remote-title">遥控区</h2>
          <div className="row">
            {armHasCamera(dual, arm) && (
              <div className="row" role="group" aria-label="相机回正操作">
                <CameraLevelButton />
                <CameraLevelButton rollOnly />
              </div>
            )}
            {!remoteCollapsed && remoteToggle}
          </div>
        </div>
        <ExecBar />
        {!remoteCollapsed && node && (!dual || arm === editArm) && <PoseClearance key={node.id} name={node.name} />}
        <div className="workbench-remote"><TeleopArea /></div>
      </section>
    </div>
  );
}
