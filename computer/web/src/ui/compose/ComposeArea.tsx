// The project toolbar spans the canvas and inspector; the canvas keeps its timeline.

import { ReactFlowProvider } from "@xyflow/react";
import { useEffect, useRef, useState } from "react";
import {
  edit, exportProject, importProject, isDirty, newProject, redo, removeSelected, save, saveAs, startAutosave, undo, useCompose,
} from "../../logic/compose";
import { isProjectLocked, useChat } from "../../logic/chat";
import { startEvents } from "../../logic/events";
import { syncProjects } from "../../logic/local";
import { useStore } from "../../logic/store";
import { Canvas, acceptsComposeShortcut } from "./Canvas";
import { Menu } from "../Menu";
import { Timeline } from "./Timeline";
import { boardName } from "../../logic/board";
import { armHasCamera } from "../../logic/tableScene";


/** ⌘Z / Ctrl+Z undo, with Shift redo; Delete or Backspace removes the selection. */
function useComposeKeys() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!acceptsComposeShortcut(e)) return;
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) redo();
        else undo();
      } else if (mod && e.key.toLowerCase() === "s") {
        e.preventDefault();
        void save();
      } else if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        removeSelected();
      }
    };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, []);
}

export function useAutosave() {
  useEffect(startAutosave, []);
  useEffect(startEvents, []);
}

export function ProjectBar({ nodeLibraryOpen, toggleNodeLibrary }: { nodeLibraryOpen: boolean; toggleNodeLibrary: () => void }) {
  const project = useCompose((s) => s.project);
  const locked = useChat(() => isProjectLocked(project?.id));
  const canUndo = useCompose((s) => s.past.length > 0);
  const canRedo = useCompose((s) => s.future.length > 0);
  const cameras = useStore((s) => s.cameras);
  const unsynced = useStore((s) => s.unsynced);
  const online = useStore((s) => s.conn === "online");
  const set = useStore((s) => s.set);
  const dual = useStore((s) => s.dualSim);
  const arm = useCompose((s) => s.editArm);
  const [name, setName] = useState(project?.name ?? "");
  const [syncing, setSyncing] = useState(false);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const file = useRef<HTMLInputElement>(null);
  useEffect(() => setName(project?.name ?? ""), [project?.name]);

  const camName = project?.camera.name;
  const state = !project ? "" : unsynced.includes(project.id) ? `未同步到${boardName()}` : "已保存";
  const sync = async () => {
    if (isDirty(useCompose.getState()) && !(await save())) return;
    setSyncing(true);
    await syncProjects();
    setSyncing(false);
  };

  return (
    <div className="card project-bar">
      <div className="project-controls">
        {dual && <b className="lbl">编排 · 机械臂 {arm}</b>}
        <button className="btn sm" type="button" onClick={() => set({ overlay: "library" })}>工程库</button>
        <button className={"btn sm" + (nodeLibraryOpen ? " on" : "")} type="button" disabled={locked}
          aria-expanded={nodeLibraryOpen} aria-controls={nodeLibraryOpen ? "node-library" : undefined}
          onClick={toggleNodeLibrary}>节点库</button>
        <input ref={file} type="file" accept=".json,application/json" hidden onChange={async (e) => {
          const f = e.target.files?.[0];
          e.target.value = "";
          if (f) await importProject(await f.text());
        }} />
        {project && (
          <>
            <input className="txt project-name" aria-label="工程名" disabled={locked} title={locked ? "AI 正在修改" : undefined} value={name}
              onChange={(e) => setName(e.target.value)}
              onBlur={() => name.trim() && name !== project.name && edit((d) => { d.name = name.trim(); })}
              onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()} />
          </>
        )}
        <button className="btn sm" type="button" aria-label="工程菜单" onClick={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          setMenu({ x: r.left, y: r.bottom + 4 });
        }}>
          <svg width={16} height={16} viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
            <circle cx={3} cy={8} r={1.4} /><circle cx={8} cy={8} r={1.4} /><circle cx={13} cy={8} r={1.4} />
          </svg>
        </button>
        {menu && <Menu {...menu} label="工程菜单" onClose={() => setMenu(null)} items={[
          { label: "新建", onClick: () => {
            void newProject();
          } },
          { label: "导入", onClick: () => file.current?.click() },
          { label: "另存为", disabled: !project, onClick: () => {
            if (!project) return;
            const n = prompt("另存为", `${project.name} 副本`);
            if (n?.trim()) void saveAs(n.trim());
          } },
          { label: "导出", disabled: !project, onClick: exportProject },
        ]} />}
        {project && armHasCamera(dual, arm) && (
          <>
            <span className="lbl">相机</span>
            <select aria-label="工程用的相机" disabled={locked} title={locked ? "AI 正在修改" : undefined} value={camName}
              onChange={(e) => {
                const c = cameras.find((x) => x.name === e.target.value);
                if (c) edit((d) => { d.camera = { name: c.name, version: c.version }; });
              }} style={{ height: 30 }}>
              {!cameras.some((c) => c.name === camName) && <option value={camName}>{camName}（缓存里没有）</option>}
              {cameras.map((c) => <option key={c.name} value={c.name}>{c.name === "none" ? "无相机" : c.name}</option>)}
            </select>
          </>
        )}
      </div>
      {project && (
        <div className="project-save-controls">
          <button className="btn sm ghost" type="button" disabled={locked || !canUndo} aria-label="撤销" title="撤销 ⌘Z" onClick={undo}>
            <svg width={16} height={16} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M6 2 2 6l4 4M2 6h7a4 4 0 0 1 0 8" />
            </svg>
          </button>
          <button className="btn sm ghost" type="button" disabled={locked || !canRedo} aria-label="重做" title="重做 ⇧⌘Z" onClick={redo}>
            <svg width={16} height={16} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M6 2 2 6l4 4M2 6h7a4 4 0 0 1 0 8" transform="translate(16 0) scale(-1 1)" />
            </svg>
          </button>
          <span className="lbl" style={{ color: state === "已保存" ? "var(--text-dim)" : "var(--warn)" }}>{state}</span>
          <button className="btn sm" type="button" disabled={!online || syncing} title={online ? `和${boardName()}对一次，较晚保存的那份留下` : `要连着${boardName()}才能和${boardName()}对一次，较晚保存的那份留下`}
            onClick={sync}>{syncing ? "同步中…" : "同步工程"}</button>
        </div>
      )}
    </div>
  );
}

export function ComposeArea() {
  useComposeKeys();
  const dual = useStore((s) => s.dualSim);
  return (
    <div className="card" style={{ flex: "1 1 560px", minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column", overflow: "hidden" }}>
      <div style={{ flex: 1, minHeight: 90, display: "flex" }}>
        <ReactFlowProvider>
          <Canvas />
        </ReactFlowProvider>
      </div>
      {!dual && <Timeline />}
    </div>
  );
}
