"""One track of a Project → PlanResult (architecture doc, "编排算法"). Runs on the Mac only."""

from __future__ import annotations

import uuid

import numpy as np
import pinocchio as pin
from scipy.interpolate import CubicSpline

from shared.contracts import (CameraProfile, CameraRef, ErrorCode, GripperKey, Interval, Issue, NodeSolution, NodeTime,
                              PlanResult, Preview, Project, RobotConfig, Section, Trajectory)
from shared.validation import ArmModel, check_joint_limits, check_trajectory
from shared.validation.trajectory_check import REST_PAD

from .canvas import Chain, order_chain
from .collision import check_indices, checker
from .paths import (R_EFF, EdgePath, MovePath, camera_tangent, edge_path, joint_samples, linear_pose, pseudo_arclength,
                    linear_targets, orbit_check, orbit_pose, orbit_targets, spline_targets, track)
from .timing import TimeLaw

SAFETY_MARGIN = 0.03  # plan with 97% of the velocity, acceleration and jerk limits
# Room left for a pause: the board slows the playback rate down on top of the path, which needs some
# acceleration and jerk to spare at every moment. Measured on the clamped cubic spline through the
# samples, as the board plays and checks it (pi/executor/motion.py SplinePath). Without it a pause
# where a minimum-time move is at its jerk limit fails both checks and faults.
PAUSE_RESERVE = 0.15  # acceleration and jerk of the spline at most 85% of the limits
PREVIEW_STEP = 0.05  # s between preview points
MAX_REFINE = 5
TYPE_NAME = {"joint": "关节运动", "linear": "直线", "spline": "平滑曲线", "orbit": "围绕目标"}
# Two nodes this close are the same place: the edge between them is a stay (the arm stands still for
# the edge's duration, e.g. while the gripper opens or closes); both nodes become stops. Measured
# poses of the arm standing still differ by far less; a real move this short would be pointless.
HOLD_Q = 0.01  # rad, largest joint difference
HOLD_LENGTH = 0.002  # m, camera pseudo-arclength (position and R_EFF × rotation)
MIN_HOLD = 0.1  # s, shortest stay an edge can be set to


def plan(project: Project, arm_id: str, config: RobotConfig, camera: CameraProfile, arm: ArmModel | None = None) -> PlanResult:
    """Plan the project's track of one arm (`arm_id`: "a" or "b") with that arm's config and camera."""
    tr = project.tracks[arm_id]
    mismatched = [Issue(code=ErrorCode.VERSION_MISMATCH, node_id=n.id,
                        message="节点关节数与当前配置不一致")
                  for n in tr.nodes if len(n.q) != len(config.joint_names)]
    if mismatched:
        return PlanResult(ok=False, issues=mismatched)
    arm = arm or ArmModel(config)
    chain, issues = order_chain(tr)
    if chain is None:
        return PlanResult(ok=False, issues=issues)

    qs, solutions, issues = _solve_nodes(chain, config, camera, arm)
    if issues:
        return PlanResult(ok=False, nodes=solutions, issues=issues)
    holds = _holds(chain, qs, arm, camera)
    chain = Chain(chain.nodes, chain.edges, frozenset(holds))
    for i in sorted(holds):
        qs[i + 1] = qs[i]  # exactly the same place: no jump when the next move starts

    node_T = [arm.camera_se3(q, camera) for q in qs]
    targets = {x.id: x.pos for x in tr.targets}
    for i, e in enumerate(chain.edges):
        why = orbit_check(node_T[i], node_T[i + 1], targets[e.target_id]) if e.type == "orbit" and i not in chain.holds else None
        if why:
            issues.append(Issue(code=ErrorCode.DEGENERATE, edge_id=e.id, message=f"连线 {e.id}（围绕目标）：{why}"))
    if issues:
        return PlanResult(ok=False, nodes=solutions, issues=issues)

    def pose_at(i: int):
        """Camera pose along edge i at progress u (for the tangents next to a spline group)."""
        e = chain.edges[i]
        if e.type == "joint":
            return lambda u: arm.camera_se3(qs[i] + u * (qs[i + 1] - qs[i]), camera)
        if e.type == "orbit":
            return lambda u: orbit_pose(node_T[i], node_T[i + 1], targets[e.target_id], u)
        return lambda u: linear_pose(node_T[i], node_T[i + 1], u)

    spline = _spline_targets(chain, node_T, pose_at)
    paths: list[EdgePath | None] = []
    for i, e in enumerate(chain.edges):
        if i in chain.holds:
            paths.append(None)
            continue
        if e.type == "joint":
            samples = joint_samples(qs[i], qs[i + 1])
        else:
            if e.type == "linear":
                poses = linear_targets(node_T[i], node_T[i + 1])
            elif e.type == "spline":
                poses = spline[i]
            else:
                poses = orbit_targets(node_T[i], node_T[i + 1], targets[e.target_id])
            samples, problem = track(arm, camera, poses, qs[i], qs[i + 1])
            if problem:
                issues.append(Issue(code=problem.code, edge_id=e.id,
                                    message=f"连线 {e.id}（{TYPE_NAME[e.type]}）：{problem.message}"))
                continue
        p = edge_path(arm, camera, samples)
        if p is None:
            issues.append(Issue(code=ErrorCode.DEGENERATE, edge_id=e.id,
                                message=f"连线 {e.id} 两头的相机位姿几乎一样，但关节角不同（冗余关节转了），没法原地停留；"
                                        "对后一个节点点「用当前姿态更新」或改成「按相机位姿」复现"))
            continue
        paths.append(p)
    if issues:
        return PlanResult(ok=False, nodes=solutions, issues=issues)

    dt = 1.0 / config.sample_rate
    q_traj: list[np.ndarray] = []
    sections: list[Section] = []
    intervals: list[Interval] = []
    node_times: list[NodeTime] = []
    edge_spans: list[tuple[str, float, float]] = []  # edge id, start and end time on the trajectory

    def dwell(i: int) -> None:
        n = chain.nodes[i]
        steps = int(round(n.dwell / dt)) if chain.is_stop(i) else 0
        if steps <= 0:
            return
        if not q_traj:
            q_traj.append(qs[i])
        start = len(q_traj) - 1
        q_traj.extend([qs[i]] * steps)
        sections.append(Section(kind="dwell", start_index=start, end_index=len(q_traj) - 1,
                                start_node=n.id, end_node=n.id))

    node_times.append(NodeTime(node_id=chain.nodes[0].id, time=0.0))
    dwell(0)
    for a, b in _moves(chain):
        if b == a + 1 and a in chain.holds:  # stay in place for the edge's duration
            e = chain.edges[a]
            steps = max(1, int(round(e.duration / dt)))
            if not q_traj:
                q_traj.append(qs[a])
            start = len(q_traj) - 1
            q_traj.extend([qs[a]] * steps)
            sections.append(Section(kind="dwell", start_index=start, end_index=len(q_traj) - 1,
                                    start_node=chain.nodes[a].id, end_node=chain.nodes[b].id))
            intervals.append(Interval(from_=e.from_, to=e.to, duration=steps * dt, min_duration=MIN_HOLD, length=0.0))
            node_times.append(NodeTime(node_id=e.to, time=float(len(q_traj) - 1) * dt))
            edge_spans.append((e.id, start * dt, (len(q_traj) - 1) * dt))
            dwell(b)
            continue
        edges = chain.edges[a:b]
        move_paths = paths[a:b]
        path = MovePath(move_paths, [x.type == "spline" and y.type == "spline" for x, y in zip(edges[:-1], edges[1:])])
        node_s = path.node_s
        durations = np.array([e.duration for e in edges])
        k = _min_scale(path, node_s, durations, config, dt)
        final = durations * max(k, 1.0)
        n_steps = int(np.ceil(final.sum() / dt - 1e-9))
        final *= n_steps * dt / final.sum()  # whole samples; at most one sample longer
        law = TimeLaw(node_s, final)
        q_move = path(law(np.arange(n_steps + 1) * dt)[0])
        start = len(q_traj) - 1 if q_traj else 0
        q_traj.extend(q_move[1:] if q_traj else q_move)
        sections.append(Section(kind="move", start_index=start, end_index=len(q_traj) - 1,
                                start_node=chain.nodes[a].id, end_node=chain.nodes[b].id))
        t0 = start * dt
        for j, e in enumerate(edges):
            intervals.append(Interval(from_=e.from_, to=e.to, duration=float(final[j]),
                                      min_duration=float(durations[j] * k), length=float(move_paths[j].length)))
            node_times.append(NodeTime(node_id=e.to, time=float(t0 + law.T[j + 1])))
            edge_spans.append((e.id, float(t0 + law.T[j]), float(t0 + law.T[j + 1])))
        dwell(b)

    q_arr = np.asarray(q_traj)
    traj = Trajectory(id=str(uuid.uuid4()), project_id=project.id, robot_config_version=config.version,
                      camera=CameraRef(name=camera.name, version=camera.version), dt=dt,
                      q=q_arr.tolist(), sections=sections, gripper=_gripper_keys(chain, node_times, sections, dt))
    v = check_trajectory(traj, config, camera, arm)
    if v:
        issues.append(Issue(code=v.code, message=v.message, time=v.time))
    node_idx = {int(round(nt.time / dt)): nt.node_id for nt in node_times}
    hit = checker(config).check(q_arr, check_indices(len(q_arr), dt, node_idx))
    if hit:
        t = hit.index * dt
        node_id = node_idx.get(hit.index)
        edge_id = None if node_id else next((e for e, a, b in edge_spans if a - 1e-9 <= t <= b + 1e-9), None)
        issues.append(Issue(code=ErrorCode.COLLISION, message=hit.message(dt), time=t, node_id=node_id, edge_id=edge_id))
    return PlanResult(ok=not issues, trajectory=None if issues else traj, intervals=intervals,
                      node_times=node_times, nodes=solutions, preview=_preview(q_arr, dt, arm, camera),
                      issues=issues)


def _gripper_keys(chain: Chain, node_times: list[NodeTime], sections: list[Section], dt: float) -> list[GripperKey]:
    """The nodes' gripper closures on the trajectory's time (Node.gripper): a node that sets it is
    reached at its arrival, or, when it is a stop with a dwell, at the end of the dwell (from the
    previous value at its arrival). Between keys it changes linearly, so on a stay (two nodes at the
    same place) it opens or closes in place over the stay. Nodes that do not set it are passed over."""
    arrive = {nt.node_id: nt.time for nt in node_times}
    # a node's own dwell; a stay is a dwell section between two nodes and is not one
    leave = {s.start_node: s.end_index * dt for s in sections if s.kind == "dwell" and s.start_node == s.end_node}
    keys: list[GripperKey] = []
    for n in chain.nodes:
        if n.gripper is None:
            continue
        t = arrive[n.id]
        if n.id in leave and leave[n.id] > t:
            if keys:
                keys.append(GripperKey(time=t, closure=keys[-1].closure))
            t = leave[n.id]
        keys.append(GripperKey(time=t, closure=n.gripper))
    return keys


def _holds(chain: Chain, qs, arm: ArmModel, camera: CameraProfile) -> set[int]:
    """Edges whose two nodes are the same place (HOLD_Q, HOLD_LENGTH)."""
    out = set()
    for i in range(len(chain.edges)):
        a, b = np.asarray(qs[i]), np.asarray(qs[i + 1])
        if np.max(np.abs(a - b)) > HOLD_Q:
            continue
        if pseudo_arclength(arm, camera, np.array([a, b]))[-1] <= HOLD_LENGTH:
            out.add(i)
    return out


def _solve_nodes(chain: Chain, config: RobotConfig, camera: CameraProfile, arm: ArmModel):
    """q of every node: as stored (joint) or by IK from the previous node (pose)."""
    qs, sols, issues = [], [], []
    for i, n in enumerate(chain.nodes):
        if n.reproduce == "joint":
            q = np.asarray(n.q, dtype=float)
            pose = arm.camera_pose(q, camera)
        else:
            seed = qs[i - 1] if i > 0 and len(qs) == i else n.q
            r = arm.solve_ik(n.pose, seed, camera)
            if not r.ok:
                issues.append(Issue(code=ErrorCode.UNREACHABLE, node_id=n.id,
                                    message=f"节点 {n.name} 的相机位姿到不了（差 {r.pos_err * 1000:.1f} mm）"))
                continue
            q, pose = np.asarray(r.q), n.pose
        qs.append(q)
        sols.append(NodeSolution(node_id=n.id, q=q.tolist(), pose=pose))
        v = check_joint_limits(q, config)
        if v:
            issues.append(Issue(code=v.code, node_id=n.id, message=f"节点 {n.name}：{v.message}"))
        z = arm.camera_se3(q, camera).translation[2]
        if z < config.workspace.z_min:
            issues.append(Issue(code=ErrorCode.WORKSPACE, node_id=n.id,
                                message=f"节点 {n.name} 相机光心高度 {z:.3f} m，低于下限 {config.workspace.z_min:.3f} m"))
    return qs, sols, issues


def _spline_targets(chain: Chain, node_T, pose_at) -> dict[int, list]:
    """Camera poses of every spline edge, planned per group of consecutive spline edges."""
    out: dict[int, list] = {}
    i, n = 0, len(chain.edges)
    while i < n:
        if chain.edges[i].type != "spline":
            i += 1
            continue
        j = i
        while j + 1 < n and chain.edges[j + 1].type == "spline":
            j += 1
        # an end next to another edge type through a pass-through node takes that edge's direction
        t0 = (camera_tangent(pose_at(i - 1), at_end=True)
              if i > 0 and not chain.is_stop(i) else None)
        t1 = (camera_tangent(pose_at(j + 1), at_end=False)
              if j + 1 < n and not chain.is_stop(j + 1) else None)
        for k, targets in enumerate(spline_targets(node_T[i:j + 2], t0, t1)):
            out[i + k] = targets
        i = j + 1
    return out


def _moves(chain: Chain) -> list[tuple[int, int]]:
    """(first node, last node) of every move: the runs between stop nodes."""
    stops = [i for i in range(len(chain.nodes)) if chain.is_stop(i)]
    return list(zip(stops[:-1], stops[1:]))


def _min_scale(path: MovePath, node_s, durations, config: RobotConfig, dt: float) -> float:
    """Smallest k such that durations × k keep within (1 − margin) × limits. The analytic
    k is exact for the continuous curve; the finite differences differ a little at coarse
    sampling, so it is checked and nudged up a few times."""
    k = _scale(path, node_s, durations, config, dt)
    for _ in range(MAX_REFINE):
        r = _scale(path, node_s, durations * k, config, dt)
        if r <= 1.0:
            break
        k *= r * (1.0 + 1e-3)
    return k


def _scale(path: MovePath, node_s, durations, config: RobotConfig, dt: float) -> float:
    """k = max(velocity ratio, √acceleration ratio, ∛jerk ratio) against (1 − margin) × limits,
    measured the same way the trajectory check does (finite differences, at rest at both ends)."""
    law = TimeLaw(node_s, durations)
    t = np.append(np.arange(0.0, law.T[-1], dt), law.T[-1])
    q = path(law(t)[0])
    q = np.vstack([np.repeat(q[:1], REST_PAD, 0), q, np.repeat(q[-1:], REST_PAD, 0)])
    vel = np.diff(q, axis=0) / dt
    acc = np.diff(vel, axis=0) / dt
    jerk = np.diff(acc, axis=0) / dt
    keep = 1.0 - SAFETY_MARGIN
    rv = np.max(np.abs(vel) / (keep * np.asarray(config.v_max)))
    ra = np.max(np.abs(acc) / (keep * np.asarray(config.a_max)))
    rj = np.max(np.abs(jerk) / (keep * np.asarray(config.j_max)))
    # the spline the board plays, its acceleration and jerk are a little above the finite differences
    c = CubicSpline(np.arange(len(q)) * dt, q, axis=0, bc_type=((1, np.zeros(q.shape[1])), (1, np.zeros(q.shape[1])))).c
    a3 = c[0]
    spline_acc = np.maximum(np.abs(2 * c[1]), np.abs(6 * a3 * dt + 2 * c[1])).max(axis=0)
    spline_jerk = np.abs(6 * a3).max(axis=0)
    room = 1.0 - PAUSE_RESERVE
    ra = max(ra, float(np.max(spline_acc / (room * np.asarray(config.a_max)))))
    rj = max(rj, float(np.max(spline_jerk / (room * np.asarray(config.j_max)))))
    return float(max(rv, np.sqrt(ra), np.cbrt(rj)))


def _preview(q: np.ndarray, dt: float, arm: ArmModel, camera: CameraProfile) -> Preview:
    step = max(1, int(round(PREVIEW_STEP / dt)))
    idx = list(range(0, len(q), step))
    if idx[-1] != len(q) - 1:
        idx.append(len(q) - 1)
    poses = [arm.camera_se3(q[i], camera) for i in idx]
    pts = [[float(x) for x in p.translation] for p in poses]
    speeds = []
    for j in range(len(idx)):
        if j + 1 == len(idx):
            speeds.append(0.0)
            continue
        a, b = poses[j], poses[j + 1]
        dp = np.linalg.norm(b.translation - a.translation)
        dth = np.linalg.norm(pin.log3(a.rotation.T @ b.rotation))
        speeds.append(float(np.hypot(dp, R_EFF * dth) / ((idx[j + 1] - idx[j]) * dt)))
    return Preview(points=pts, speeds=speeds)
