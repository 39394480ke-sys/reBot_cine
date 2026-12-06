"""只提出操作和接收网页回报；不连接控制通道、不发送机械臂命令。"""
from datetime import datetime, timezone
import math
import time
from uuid import uuid4
from fastapi import HTTPException
from computer.service.local import sim_arm

from shared.contracts import (ArmProposal, CommandType, LocalEvent, ProposalExecution,
                              ProposalPreview, KeyPose)
from shared.validation import ArmModel
from shared.planner import moves

CONFIRM = {"release_control", "enable", "disable", "gravity_comp_on", "gravity_comp_off", "start", "resume", "calibrate_payload", "ack_fault", "move_to_keypose", "move_to_joints", "set_camera"}
TITLES = {"acquire_control": "获取控制权", "release_control": "释放控制权", "enable": "使能机械臂",
          "disable": "回停放位并失能", "gravity_comp_on": "开启手推", "gravity_comp_off": "关闭手推",
          "set_camera": "切换相机", "save_keypose": "保存关键姿态", "upload": "下发轨迹",
          "start": "开始播放", "pause": "暂停", "resume": "继续播放", "abort": "中止",
          "ack_fault": "确认故障", "calibrate_payload": "校准相机负载", "move_to_keypose": "前往关键姿态", "move_to_joints": "移到关节角"}
STATES = {"release_control": {"HOLD", "DISABLED", "DISCONNECTED", "FAULT", "PAUSED"},
          "enable": {"DISABLED"}, "disable": {"HOLD"}, "gravity_comp_on": {"HOLD"},
          "gravity_comp_off": {"GRAVITY_COMP"}, "set_camera": {"DISABLED", "HOLD"},
          "save_keypose": {"HOLD", "GRAVITY_COMP"}, "upload": {"HOLD"}, "start": {"HOLD"},
          "pause": {"RUNNING", "PARKING", "MOVING_TO_START", "MOVING_TO_POSE", "CALIBRATING"},
          "resume": {"PAUSED"}, "abort": {"PAUSED", "CALIBRATING"}, "ack_fault": {"FAULT"},
          "calibrate_payload": {"HOLD"}, "move_to_keypose": {"HOLD"}, "move_to_joints": {"HOLD"}}
FINAL = {"executed", "failed", "cancelled", "expired"}


class Proposals:
    def __init__(self, service, chat):
        self.service, self.chat = service, chat

    def _changed(self):
        self.chat._persist()
        self.chat._broadcast("proposal_changed")
        self.chat.condition.notify_all()

    def expire(self):
        with self.chat.condition:
            changed = False
            now = datetime.now(timezone.utc)
            for p in self.chat.history.proposals:
                if p.status == "pending" and (now - p.created_at).total_seconds() >= 300:
                    p.status, p.message = "expired", "等待超过 5 分钟"
                    changed = True
            if changed:
                self._changed()

    def _find(self, identifier):
        p = next((p for p in self.chat.history.proposals if p.id == identifier), None)
        if p is None:
            raise ValueError("找不到这张操作卡片，可能已清空对话")
        return p

    def propose(self, api, kind, camera=None, keypose_name=None, project=None):
        try:
            kind = CommandType(kind)
        except ValueError:
            raise ValueError("未知操作，请使用工具列出的机械臂按钮名称")
        if kind == "move_to_keypose":
            return self.move(api, keypose=keypose_name)
        if kind == "move_to_joints":
            raise ValueError("请用 propose_move 指定目标关节角或工程节点")
        st = api._status()
        if kind != "acquire_control" and not st.owner:
            raise ValueError("还没有网页持有控制权，请先提出 acquire_control")
        if kind in STATES and st.state not in STATES[kind]:
            raise ValueError(f"当前状态为 {st.state}，不能{TITLES[kind]}；允许状态：{'、'.join(sorted(STATES[kind]))}")
        config = self.service.arm_store.robot_config()
        if kind == "enable" and not st.is_sim and not config.calibrated:
            raise ValueError("配置还没标定，真机只能读数")
        if kind == "gravity_comp_on":
            cam = self.service.arm_store.camera(st.camera.name)
            if cam.name != "none" and cam.calibrated_at is None:
                raise ValueError("当前相机还没做负载校准，不能开启手推")
        if kind in {"set_camera", "calibrate_payload"}:
            if not camera:
                raise ValueError("请指定相机名 camera")
            self.service.arm_store.camera(camera)
            if kind == "calibrate_payload" and camera != st.camera.name:
                raise ValueError("只能校准当前挂载的相机")
        if kind == "save_keypose" and not (keypose_name and keypose_name.strip()):
            raise ValueError("请填写关键姿态名字 keypose_name")
        trajectory = None
        preview = None
        pid = None
        title = TITLES[kind]
        if kind == "upload":
            if not project:
                raise ValueError("下发需要指定工程 project")
            p = api._project(project)
            result = api._plan(p)
            if not result.ok or result.trajectory is None:
                raise ValueError("编排检查不通过：" + "；".join(i.message for i in result.issues))
            trajectory = result.trajectory
            if trajectory.camera != st.camera or trajectory.robot_config_version != st.robot_config_version:
                raise ValueError("工程相机或配置版本与主控板不一致，请先同步并检查工程")
            pid = p.id
            title = f"下发「{p.name}」并准备播放"
            preview = ProposalPreview(ok=True, duration=(len(trajectory.q)-1)*trajectory.dt, message="已检查")
        elif kind == "start":
            if not st.traj_id:
                raise ValueError("还没有上传轨迹，请先下发")
            candidates = list(self.service.planned_trajectories.values()) + list(self.chat.history.trajectories.values())
            trajectory_for_start = next((t for t in candidates if t.id == st.traj_id), None)
            if trajectory_for_start is None:
                raise ValueError("本机没有当前已上传轨迹的起点信息，请先通过下发提案重新上传，再提出开始")
            if trajectory_for_start.camera != st.camera or trajectory_for_start.robot_config_version != st.robot_config_version:
                raise ValueError("已上传轨迹的相机或配置版本已变，请重新下发")
            if config.version != st.robot_config_version:
                raise ValueError("本机配置版本与主控板不一致，请先同步")
            tr = trajectory_for_start
            if any(len(q) != len(config.joint_names) for q in tr.q):
                raise ValueError("VERSION_MISMATCH：轨迹关节数与当前配置不一致")
            moving = max(abs(a-b) for a,b in zip(st.q_cmd,tr.q[0])) > config.start_tolerance
            duration = (len(tr.q)-1)*tr.dt
            preview = ProposalPreview(message="会先低速移到起点，到达后需再次确认开始" if moving else f"开始播放，约 {duration:.1f} s",
                duration=None if moving else duration, start_q=tr.q[0], start_tolerance=config.start_tolerance)
        elif camera:
            title += f"「{camera}」"
            if kind == "set_camera":
                preview = ProposalPreview(message="换相机会改重力补偿：机械臂已使能时会动一下")
        elif keypose_name:
            title += f"「{keypose_name}」"
        with self.chat.condition:
            tid = self.chat.current_turn_id()
            target = st.owner or self.chat.origin_client()
            if not target:
                raise ValueError("没有控制权持有者，也没有发起本轮消息的网页；请先从网页发消息再获取控制权")
            proposal = ArmProposal(id=str(uuid4()), turn_id=tid, created_at=datetime.now(timezone.utc), kind=kind,
                camera=camera, keypose_name=keypose_name, project_id=pid, title=title,
                needs_confirm=kind in CONFIRM, preview=preview, snapshot=st.model_copy(deep=True), target_client_id=target)
            self.chat.history.proposals.append(proposal)
            if trajectory:
                self.chat.history.trajectories[proposal.id] = trajectory
            self._changed()
            return proposal.model_dump(mode="json")

    def _move_state(self, st):
        if st.state != "HOLD" or not st.owner:
            raise ValueError("移动需要已使能并处于保持（HOLD），且有网页持有控制权")
        config = self.service.arm_store.robot_config()
        camera = self.service.arm_store.camera(st.camera.name)
        if config.version != st.robot_config_version or camera.version != st.camera.version:
            raise ValueError("本机配置或相机版本与主控板不一致，请先同步")
        return st, camera, ArmModel(config)

    def _keypose(self, api, ref):
        from .tools import resolve
        # Controller library is authoritative; never move to stale cached q.
        poses = [KeyPose.model_validate(p) for p in self.service.pi_get("/api/keyposes")]
        return resolve(poses, ref, "关键姿态")

    def _move_card(self, st, camera, arm, q, title, keypose=None, project_id=None, *, link_turn=True):
        q = moves.pull_in(q, arm.config).tolist()
        preview = moves.check_move(arm, camera, st.q, q)
        # Executor starts from the hold target; also check that actual commanded path.
        moves.check_move(arm, camera, st.q_cmd, q)
        with self.chat.condition:
            p = ArmProposal(id=str(uuid4()), turn_id=self.chat.current_turn_id() if link_turn else None,
                created_at=datetime.now(timezone.utc), kind="move_to_keypose" if keypose else "move_to_joints",
                keypose_id=keypose.id if keypose else None, keypose_name=keypose.name if keypose else None,
                project_id=project_id, target_q=q, move_preview=preview, title=title, needs_confirm=True,
                preview=ProposalPreview(ok=True, message="限位、高度、碰撞已检查",
                    start_q=st.q, start_tolerance=arm.config.start_tolerance),
                snapshot=st.model_copy(deep=True), target_client_id=st.owner)
            self.chat.history.proposals.append(p)
            self._changed()
            return p.model_dump(mode="json")

    def _node_card(self, st, camera, arm, project, node, *, link_turn=True):
        return self._move_card(st, camera, arm, moves.target_joints(arm.config, node=node),
            f"前往「{project.name} / {node.name}」", project_id=project.id, link_turn=link_turn)

    def node_move(self, api, project_id: str, node_id: str, project_updated_at: datetime, client_id: str):
        status = api._status()
        if status.owner != client_id:
            raise ValueError("请在持有控制权的页面发起移动")
        st, camera, arm = self._move_state(status)
        try:
            project = self.service.store.project(project_id).for_arm(sim_arm.get())
        except KeyError as exc:
            raise ValueError("工程已删除或尚未保存") from exc
        if project.updated_at != project_updated_at:
            raise ValueError("工程已更新，请重新检查移动路径")
        node = next((item for item in project.nodes if item.id == node_id), None)
        if node is None:
            raise ValueError("节点已删除或尚未保存")
        return self._node_card(st, camera, arm, project, node, link_turn=False)

    def move(self, api, keypose=None, project=None, node=None, q=None):
        from .tools import resolve
        if sum((keypose is not None, node is not None, q is not None)) != 1 or (project is not None) != (node is not None):
            raise ValueError("请选择关键姿态、工程+节点、关节角中的一种")
        st, camera, arm = self._move_state(api._status())
        if keypose is not None:
            kp = self._keypose(api, keypose)
            return self._move_card(st, camera, arm, moves.target_joints(arm.config, keypose=kp), f"移到「{kp.name}」", keypose=kp)
        if node is not None:
            p = api._project(project)
            n = resolve(p.nodes, node, "节点")
            return self._node_card(st, camera, arm, p, n)
        return self._move_card(st, camera, arm, moves.target_joints(arm.config, q=q), "移到指定关节角")

    def level_camera(self, api, client_id: str, *, roll_only: bool = False) -> dict | None:
        status = api._status()
        if status.owner != client_id:
            raise ValueError("请先获取当前机械臂的控制权")
        st, camera, arm = self._move_state(status)
        q = moves.level_camera(arm, camera, st.q, roll_only=roll_only)
        if q is None:
            return None
        title = "横滚轴回正" if roll_only else "相机回正"
        return self._move_card(st, camera, arm, q, title, link_turn=False)

    def nudge(self, api, dx, dy, dz, yaw, pitch, roll):
        st, camera, arm = self._move_state(api._status())
        q = moves.nudge_camera(arm, camera, st.q, dx, dy, dz, yaw, pitch, roll)
        parts = [f"{label} {value*scale:+.1f}{unit}" for label,value,scale,unit in
                 (("X",dx,100,"cm"),("Y",dy,100,"cm"),("Z",dz,100,"cm"),
                  ("yaw",yaw,180/math.pi,"°"),("pitch",pitch,180/math.pi,"°"),("roll",roll,180/math.pi,"°")) if value]
        return self._move_card(st, camera, arm, q, "微调相机 " + " · ".join(parts))

    def aim(self, api, project=None, target=None, pos=None):
        from .tools import resolve
        if (pos is not None) == (target is not None) or (project is not None) != (target is not None):
            raise ValueError("请选择工程+目标点或底座坐标 pos 中的一种")
        st, camera, arm = self._move_state(api._status())
        pid = None
        title = "对准指定目标点"
        if target is not None:
            p = api._project(project)
            t = resolve(p.targets, target, "目标点")
            pos, pid, title = t.pos, p.id, f"对准「{t.name}」"
        q = moves.aim_camera(arm, camera, st.q, pos)
        return self._move_card(st, camera, arm, q, title, project_id=pid)

    def list(self, limit=10):
        self.expire()
        with self.chat.condition:
            return [p.model_dump(mode="json") for p in self.chat.history.proposals[-max(0,min(limit,100)):]][::-1] if limit > 0 else []

    def wait(self, identifier, timeout=120, cancel=None):
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("等待时间必须是非负有限秒数")
        deadline = time.monotonic()+timeout
        with self.chat.condition:
            while True:
                self.expire()
                p = self._find(identifier)
                if p.status in FINAL or time.monotonic() >= deadline or self.chat.closed or (cancel and cancel.is_set()):
                    return p.model_dump(mode="json")
                self.chat.condition.wait(min(1, max(0, deadline-time.monotonic())))

    def claim(self, identifier, request):
        with self.chat.condition:
            self.expire()
            p = self._find(identifier)
            if p.target_client_id != request.client_id:
                raise ValueError("在持有控制权的页面确认")
            if p.status != "pending":
                raise ValueError("这张卡片已被领取或已经结束，不会重复执行")
            st = request.status
            reason = ""
            n = len(self.service.arm_store.robot_config().joint_names)
            arrays = [st.q, st.q_cmd, p.snapshot.q, p.snapshot.q_cmd]
            arrays += [q for q in (p.target_q, p.preview.start_q if p.preview else None) if q is not None]
            if any(len(q) != n for q in arrays): reason = "VERSION_MISMATCH：关节数与当前配置不一致"
            elif st.state != p.snapshot.state: reason = "机械臂状态已变化"
            elif st.robot_config_version != p.snapshot.robot_config_version: reason = "机械臂配置版本已变化"
            elif st.camera != p.snapshot.camera: reason = "相机或版本已变化"
            elif st.owner != p.snapshot.owner: reason = "控制权已变化"
            elif p.kind == "start" and st.traj_id != p.snapshot.traj_id: reason = "已上传轨迹已变化"
            elif p.kind == "start" and p.preview and p.preview.start_q is not None:
                q, tolerance = p.preview.start_q, p.preview.start_tolerance
                if tolerance is None or ((max(abs(a-b) for a,b in zip(st.q_cmd,q)) > tolerance)
                        != (max(abs(a-b) for a,b in zip(p.snapshot.q_cmd,q)) > tolerance)):
                    reason = "保持位置已变化，请重新确认起点预览"
            if not reason and p.kind in {"move_to_keypose", "move_to_joints"}:
                tolerance = p.preview.start_tolerance if p.preview else None
                if p.target_q is None or tolerance is None:
                    reason = "移动预览已缺失，请重新提出移动"
                elif max(abs(a-b) for a,b in zip(st.q,p.snapshot.q)) > tolerance or max(abs(a-b) for a,b in zip(st.q_cmd,p.snapshot.q_cmd)) > tolerance:
                    reason = "机械臂关节角已变化，请重新检查移动路径"
                elif p.kind == "move_to_keypose":
                    # Only a pending keypose claim reaches here; list/expire never poll the board.
                    try:
                        poses = [KeyPose.model_validate(k) for k in self.service.pi_get("/api/keyposes")]
                    except (HTTPException, OSError):
                        reason = "连不上主控板，无法复核关键姿态，请重新提出移动"
                    else:
                        kp = next((k for k in poses if k.id == p.keypose_id), None)
                        config = self.service.arm_store.robot_config()
                        if kp is None or moves.pull_in(kp.q, config).tolist() != p.target_q:
                            reason = "关键姿态已删除或改变，请重新提出移动"
            if p.kind in CONFIRM and not p.needs_confirm:  # saved before this kind needed a confirmation
                reason = "这个操作现在要人确认，请重新提出"
            if reason:
                p.status,p.message = "expired",reason
                self._changed()
                raise ValueError(reason)
            p.status,p.executor_client_id = "executing",request.client_id
            self._changed()
            return ProposalExecution(proposal=p.model_copy(deep=True), trajectory=self.chat.history.trajectories.get(p.id))

    def report(self, identifier, report):
        with self.chat.condition:
            self.expire()
            p = self._find(identifier)
            if report.client_id != p.target_client_id:
                raise ValueError("在持有控制权的页面确认")
            if p.status in FINAL:
                return p.model_copy(deep=True)
            if report.status in {"executed", "failed"}:
                if p.status != "executing" or p.executor_client_id != report.client_id:
                    raise ValueError("请先领取提案，再回报执行结果")
                if report.result is None or report.result.request_id != p.id:
                    raise ValueError("回报缺少匹配提案 id 的控制通道结果")
                if (report.status == "executed") != report.result.ok:
                    raise ValueError("执行状态和主控板结果不一致")
            elif report.status == "cancelled" and p.status != "pending":
                raise ValueError("命令已在执行，不能取消这张卡片")
            p.status,p.message,p.result = report.status,report.message,report.result
            self._changed()
            return p.model_copy(deep=True)

    def open_project(self, api, project):
        p = api._project(project)
        with self.chat.condition:
            tid = self.chat.current_turn_id()
            target = self.chat.origin_client()
            self.chat.emit(LocalEvent(kind="open_project", source="ai", turn_id=tid,
                target_client_id=target, project_id=p.id, project=p))
        return {"id":p.id,"name":p.name,"target_client_id":target}
