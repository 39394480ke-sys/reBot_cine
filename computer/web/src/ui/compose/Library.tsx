// 工程库 window (user doc, 编排页): search by name, newest first; each row shows the name, when it
// was saved and whether it is synced to the Pi, with row opening and a menu for copy, rename and delete.
// Deleting asks first and needs the Pi (the Pi keeps the project library).

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Project } from "../../contracts";
import { copyProject, importTrack, isDirty, openProject, removeProject, renameProject, save, useCompose } from "../../logic/compose";
import { useStore } from "../../logic/store";
import { boardName } from "../../logic/board";

const close = () => useStore.getState().set({ overlay: null });

function when(iso: string): string {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function Row({ p, menuId, setMenuId }: { p: Project; menuId: string | null; setMenuId: (id: string | null) => void }) {
  const openId = useCompose((s) => s.project?.id);
  const unsynced = useStore((s) => s.unsynced.includes(p.id));
  const online = useStore((s) => s.conn === "online");
  const dual = useStore((s) => s.dualSim);
  const editing = useCompose((s) => s.editArm);
  const [renaming, setRenaming] = useState<string | null>(null);
  const isOpen = openId === p.id;
  const more = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState({ left: 0, top: 0 });
  const menuOpen = menuId === p.id;
  useEffect(() => {
    if (!menuOpen) return;
    const outside = (e: PointerEvent) => {
      if (!menu.current?.contains(e.target as Node) && !more.current?.contains(e.target as Node)) setMenuId(null);
    };
    const dismiss = () => setMenuId(null);
    document.addEventListener("pointerdown", outside);
    window.addEventListener("resize", dismiss);
    window.addEventListener("scroll", dismiss, true);
    return () => {
      document.removeEventListener("pointerdown", outside);
      window.removeEventListener("resize", dismiss);
      window.removeEventListener("scroll", dismiss, true);
    };
  }, [menuOpen, setMenuId]);

  const open = async () => {
    if (!isOpen && isDirty(useCompose.getState()) && !(await save())) return;
    if (!isOpen) openProject(p);
    close();
  };
  const rename = async () => {
    const n = renaming?.trim();
    setRenaming(null);
    if (n && n !== p.name) await renameProject(p, n);
  };
  const remove = async () => {
    if (confirm(`删除工程"${p.name}"？${boardName()}和本机上的都会删掉，不能恢复。`)) await removeProject(p.id);
  };

  return (
    <div className="row" role="button" tabIndex={0} onClick={open}
      onKeyDown={(e) => { if (e.key === "Enter" && e.target === e.currentTarget) { e.preventDefault(); open(); } }}
      style={{ cursor: "pointer", padding: "8px 10px", borderRadius: "var(--r-sm)", background: isOpen ? "var(--selected)" : "#202428" }}>
      <div className="col" style={{ flex: 1, minWidth: 0, gap: 2 }}>
        {renaming === null ? (
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {p.name}{isOpen && <span className="dim">（打开中）</span>}
          </span>
        ) : (
          <input className="txt" aria-label="新名字" autoFocus value={renaming} style={{ height: 28 }}
            onClick={(e) => e.stopPropagation()} onChange={(e) => setRenaming(e.target.value)} onBlur={rename}
            onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Enter") void rename(); if (e.key === "Escape") setRenaming(null); }} />
        )}
        <span className="mono" style={{ fontSize: "var(--fs-xs)", color: "var(--text-dim)" }}>
          {p.arm2 && <span>机械臂 1：{p.nodes?.length ?? 0} 节点 · 机械臂 2：{p.arm2.nodes?.length ?? 0} 节点 · </span>}
        {when(p.updated_at)} · <span style={{ color: unsynced ? "var(--warn)" : "var(--text-dim)" }}>{unsynced ? "未同步" : "已同步"}</span>
        </span>
      </div>
      <button ref={more} className="btn sm" type="button" aria-label="更多" aria-haspopup="menu" aria-expanded={menuOpen}
        onClick={(e) => {
          e.stopPropagation();
          const r = e.currentTarget.getBoundingClientRect();
          setPosition({ left: Math.max(8, Math.min(r.right - 148, window.innerWidth - 156)),
            top: Math.max(8, r.bottom + 124 <= window.innerHeight ? r.bottom + 4 : r.top - 124) });
          setMenuId(menuOpen ? null : p.id);
        }}>
        <svg width={16} height={16} viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
          <path d="M4 8a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0M9.5 8a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0M15 8a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0" />
        </svg>
      </button>
      {menuOpen && createPortal(
        <div ref={menu} role="menu" aria-label="工程操作" onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === "Escape") { setMenuId(null); more.current?.focus(); }
          }} style={{ position: "fixed", ...position, minWidth: 148, padding: 6, zIndex: 1000,
            display: "flex", flexDirection: "column", gap: 4, maxHeight: "calc(100vh - 16px)", overflowY: "auto",
            background: "var(--raised)", border: "1px solid var(--line-2)", borderRadius: "var(--r-card)", boxShadow: "var(--shadow)" }}>
          <button className="btn sm" role="menuitem" type="button" autoFocus
            onClick={() => { setMenuId(null); void copyProject(p); }}>复制</button>
          {dual && openId && !isOpen && <button className="btn sm" role="menuitem" type="button"
            onClick={() => { setMenuId(null); if (importTrack(p)) close(); }}>载入当前工程的机械臂 {editing}</button>}
          <button className="btn sm" role="menuitem" type="button"
            onClick={() => { setMenuId(null); setRenaming(p.name); }}>重命名</button>
          <button className="btn sm outline-danger" role="menuitem" type="button" disabled={!online} title={online ? "" : `要连着${boardName()}`}
            onClick={() => { setMenuId(null); void remove(); }}>删除</button>
        </div>, document.body,
      )}
    </div>
  );
}

export function Library() {
  const projects = useStore((s) => s.projects);
  const [q, setQ] = useState("");
  const [menuId, setMenuId] = useState<string | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { if (menuId) setMenuId(null); else close(); } };
    addEventListener("keydown", onKey);
    return () => removeEventListener("keydown", onKey);
  }, [menuId]);
  const shown = projects
    .filter((p) => p.name.toLowerCase().includes(q.trim().toLowerCase()))
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  return (
    <div className="backdrop" onClick={close}>
      <div className="dlg" style={{ width: 640, maxHeight: "80vh" }} onClick={(e) => e.stopPropagation()}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h4>工程库</h4>
          <button className="btn sm" type="button" onClick={close}>关闭</button>
        </div>
        <input className="txt" aria-label="搜索工程" placeholder="搜索工程" autoFocus value={q} onChange={(e) => setQ(e.target.value)} />
        <div style={{ flex: 1, minHeight: 0, overflow: "auto", display: "flex", flexDirection: "column", gap: 4 }}>
          {shown.length === 0 && <span className="dim" style={{ padding: 8 }}>{projects.length ? "没有名字里带这个的工程" : "还没有工程"}</span>}
          {shown.map((p) => <Row key={p.id} p={p} menuId={menuId} setMenuId={setMenuId} />)}
        </div>
      </div>
    </div>
  );
}
