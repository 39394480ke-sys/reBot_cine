// Shared conversation state. The transport can later be served by an in-process assistant.
import { create } from "zustand";
import type { BrainInfo, ChatHistory, ChatMessage, ChatRequest } from "../contracts";
import { commit, isDirty, save, selected, useCompose } from "./compose";
import { useStore } from "./store";
import { readPreviewFrame } from "./previewFrame";

interface ChatUI {
  history: ChatHistory;
  pending: ChatMessage | null;
  open: boolean;
  full: boolean;
  draft: string;
  sending: boolean;
  ready: boolean;
  canViewPreview: boolean | null;
}
export const useChat = create<ChatUI>(() => ({
  history: { messages: [], turn: null }, pending: null, open: false, full: false, draft: "", sending: false, ready: false, canViewPreview: null,
}));
let epoch = 0;
let loadingBrain: Promise<boolean> | null = null;

export function loadBrain(): Promise<boolean> {
  if (loadingBrain) return loadingBrain;
  loadingBrain = (async () => {
    try {
      const response = await fetch("/api/ai/brain");
      if (!response.ok) return false;
      const info: BrainInfo = await response.json();
      const enabled = info.can_view_preview === true;
      useChat.setState({ canViewPreview: enabled });
      return enabled;
    } catch {
      return false;
    } finally {
      loadingBrain = null;
    }
  })();
  return loadingBrain;
}
export const activeTurn = () => {
  const turn = useChat.getState().history.turn;
  return turn && (turn.state === "waiting" || turn.state === "processing") ? turn : null;
};
export function isProjectLocked(id: string | null | undefined): boolean {
  const turn = activeTurn();
  if (!id || !turn) return false;
  const context = useChat.getState().history.messages?.find(m => m.role === "user" && m.turn_id === turn.turn_id)?.context;
  return context?.project_id === id || (turn.project_ids ?? []).includes(id);
}
export function applyChat(history: ChatHistory): void {
  epoch++;
  useChat.setState(s => ({ history, ready: true,
    pending: s.pending && !(history.messages ?? []).some(m => m.role === "user" && m.text === s.pending!.text
      && !(s.history.messages ?? []).some(old => old.id === m.id)) ? s.pending : null }));
}
export function toggleChat(): void {
  useChat.setState(s => ({ open: !s.open }));
}
async function request(path: string, method = "GET", body?: ChatRequest): Promise<boolean> {
  const before = epoch;
  try {
    const response = await fetch(path, { method, headers: { "Content-Type": "application/json" },
      ...(body ? { body: JSON.stringify(body) } : {}) });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "对话操作失败");
    if (epoch === before) applyChat(data as ChatHistory);
    return true;
  } catch (error) {
    useStore.getState().showToast(error instanceof Error ? error.message : "本地服务没有回应");
    return false;
  }
}
export const loadChat = () => request("/api/ai/chat");
export const stopChat = () => request("/api/ai/stop", "POST");
export const clearChat = () => request("/api/ai/chat", "DELETE");
export async function sendChat(): Promise<boolean> {
  const ui = useChat.getState();
  const text = ui.draft.trim();
  if (!text || !ui.ready || ui.sending || activeTurn()) return false;
  const pending: ChatMessage = { id: crypto.randomUUID(), role: "user", text,
    created_at: new Date().toISOString(), turn_id: "local-pending" };
  useChat.setState({ sending: true, pending, draft: "" });
  let accepted = false;
  try {
    const canView = ui.canViewPreview ?? await loadBrain();
    const preview = canView ? readPreviewFrame() : null;
    // Finish dragging as well as typing before publishing the snapshot to the assistant.
    if (useCompose.getState().dragStart) commit();
    if (isDirty(useCompose.getState()) && !(await save())) return false;
    const project = useCompose.getState().project;
    const body: ChatRequest = { text, ...(preview ? { preview_frame: preview } : {}), context: {
      client_id: useStore.getState().clientId, page: "compose", project_id: project?.id ?? null, project_name: project?.name ?? null,
      edit_arm: useCompose.getState().editArm,
      selection: selected().map(s => ({ kind: s.kind, id: s.id })),
    } };
    const ok = await request("/api/ai/messages", "POST", body);
    accepted = ok;
    return ok;
  } finally {
    useChat.setState(s => ({ sending: false, pending: null,
      draft: accepted ? s.draft : ui.draft + (s.draft ? "\n" + s.draft : "") }));
  }
}
