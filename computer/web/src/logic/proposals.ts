// Only this browser executor converts a proposal into an existing control-channel command.
import { captureThumbnail } from "./track";
import type { ArmProposal, ProposalExecution, ProposalReport } from "../contracts";
import { type Arm, useStore } from "./store";
import { gates, STATE_TEXT } from "./gating";
import { currentLink, run } from "./link";
import { loadChat, useChat } from "./chat";
import { commit, isDirty, save, useCompose } from "./compose";
import { armHeaders, sync } from "./local";

export const isProposalPage = (p: ArmProposal) => p.target_client_id === useStore.getState().clientId;
export function proposalProblem(p: ArmProposal): string | null {
  const s = useStore.getState(), st = s.status, old = p.snapshot;
  if (!isProposalPage(p)) return "当前选择的是另一台机械臂";
  if (Date.now() - Date.parse(p.created_at) >= 300000) return "等待超过 5 分钟";
  if (s.conn !== "online" || !st) return "未连接主控板";
  const n = s.robotConfig?.joint_names.length;
  const arrays = [st.q, st.q_cmd, old.q, old.q_cmd, p.target_q, p.preview?.start_q, p.move_preview?.joint_deltas];
  if (!n || arrays.some(q => q && q.length !== n)) return "VERSION_MISMATCH：关节数与当前配置不一致";
  if (st.state !== old.state) return `机械臂状态已从 ${STATE_TEXT[old.state][0]} 变为 ${STATE_TEXT[st.state][0]}`;
  if (st.robot_config_version !== old.robot_config_version) return "机械臂配置版本已变化";
  if (st.camera.name !== old.camera.name || st.camera.version !== old.camera.version) return "相机或版本已变化";
  if (st.owner !== old.owner) return "控制权已变化";
  if (p.kind === "move_to_keypose" || p.kind === "move_to_joints") {
    const tolerance = p.preview?.start_tolerance;
    if (!p.target_q || !p.move_preview || tolerance == null) return "移动预览已缺失，请重新提出移动";
    const changed = (a: number[], b: number[]) => Math.max(...a.map((v, i) => Math.abs(v - b[i]))) > tolerance;
    if (changed(st.q, old.q) || changed(st.q_cmd, old.q_cmd)) return "机械臂关节角已变化，请重新检查移动路径";
    if (p.kind === "move_to_keypose" && !p.keypose_id) return "缺少常用节点 ID，请重新提出移动";
  }
  if (p.kind === "start") {
    if (st.traj_id !== old.traj_id) return "已上传轨迹已变化";
    const q = p.preview?.start_q, tolerance = p.preview?.start_tolerance;
    if (!q || tolerance == null) return "缺少轨迹起点信息";
    const away = (angles: number[]) => Math.max(...angles.map((v, i) => Math.abs(v - q[i]))) > tolerance;
    if (away(st.q_cmd) !== away(old.q_cmd)) return "保持位置已变化，请重新确认起点预览";
  }
  const g = gates(s.conn, st, s.clientId, s.cameras, s.mode, s.target);
  const allowed: Record<ArmProposal["kind"], boolean> = {
    acquire_control: g.online && g.control !== "other", release_control: g.mine,
    enable: g.enable, disable: g.disable, gravity_comp_on: g.handOn, gravity_comp_off: g.handOff,
    move_to_keypose: g.gotoKeypose, move_to_joints: g.gotoJoints, set_camera: g.setCamera, save_keypose: g.saveKeypose, upload: g.upload, start: g.start,
    pause: g.pause || !!g.stop, resume: g.resume, abort: g.abort || (g.mine && st.state === "CALIBRATING"),
    ack_fault: g.ackFault, calibrate_payload: g.calibrate,
  };
  return allowed[p.kind] ? null : "当前状态不允许此操作";
}

export async function prepareNodeMove(projectId: string, nodeId: string): Promise<string | null> {
  const { arm, clientId } = useStore.getState();
  if (useCompose.getState().dragStart) commit();
  if (isDirty(useCompose.getState()) && !(await save())) return null;
  if (useStore.getState().arm !== arm) return null;
  const { project, selection } = useCompose.getState();
  if (project?.id !== projectId || selection?.kind !== "node" || selection.id !== nodeId) return null;

  const path = `/api/projects/${encodeURIComponent(projectId)}/nodes/${encodeURIComponent(nodeId)}/move-preview`;
  const query = new URLSearchParams({ project_updated_at: project.updated_at });
  const response = await fetch(`${path}?${query}`, {
    method: "POST", headers: { ...armHeaders(arm), "X-Client-Id": clientId },
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "检查移动路径失败");
  await loadChat();
  return (data as ArmProposal).id;
}
/** The click explicitly requests a move on the selected simulator. On hardware, show the checked card. */
export async function levelCamera(rollOnly = false): Promise<void> {
  const { arm, clientId, showToast } = useStore.getState();
  const link = currentLink(arm);
  if (!link) return;
  const path = rollOnly ? "/api/camera/level-preview?roll_only=true" : "/api/camera/level-preview";
  const response = await fetch(path, {
    method: "POST", headers: { ...armHeaders(arm), "X-Client-Id": clientId },
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "检查相机回正路径失败");
  const proposal = data as ArmProposal | null;
  if (useStore.getState().arm !== arm || currentLink(arm) !== link) {
    if (proposal) await post(proposal.id, "result", {
      client_id: clientId, status: "cancelled", message: "机械臂选择或连接已变化",
    } satisfies ProposalReport, arm);
    return;
  }
  if (!proposal) {
    showToast(rollOnly ? "横滚轴已回正" : "相机已回正", false);
  } else if (proposal.snapshot.is_sim) {
    await executeProposal(proposal, true);
  } else {
    await loadChat();
    showToast("已检查回正路径，请在确认卡片中执行", false);
  }
}

async function post<T>(id: string, action: string, body: unknown, arm?: Arm): Promise<T> {
  const r = await fetch(`/api/ai/proposals/${encodeURIComponent(id)}/${action}`, {
    method: "POST", headers: { ...armHeaders(arm), "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await r.json();
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : "操作卡片更新失败");
  return data as T;
}
const inflight = new Set<string>();
// Retry only result delivery, never a command. A lost claim response cannot cause a second execution.
const reports = new Map<string, ProposalReport>();
async function report(id: string, body: ProposalReport): Promise<void> {
  reports.set(id, body);
  await post(id, "result", body);
  reports.delete(id);
  await loadChat();
}
export async function executeProposal(p: ArmProposal, confirmed = false): Promise<void> {
  if (!isProposalPage(p) || p.status !== "pending" || inflight.has(p.id) || (p.needs_confirm && !confirmed)) return;
  inflight.add(p.id);
  const client_id = useStore.getState().clientId;
  try {
    let reason = proposalProblem(p);
    if (reason) { await report(p.id, { client_id, status: "expired", message: reason }); return; }
    const execution = await post<ProposalExecution>(p.id, "claim", { client_id, status: useStore.getState().status });
    reason = proposalProblem(execution.proposal);
    if (p.kind === "upload" && !execution.trajectory) reason = "预览轨迹已丢失";
    if (reason) { await report(p.id, { client_id, status: "expired", message: reason }); return; }
    const payload = p.kind === "upload" ? execution.trajectory as unknown as Record<string, unknown>
      : p.kind === "set_camera" || p.kind === "calibrate_payload" ? { name: p.camera }
      : p.kind === "move_to_keypose" ? { id: execution.proposal.keypose_id }
      : p.kind === "move_to_joints" ? { q: execution.proposal.target_q }
      : p.kind === "save_keypose" ? { name: p.keypose_name, thumb: captureThumbnail() ?? undefined } : undefined;
    const result = await run(p.kind, payload, p.id);
    await report(p.id, { client_id, status: result.ok ? "executed" : "failed", message: result.message, result });
    if (result.ok && p.kind === "save_keypose") await sync(true);
  } catch (e) {
    useStore.getState().showToast(e instanceof Error ? e.message : "操作卡片更新失败");
    await loadChat();
  } finally { inflight.delete(p.id); }
}
export async function cancelProposal(p: ArmProposal): Promise<void> {
  if (!isProposalPage(p) || p.status !== "pending" || inflight.has(p.id)) return;
  inflight.add(p.id);
  try { await report(p.id, { client_id: useStore.getState().clientId, status: "cancelled", message: "已取消" }); }
  catch (e) { useStore.getState().showToast(e instanceof Error ? e.message : "取消失败"); }
  finally { inflight.delete(p.id); }
}
export function startProposals(): () => void {
  const pump = () => {
    for (const p of useChat.getState().history.proposals ?? []) {
      if (p.status !== "pending" || !isProposalPage(p) || inflight.has(p.id)) continue;
      // Do not expire a valid card just because this tab is reconnecting.
      if (useStore.getState().conn !== "online") continue;
      if (proposalProblem(p)) {
        inflight.add(p.id);
        void report(p.id, { client_id: useStore.getState().clientId, status: "expired", message: proposalProblem(p)! })
          .catch(() => {}).finally(() => inflight.delete(p.id));
      } else if (!p.needs_confirm) void executeProposal(p);
    }
  };
  const offChat = useChat.subscribe(pump), offStore = useStore.subscribe(pump);
  const timer = setInterval(() => {
    for (const [id, body] of reports) {
      if (inflight.has(id)) continue;
      inflight.add(id);
      void report(id, body).catch(() => {}).finally(() => inflight.delete(id));
    }
    pump();
  }, 2000);
  pump();
  return () => { offChat(); offStore(); clearInterval(timer); };
}


// Latest pending movement takes priority over the manual keypose/playhead preview.
export function proposalGhostQ(): number[] | null {
  const cards = useChat.getState().history.proposals ?? [];
  const p = [...cards].reverse().find(p => isProposalPage(p) && p.status === "pending" && p.needs_confirm
    && p.target_q && p.move_preview && Date.now() - Date.parse(p.created_at) < 300000);
  return p?.target_q ?? null;
}
