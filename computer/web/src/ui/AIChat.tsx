import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { activeTurn, clearChat, openPlanningDraft, sendChat, stopChat, toggleChat, useChat } from "../logic/chat";
import { useCompose } from "../logic/compose";
import { ProposalCard } from "./ProposalCard";
import { Menu } from "./Menu";
import "../theme/chat.css";

export function AIStar() {
  return <svg width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
    <path d="m9 4 2.2 5.3L16 12l-4.8 2.2L9 20l-2.2-5.8L2 12l4.8-2.7L9 4Zm7-4 1.1 2.9L20 4l-2.9 1.1L16 8l-1.1-2.9L12 4l2.9-1.1L16 0ZM3 1l.8 1.7L5.5 3.5l-1.7.8L3 6l-.8-1.7L.5 3.5l1.7-.8L3 1Z" fill="currentColor" />
  </svg>;
}

export function AIChatButton() {
  const open = useChat(s => s.open);
  return <button className="btn ai-trigger" type="button" aria-expanded={open}
    aria-controls="ai-chat" aria-label="AI 助手" onClick={toggleChat}><AIStar />AI</button>;
}

export function AIChat() {
  const { history, pending, open, full, draft, sending, ready, mode } = useChat();
  const active = !!activeTurn();
  const projectName = useCompose(st => st.project?.name);
  const editArm = useCompose(st => st.editArm);
  const context = projectName ? `工作区 · ${projectName}` : "工作区";
  useLayoutEffect(() => {
    if (input.current) { input.current.style.height = "auto"; input.current.style.height = `${Math.min(input.current.scrollHeight, 120)}px`; }
  }, [draft, open]);
  const stream = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  useEffect(() => { if (open) input.current?.focus(); }, [open]);
  useEffect(() => { if (open && stream.current) stream.current.scrollTop = stream.current.scrollHeight; }, [open, history, pending]);
  useEffect(() => { if (!open) setMenu(null); }, [open]);
  if (!open) return null;
  return createPortal(
    <section id="ai-chat" role="dialog" aria-label="AI 助手" className={`ai-chat ${full ? "ai-full" : ""}`}
      onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); toggleChat(); } }}>
      <header className="ai-chat-head">
        <AIStar /><h3>AI 助手</h3><span className="ai-context" title={context}>{context}</span><span className="grow" />
        <button className="ai-icon-button" type="button" title={full ? "还原" : "全屏"} aria-label={full ? "还原" : "全屏"}
          onClick={() => useChat.setState({ full: !full })}>
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true">
            {full ? <path d="M6 1v5H1m9-5v5h5M1 10h5v5m4 0v-5h5" /> : <path d="M1 6V1h5m4 0h5v5M1 10v5h5m4 0h5v-5" />}
          </svg>
        </button>
        <button className="ai-icon-button" type="button" title="关闭" aria-label="关闭 AI 助手" onClick={toggleChat}><svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="m4 4 12 12M16 4 4 16" /></svg></button>
      </header>
      <div className="row ai-modes">
        <div className="seg" role="group" aria-label="AI 模式">
          <button type="button" className={mode === "direct" ? "on" : ""} aria-pressed={mode === "direct"}
            disabled={active || sending} onClick={() => useChat.setState({ mode: "direct" })}>直接操作</button>
          <button type="button" className={mode === "planning" ? "on" : ""} aria-pressed={mode === "planning"}
            disabled={active || sending} onClick={() => useChat.setState({ mode: "planning" })}>规划模式</button>
        </div>
        {mode === "planning" && <span className="lbl">机械臂 {editArm} · 操作脚本</span>}
      </div>
      <div ref={stream} className="ai-stream" role="log" aria-live="polite" aria-relevant="additions text">
        {[...(history.messages ?? []), ...(pending ? [pending] : []), ...(history.proposals ?? [])]
          .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
          .map(message => "kind" in message
            ? <div key={message.id} className="ai-message ai-assistant"><span className="ai-avatar"><AIStar /></span><ProposalCard proposal={message} /></div>
            : <div key={message.id} className={`ai-message ai-${message.role}`}>
          <span className="ai-avatar" aria-label={message.role === "user" ? "用户" : "AI"}>
            {message.role === "assistant" ? <AIStar /> : <svg width="19" height="19" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true"><circle cx="10" cy="6" r="3" /><path d="M3 18v-2a7 7 0 0 1 14 0v2" /></svg>}
          </span>
          <div className="ai-bubble">{message.text}</div>
        </div>)}
        {(active || sending) && <div className="ai-message ai-assistant"><span className="ai-avatar"><AIStar /></span>
          <span className="ai-working" role="status">处理中<span className="ai-dots"><i /><i /><i /></span></span>
        </div>}
        {history.turn?.state === "replied" && history.turn.draft_project_id && (
          <button className="btn sm" type="button" onClick={() => void openPlanningDraft()}>查看规划草稿</button>
        )}
      </div>
      <footer className="ai-compose">
        <button className="ai-new" type="button" aria-label="对话菜单" title="新对话" onClick={e => {
          const r = e.currentTarget.getBoundingClientRect(); setMenu({ x: r.left, y: r.top - 48 });
        }}><svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true"><path d="M10 3v14M3 10h14" /></svg></button>
        <div className="ai-input-wrap">
          <textarea ref={input} value={draft} rows={1} aria-label="发送给 AI 的消息" placeholder={mode === "planning" ? "描述想拍的效果，我会给你节点和操作步骤…" : "问功能在哪或怎么操作…"}
            onChange={e => useChat.setState({ draft: e.target.value })}
            onKeyDown={e => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void sendChat(); }
            }} />
          <button className="ai-send" type="button" aria-label={active ? "停止" : "发送"} title={active ? "停止" : "发送"}
            disabled={!active && (!ready || sending || !draft.trim())} onClick={() => { if (active) void stopChat(); else void sendChat(); }}>
            <svg width="26" height="26" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
              {active ? <rect x="6" y="6" width="12" height="12" rx="2" /> : <path d="M21.5 2.5 15 21l-4.1-7.8L3 9l18.5-6.5ZM11.2 11.8l3 5.7 4.7-13.2-7.7 7.5Z" />}
            </svg>
          </button>
        </div>
      </footer>
      {menu && <Menu {...menu} label="对话菜单" onClose={() => setMenu(null)} items={[
        { label: "新对话", danger: true, onClick: () => { void clearChat(); } },
      ]} />}
    </section>, document.body,
  );
}
