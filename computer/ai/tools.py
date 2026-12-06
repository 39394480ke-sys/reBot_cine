"""可直接在进程内调用的编排工具，不依赖 MCP。"""
from datetime import datetime, timezone
from functools import wraps
import math
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from websockets.sync.client import connect

from shared.contracts import CameraRef, Edge, Node, Project, RobotConfig, RobotStatus, Target, Track
from shared.validation import ArmModel
from computer.service.local import AI_ARM, arm_entry, event_origin


def tool(fn):
    """一次调用是一次事务、一次撤销轮次；失败不保存半成品。"""
    @wraps(fn)
    def call(self, *args, **kwargs):
        with self.service.edit_lock:
            chat = self.service.conversation
            self.turn_id = (chat.current_turn_id() if chat else None) or str(uuid4())
            token = event_origin.set(("ai", self.turn_id))
            try:
                return fn(self, *args, **kwargs)
            except HTTPException as exc:
                raise ValueError(str(exc.detail)) from exc
            except ValidationError as exc:
                details = []
                for error in exc.errors():
                    field = '.'.join(map(str, error['loc']))
                    context = error.get("ctx", {})
                    reason = {
                        "literal_error": f"请使用允许值 {context.get('expected', '')}",
                        "too_short": f"至少需要 {context.get('min_length', '')} 个数值",
                        "too_long": f"最多允许 {context.get('max_length', '')} 个数值",
                        "missing": "缺少必填字段",
                    }.get(error["type"], "字段类型或取值不符合约定")
                    details.append(f"{field}：{reason}")
                raise ValueError("参数不正确：" + "；".join(details)) from exc
            except KeyError as exc:
                raise ValueError(f"缓存里找不到 {exc.args[0]}，请先同步") from exc
            finally:
                event_origin.reset(token)
    return call


def resolve(items, ref, kind, label=lambda x: x.name):
    matches = [x for x in items if x.id == ref]
    if matches:
        return matches[0]
    matches = [x for x in items if label(x) == ref]
    if len(matches) > 1:
        raise ValueError(f"{kind}名字重名，请用 id 指定：" + "、".join(f"{label(x)}（{x.id}）" for x in matches))
    if not matches:
        raise ValueError(f"找不到{kind}「{ref}」")
    return matches[0]


def chain_order(p):
    if not p.nodes:
        return None
    out = {e.from_: e.to for e in p.edges}
    incoming = {e.to for e in p.edges}
    starts = [n for n in p.nodes if n.id not in incoming]
    if len(starts) != 1:
        return None
    by_id = {n.id: n for n in p.nodes}
    order = [starts[0]]
    while order[-1].id in out and len(order) <= len(p.nodes):
        nxt = by_id.get(out[order[-1].id])
        if nxt is None:
            return None
        order.append(nxt)
    return order if len(order) == len(p.nodes) else None


def edge_name(p, e):
    names = {n.id: n.name for n in p.nodes}
    return f"{names.get(e.from_, e.from_)}>{names.get(e.to, e.to)}"


def write_back(p, result):
    durations = {(iv.from_, iv.to): iv.duration for iv in result.intervals}
    for edge in p.edges:
        duration = durations.get((edge.from_, edge.to))
        if duration is not None and duration > edge.duration + 1e-6:
            edge.duration = duration
    solutions = {n.node_id: n for n in result.nodes}
    for node in p.nodes:
        if node.id in solutions:
            sol = solutions[node.id]
            node.q, node.pose = sol.q, sol.pose


class AITools:
    def __init__(self, service):
        self.service = service
        self.store = service.cache(AI_ARM)  # robot config, cameras and key poses of the arm the AI works on
        self.turn_id = None

    def _project(self, ref):
        return resolve(self.service.get_projects(), ref, "工程")

    def _track(self, project):
        """The project's track of the AI's arm (A), added empty when the project has none yet."""
        if AI_ARM not in project.tracks:
            cam = self.store.camera("none")
            project.tracks[AI_ARM] = Track(robot_config_version=self.store.robot_config().version,
                                           camera=CameraRef(name=cam.name, version=cam.version))
        return project.tracks[AI_ARM]

    def _summary(self, pr):
        p = self._track(pr)
        order = chain_order(p)
        return {"id": pr.id, "name": pr.name, "updated_at": pr.updated_at.isoformat(),
                "nodes": [{"id": n.id, "name": n.name} for n in p.nodes],
                "chain": [n.name for n in order] if order else None,
                "edges": [{"id": e.id, "name": edge_name(p, e), "type": e.type, "duration": e.duration} for e in p.edges],
                "targets": [t.model_dump() for t in p.targets]}

    def _save(self, pr):
        p = self._track(pr)
        for n in p.nodes:
            if not math.isfinite(n.dwell) or n.dwell < 0:
                raise ValueError(f"节点「{n.name}」停留时间必须是非负有限数值，单位秒")
        for e in p.edges:
            if not math.isfinite(e.duration) or e.duration <= 0:
                raise ValueError(f"连线「{edge_name(p, e)}」时长必须大于零且有限，单位秒")
        for t in p.targets:
            if not all(math.isfinite(v) for v in t.pos):
                raise ValueError(f"目标点「{t.name}」位置必须是有限数值，单位米")
        pr = Project.model_validate(pr.model_dump(by_alias=True))
        return self._summary(self.service.put_project(pr.id, pr, source="ai", turn_id=self.turn_id))

    def _status(self):
        s = arm_entry(AI_ARM)
        try:
            # No send(), no control commands, one status then close.
            with connect(f"ws://{s.host}:{s.port}/ws/control?client_id=mac-ai-viewer",
                         open_timeout=2, close_timeout=1, proxy=None) as ws:
                status = RobotStatus.model_validate_json(ws.recv(timeout=2))
        except Exception as exc:
            raise ValueError(f"连不上 {s.name} 臂的主控板 {s.host}:{s.port}，无法读取实时状态，请检查主控板服务和连接") from exc
        n = len(self.store.robot_config().joint_names)
        if len(status.q) != n or len(status.q_cmd) != n:
            raise ValueError("VERSION_MISMATCH：状态关节数与当前配置不一致")
        return status

    @tool
    def get_status(self) -> dict:
        """只读一次机械臂实时状态、当前相机和轨迹进度。关节角为弧度，位置为米，时间为秒；不发送命令。"""
        return self._status().model_dump(mode="json")

    @tool
    def get_robot_info(self) -> dict:
        """读取缓存的关节名、限位（弧度）、相机及校准情况；在线时读取当前相机。"""
        config = self.store.robot_config()
        try:
            camera = self._status().camera.model_dump()
        except ValueError:
            camera = None
        return {"joint_names": config.joint_names, "q_min": config.q_min, "q_max": config.q_max,
                "cameras": [{"name": c.name, "calibrated": c.name == "none" or c.calibrated_at is not None} for c in self.store.cameras()],
                "camera": camera, "units": {"position": "米，底座坐标系", "angle": "弧度", "time": "秒"}}

    @tool
    def list_projects(self) -> list[dict]:
        """列出工程 id、名字、节点和连线数量、保存时间及同步情况。"""
        stamps = self.service.synced_stamps()
        empty = Track(robot_config_version=0, camera=CameraRef(name="none", version=0))
        return [{"id": p.id, "name": p.name, "nodes": len(t.nodes), "edges": len(t.edges),
                 "updated_at": p.updated_at.isoformat(), "synced": stamps.get(p.id) == p.updated_at.isoformat()}
                for p in self.service.get_projects() for t in [p.tracks.get(AI_ARM, empty)]]

    @tool
    def get_project(self, project: str) -> dict:
        """按 id 或名字读取完整工程，以及链顺序和「起点名>终点名」连线名。单位：米、弧度、秒。"""
        pr = self._project(project)
        return {"project": pr.model_dump(mode="json", by_alias=True), "summary": self._summary(pr)}

    @tool
    def list_keyposes(self) -> list[dict]:
        """读取缓存关键姿态（id、名字、关节角弧度、相机位姿米）。"""
        return [k.model_dump(mode="json") for k in self.store.keyposes()]

    @tool
    def create_project(self, name: str, camera: str | None = None) -> dict:
        """新建并自动保存工程；camera 为相机名，默认当前相机，离线时用缓存 none。"""
        if camera is None:
            try:
                camera = self._status().camera.name
            except ValueError:
                camera = "none"
        cam = self.store.camera(camera)
        track = Track(camera=CameraRef(name=cam.name, version=cam.version), robot_config_version=self.store.robot_config().version)
        return self._save(Project(id=str(uuid4()), name=name, tracks={AI_ARM: track}, updated_at=datetime.now(timezone.utc)))

    @tool
    def rename_project(self, project: str, name: str) -> dict:
        """按 id 或名字给工程改名并保存。"""
        pr = self._project(project)
        pr.name = name
        return self._save(pr)

    @tool
    def delete_project(self, project: str) -> dict:
        """按 id 或名字删除工程；主控板必须在线，先删除主控板再删除本机缓存。"""
        p = self._project(project)
        self.service.delete_project(p.id, source="ai", turn_id=self.turn_id)
        return {"deleted": p.id, "name": p.name}

    @tool
    def sync_projects(self) -> dict:
        """同步本机和主控板的工程，较晚保存的版本留下；主控板必须在线。"""
        return self.service.sync_projects()

    def _pose(self, p, keypose, from_arm, q):
        if sum([keypose is not None, from_arm, q is not None]) != 1:
            raise ValueError("姿态来源必须且只能选一种：keypose、from_arm=true、q（按配置排列的弧度关节角）")
        config = self.store.robot_config()
        if keypose is not None:
            k = resolve(self.store.keyposes(), keypose, "关键姿态")
            if len(k.q) != len(config.joint_names):
                raise ValueError("VERSION_MISMATCH：关键姿态关节数与当前配置不一致")
            return k.q, k.pose
        if from_arm:
            status = self._status()
            return status.q, status.camera_pose
        if len(q) != len(config.joint_names):
            raise ValueError("VERSION_MISMATCH：q 的关节数与当前配置不一致")
        if not all(math.isfinite(v) for v in q):
            raise ValueError("q 必须是有限数值，单位弧度")
        for name, v, lo, hi in zip(config.joint_names, q, config.q_min, config.q_max):
            if not lo <= v <= hi:
                raise ValueError(f"{name} 角度 {v} 超出限位 [{lo}, {hi}] 弧度")
        return q, ArmModel(config).camera_pose(q, self.store.camera(p.camera.name))

    def _edge(self, p, ref):
        return resolve(p.edges, ref, "连线", lambda e: edge_name(p, e))

    def _target(self, p, type, target, previous=None):
        if type != "orbit":
            return None
        if target is not None:
            return resolve(p.targets, target, "目标点").id
        if previous:
            return previous
        if not p.targets:
            raise ValueError("先加一个目标点")
        return p.targets[0].id

    def _connect(self, p, start, end, type, duration, target):
        if not math.isfinite(duration) or duration <= 0:
            raise ValueError("连线时长必须大于零且有限，单位秒")
        if start.id == end.id:
            raise ValueError("不能把节点连到自己")
        if any(e.from_ == start.id or e.to == end.id for e in p.edges):
            raise ValueError("连线不符合单链规则：起点已有出线或终点已有入线")
        out = {e.from_: e.to for e in p.edges}
        cur = end.id
        for _ in range(len(p.edges) + 1):
            if cur == start.id:
                raise ValueError("连线会形成环，工程必须是一条单链")
            cur = out.get(cur)
        p.edges.append(Edge(id=str(uuid4()), from_=start.id, to=end.id, type=type, duration=duration,
                            target_id=self._target(p, type, target)))

    @tool
    def add_node(self, project: str, keypose: str | None = None, from_arm: bool = False,
                 q: list[float] | None = None, name: str | None = None, reproduce: str = "joint",
                 stop: bool = False, dwell: float = 0, append: bool = True,
                 edge_type: str = "joint", duration: float = 3.0, target: str | None = None,
                 gripper: float | None = None) -> dict:
        """添加节点；姿态来源三选一：关键姿态 id/名字、当前机械臂、按配置排列的关节角 q（弧度）。默认接到链尾，duration/dwell 为秒；orbit 的 target 用目标点 id/名字。gripper 是到这个节点时夹爪的闭合比例（0 张开，1 夹紧，不给就不控制夹爪），两个节点之间线性变化；和上一个节点同一位置（同一关键姿态）时，这条连线就是原地停留 duration 秒、只动夹爪。"""
        pr = self._project(project)
        p = self._track(pr)
        angles, pose = self._pose(p, keypose, from_arm, q)
        order = chain_order(p)
        last = (order[-1] if order else p.nodes[-1]) if p.nodes else None
        snap = lambda v: math.floor(v / 20 + 0.5) * 20
        xy = [snap(max(n.canvas_xy[0] for n in p.nodes) + 320), snap(last.canvas_xy[1])] if last else [0, 0]
        n = Node(id=str(uuid4()), name=name if name is not None else f"节点 {len(p.nodes) + 1}", q=angles,
                 pose=pose, reproduce=reproduce, stop=stop, dwell=dwell, canvas_xy=xy, gripper=gripper)
        p.nodes.append(n)
        if append and order:
            self._connect(p, order[-1], n, edge_type, duration, target)
        return self._save(pr)

    @tool
    def update_node(self, project: str, node: str, name: str | None = None, keypose: str | None = None,
                    from_arm: bool = False, q: list[float] | None = None, reproduce: str | None = None,
                    stop: bool | None = None, dwell: float | None = None, gripper: float | None = None,
                    no_gripper: bool = False) -> dict:
        """按 id/名字修改节点；q 为按配置排列的弧度关节角，dwell 为秒。未给姿态来源则保留原姿态。gripper 设夹爪闭合比例（0 张开，1 夹紧）；no_gripper 为真则这个节点不控制夹爪。"""
        pr = self._project(project)
        p = self._track(pr)
        n = resolve(p.nodes, node, "节点")
        if keypose is not None or from_arm or q is not None:
            n.q, n.pose = self._pose(p, keypose, from_arm, q)
        for field, value in [("name", name), ("reproduce", reproduce), ("stop", stop), ("dwell", dwell), ("gripper", gripper)]:
            if value is not None:
                setattr(n, field, value)
        if no_gripper:
            n.gripper = None
        return self._save(pr)

    @tool
    def remove_node(self, project: str, node: str) -> dict:
        """按 id/名字删节点，同时删除它的全部连线。"""
        pr = self._project(project)
        p = self._track(pr)
        n = resolve(p.nodes, node, "节点")
        p.nodes.remove(n)
        p.edges = [e for e in p.edges if e.from_ != n.id and e.to != n.id]
        return self._save(pr)

    @tool
    def connect_nodes(self, project: str, from_node: str, to_node: str, type: str = "joint",
                      duration: float = 3.0, target: str | None = None) -> dict:
        """连接起点 from_node 与终点 to_node（id/名字），保持单链不分叉不成环；duration 为秒，target 为目标点 id/名字。"""
        pr = self._project(project)
        p = self._track(pr)
        self._connect(p, resolve(p.nodes, from_node, "节点"), resolve(p.nodes, to_node, "节点"), type, duration, target)
        return self._save(pr)

    @tool
    def update_edge(self, project: str, edge: str, type: str | None = None,
                    duration: float | None = None, target: str | None = None) -> dict:
        """修改连线（id 或「起点名>终点名」），duration 为秒；orbit 未指定目标时用第一个目标点。"""
        pr = self._project(project)
        p = self._track(pr)
        e = self._edge(p, edge)
        if type is not None:
            e.type = type
        e.target_id = self._target(p, e.type, target, e.target_id)
        if duration is not None:
            e.duration = duration
        return self._save(pr)

    @tool
    def remove_edge(self, project: str, edge: str) -> dict:
        """按连线 id 或「起点名>终点名」删除连线，保留节点。"""
        pr = self._project(project)
        p = self._track(pr)
        p.edges.remove(self._edge(p, edge))
        return self._save(pr)

    @tool
    def add_target(self, project: str, name: str, pos: list[float]) -> dict:
        """添加目标点，pos 为底座坐标系 [x,y,z]，单位米。"""
        pr = self._project(project)
        p = self._track(pr)
        p.targets.append(Target(id=str(uuid4()), name=name, pos=pos))
        return self._save(pr)

    @tool
    def update_target(self, project: str, target: str, name: str | None = None, pos: list[float] | None = None) -> dict:
        """按 id/名字修改目标点；pos 为底座坐标系 [x,y,z]，单位米。"""
        pr = self._project(project)
        p = self._track(pr)
        t = resolve(p.targets, target, "目标点")
        if name is not None:
            t.name = name
        if pos is not None:
            t.pos = pos
        return self._save(pr)

    @tool
    def remove_target(self, project: str, target: str) -> dict:
        """按 id/名字删除目标点；引用它的连线保留，由编排检查报告缺失目标。"""
        pr = self._project(project)
        p = self._track(pr)
        p.targets.remove(resolve(p.targets, target, "目标点"))
        return self._save(pr)

    def _plan(self, p):
        try:
            status = self.service.pi_get("/api/status")
            cached = self.store.robot_config()
            if status['robot_config_version'] > cached.version:
                self.service.sync()
            else:  # another arm can bring the same version number
                board = RobotConfig.model_validate(self.service.pi_get("/api/robot_config"))
                if (board.joint_names, board.mjcf) != (cached.joint_names, cached.mjcf):
                    self.service.sync()
        except HTTPException:
            pass  # offline planning uses the cache
        return self.service.post_plan(p)

    @tool
    def split_duration(self, project: str, total: float, edges: list[str] | None = None) -> dict:
        """按一次编排检查的路径长度分配总移动时间 total（秒），每段至少 0.1 秒。edges 为空用全部连线，否则用 id/「起点名>终点名」。"""
        pr = self._project(project)
        p = self._track(pr)
        chosen = [self._edge(p, e) for e in edges] if edges else p.edges
        ids = {e.id for e in chosen}
        chosen = [e for e in p.edges if e.id in ids]
        r = self._plan(pr)
        lengths = {(iv.from_, iv.to): iv.length for iv in r.intervals}
        length = sum(lengths.get((e.from_, e.to), 0) for e in chosen)
        if not math.isfinite(total) or total <= 0 or length <= 0:
            raise ValueError("无法分配时间：总时长必须大于零，且编排结果必须有非零路径长度；请先检查工程")
        for e in chosen:
            e.duration = max(0.1, total * lengths.get((e.from_, e.to), 0) / length)
        return self._save(pr)

    @tool
    def plan_project(self, project: str) -> dict:
        """检查工程，必要时刷新主控板配置，写回拉长的时长及重算姿态并保存。返回摘要，不返回轨迹；时间为秒。"""
        pr = self._project(project)
        p = self._track(pr)
        r = self._plan(pr)
        write_back(p, r)
        summary = self._save(p)
        nodes = {n.id: n.name for n in p.nodes}
        edges = {e.id: edge_name(p, e) for e in p.edges}
        return {"ok": r.ok, "project": summary,
                "total": (len(r.trajectory.q) - 1) * r.trajectory.dt if r.trajectory else max((n.time for n in r.node_times), default=0),
                "intervals": [{"name": f"{nodes.get(iv.from_, iv.from_)}>{nodes.get(iv.to, iv.to)}", "duration": iv.duration, "min_duration": iv.min_duration} for iv in r.intervals],
                "node_times": [{"node": nodes.get(n.node_id, n.node_id), "time": n.time} for n in r.node_times],
                "issues": [{"code": i.code, "message": self._issue_message(i.message, nodes | edges), "node": nodes.get(i.node_id), "edge": edges.get(i.edge_id), "time": i.time} for i in r.issues]}

    @staticmethod
    def _issue_message(message, names):
        for identifier, name in names.items():
            message = message.replace(identifier, name)
        return message

    @tool
    def rename_keypose(self, keypose: str, name: str) -> dict:
        """按 id/名字重命名关键姿态；主控板必须在线。"""
        k = resolve(self.store.keyposes(), keypose, "关键姿态")
        k.name = name
        return self.service.put_keypose(k.id, k).model_dump(mode="json")

    @tool
    def delete_keypose(self, keypose: str) -> dict:
        """按 id/名字删除关键姿态；主控板必须在线。"""
        k = resolve(self.store.keyposes(), keypose, "关键姿态")
        self.service.delete_keypose(k.id)
        return {"deleted": k.id, "name": k.name}

    @tool
    def propose_arm_action(self, kind: str, camera: str | None = None, keypose_name: str | None = None, project: str | None = None) -> dict:
        """提出操作卡片，绝不发命令。kind：acquire_control/release_control/enable/disable/gravity_comp_on/gravity_comp_off/set_camera/save_keypose/upload/start/pause/resume/abort/ack_fault/calibrate_payload/move_to_keypose。camera 为相机名，keypose_name 为姿态名，project 为工程名/id；时间秒。需要确认的操作（含 release_control、set_camera）须用户点卡片，可 wait_proposal 等结果。"""
        return self.service.proposals.propose(self, kind, camera, keypose_name, project)

    @tool
    def list_proposals(self, limit: int = 10) -> list[dict]:
        """最近的操作卡片及执行结果，默认最近 10 张。"""
        return self.service.proposals.list(limit)

    @tool
    def open_project(self, project: str) -> dict:
        """按名字/id让发起本轮消息的网页打开工程并切到编排页；无轮次时通知所有网页。"""
        return self.service.proposals.open_project(self, project)

    @tool
    def propose_move(self, keypose: str | None = None, project: str | None = None,
                     node: str | None = None, q: list[float] | None = None) -> dict:
        """提出移动确认卡片：关键姿态名/id、工程名/id+节点名/id、按当前配置关节名顺序的关节角q（弧度）三选一。HOLD下检查整条路径，通过后等用户确认，不预计时间。"""
        return self.service.proposals.move(self, keypose, project, node, q)

    @tool
    def propose_camera_nudge(self, dx: float = 0, dy: float = 0, dz: float = 0,
                             yaw: float = 0, pitch: float = 0, roll: float = 0) -> dict:
        """提出相机微调确认卡片。相机局部X右/Y下/Z前，dx/dy/dz单位米；yaw绕Y、pitch绕X、roll绕Z，按内禀Y-X-Z顺序，单位弧度。不设幅度上限；IK和整条关节路径检查通过才出卡片。"""
        return self.service.proposals.nudge(self, dx, dy, dz, yaw, pitch, roll)

    @tool
    def propose_aim(self, project: str | None = None, target: str | None = None,
                    pos: list[float] | None = None) -> dict:
        """提出对准目标的确认卡片。工程名/id+目标点名/id，或pos底座坐标[x,y,z]（米）二选一；光心位置不变，光轴对准目标，横滚保持水平，检查通过才出卡片。"""
        return self.service.proposals.aim(self, project, target, pos)
