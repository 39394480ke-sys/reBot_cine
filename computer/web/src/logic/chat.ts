// Shared conversation state. The transport can later be served by an in-process assistant.
import { create } from "zustand";
import type { BrainInfo, ChatContext, ChatHistory, ChatMessage, ChatRequest } from "../contracts";
import { commit, isDirty, openProject, save, selected, useCompose } from "./compose";
import { useStore } from "./store";
import { readPreviewFrame } from "./previewFrame";
import { loadCache } from "./local";
import { simSourceValid } from "./simScene";

interface ChatUI {
  history: ChatHistory;
  pending: ChatMessage | null;
  open: boolean;
  full: boolean;
  draft: string;
  mode: NonNullable<ChatContext["mode"]>;
  sending: boolean;
  ready: boolean;
  canViewPreview: boolean | null;
}
export const useChat = create<ChatUI>(() => ({
  history: { messages: [], turn: null }, pending: null, open: false, full: false, draft: "", mode: "direct", sending: false, ready: false, canViewPreview: null,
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
export async function openPlanningDraft(): Promise<void> {
  const history = useChat.getState().history;
  const turn = history.turn;
  if (!turn?.draft_project_id || turn.state !== "replied") return;
  const original = history.messages?.find((message) => message.role === "user" && message.turn_id === turn.turn_id);
  if (useCompose.getState().dragStart) commit();
  if (isDirty(useCompose.getState()) && !(await save())) return;
  try {
    const draftId = turn.draft_project_id;
    let project = useStore.getState().projects.find((item) => item.id === draftId);
    if (!project) {
      await loadCache();
      project = useStore.getState().projects.find((item) => item.id === draftId);
    }
    if (!project) return useStore.getState().showToast("在工程库里找不到这份规划草稿");
    openProject(project, original?.context?.edit_arm);
    useChat.setState({ open: false });
  } catch {
    useStore.getState().showToast("打开规划草稿失败");
  }
}

export async function sendChat(): Promise<boolean> {
  const ui = useChat.getState();
  const text = ui.draft.trim();
  if (!text || !ui.ready || ui.sending || activeTurn()) return false;
  const pending: ChatMessage = { id: crypto.randomUUID(), role: "user", text,
    created_at: new Date().toISOString(), turn_id: "local-pending" };
  const mode = /^(?:请\s*)?(?:使用|进入|开启)规划模式/.test(text) ? "planning" : ui.mode;
  useChat.setState({ sending: true, pending, draft: "", mode });
  let accepted = false;
  try {
    // Finish dragging as well as typing before publishing the snapshot to the assistant.
    if (useCompose.getState().dragStart) commit();
    if (isDirty(useCompose.getState()) && !(await save())) return false;
    const compose = useCompose.getState();
    const project = compose.project;
    const canView = mode === "planning" && (ui.canViewPreview ?? await loadBrain());
    const attachedToTrack = !useStore.getState().simSource || simSourceValid(compose.editArm);
    const preview = canView && attachedToTrack ? readPreviewFrame() : null;
    const body: ChatRequest = { text, ...(preview ? { preview_frame: preview } : {}), context: {
      client_id: useStore.getState().clientId, page: "compose", project_id: project?.id ?? null, project_name: project?.name ?? null,
      edit_arm: compose.editArm, mode,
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
