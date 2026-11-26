"""Paths of the edges (architecture doc, "编排算法" steps 3 and 4).

Every edge becomes dense samples of joint angles and camera poses from its start node to its
end node. The samples are then put on the camera's pseudo-arclength
    Δs = √(Δp² + (R_EFF · Δθ)²)
and joined into a smooth q(s) per edge.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pinocchio as pin
from scipy.interpolate import CubicSpline
from scipy.spatial.transform import Rotation, RotationSpline

from shared.contracts import CameraProfile, ErrorCode
from shared.validation import ArmModel, pose_to_se3

R_EFF = 0.4  # m per rad: turning the camera 1 rad counts as moving 0.4 m
JOINT_STEP = 0.004  # rad, largest joint change between two samples of a joint edge
MIN_SAMPLES = 60
MIN_LENGTH = 1e-4  # m, shorter edges are DEGENERATE
CART_STEP = 0.002  # m of pseudo-arclength between two IK samples of a Cartesian edge
JUMP_MAX = 0.1  # rad, a bigger change of any joint between two IK samples is a JOINT_JUMP
SING_MIN = 0.005  # smallest singular value of the tool0 Jacobian below which a pose is SINGULAR
NODE_MATCH = 1e-3  # rad, IK along the path must arrive at the end node's own joint angles
TRACK_ITER = 30
TRACK_POS_TOL = 1e-7  # m
TRACK_ROT_TOL = 1e-6  # rad
TRACK_DAMPING = 1e-10
# Arms with more than 6 joints (P7) reach a camera pose with a whole family of joint angles. Along
# a Cartesian edge the IK also pulls the joints, inside that family, towards the joint line from
# the start node to the end node, so it arrives at the end node's own angles. The line is eased in
# and out (slope, curvature and its rate all zero at both nodes), so at a node the route passes
# through the pull adds no kink of its own. The joint curvature can still differ a little on the
# two sides of such a node (each edge is fitted on its own): short spline durations through one
# may then hit the jerk limit.
NULL_STEP = 0.025  # rad, largest pull of one IK iteration (well below JUMP_MAX)
NULL_TOL = 1e-6  # rad, the pull counts as settled below this


@dataclass
class EdgePath:
    """q(s) of one edge, s from 0 to length (pseudo-arclength, m)."""

    length: float
    q_of_s: CubicSpline
    s: np.ndarray  # knots
    q: np.ndarray  # knot joint angles

    def __call__(self, s) -> np.ndarray:
        return self.q_of_s(np.clip(s, 0.0, self.length))


def pseudo_arclength(arm: ArmModel, camera: CameraProfile, qs: np.ndarray) -> np.ndarray:
    """Cumulative pseudo-arclength of the camera along joint samples, starting at 0."""
    poses = [arm.camera_se3(q, camera) for q in qs]
    ds = [0.0]
    for a, b in zip(poses[:-1], poses[1:]):
        dp = np.linalg.norm(b.translation - a.translation)
        dth = np.linalg.norm(pin.log3(a.rotation.T @ b.rotation))
        ds.append(np.hypot(dp, R_EFF * dth))
    return np.cumsum(ds)


def joint_samples(q_a, q_b) -> np.ndarray:
    """Straight line in joint space."""
    q_a, q_b = np.asarray(q_a, float), np.asarray(q_b, float)
    n = max(MIN_SAMPLES, int(np.ceil(np.max(np.abs(q_b - q_a)) / JOINT_STEP)) + 1)
    u = np.linspace(0.0, 1.0, n)[:, None]
    return q_a + u * (q_b - q_a)


@dataclass
class PathProblem:
    code: ErrorCode
    message: str


def linear_pose(a: pin.SE3, b: pin.SE3, u: float) -> pin.SE3:
    """Optical centre on a straight line, orientation by SLERP, both by the same progress u."""
    w = pin.log3(a.rotation.T @ b.rotation)
    return pin.SE3(a.rotation @ pin.exp3(u * w), (1 - u) * a.translation + u * b.translation)


def linear_targets(a: pin.SE3, b: pin.SE3) -> list[pin.SE3]:
    n = max(MIN_SAMPLES, int(np.ceil(pseudo_dist(a, b) / CART_STEP)) + 1)
    return [linear_pose(a, b, u) for u in np.linspace(0.0, 1.0, n)]


def pseudo_dist(a: pin.SE3, b: pin.SE3) -> float:
    return float(np.hypot(np.linalg.norm(b.translation - a.translation),
                          R_EFF * np.linalg.norm(pin.log3(a.rotation.T @ b.rotation))))


def camera_tangent(pose_at, at_end: bool) -> np.ndarray:
    """d(optical centre)/ds of an edge at one of its ends, from its pose function pose_at(u)."""
    u0, u1 = (1.0 - 1e-3, 1.0) if at_end else (0.0, 1e-3)
    a, b = pose_at(u0), pose_at(u1)
    return (b.translation - a.translation) / max(pseudo_dist(a, b), 1e-12)


def spline_targets(poses: list[pin.SE3], start_tangent, end_tangent) -> list[list[pin.SE3]]:
    """Camera poses along one group of consecutive spline edges: a cubic spline of the optical
    centre and a RotationSpline of the orientation through every node, both on the chord
    pseudo-arclength. An end next to another edge type takes that edge's tangent direction;
    an end at a stop or at the chain end is free (natural)."""
    sigma = np.concatenate([[0.0], np.cumsum([pseudo_dist(a, b) for a, b in zip(poses[:-1], poses[1:])])])
    bc = tuple((2, np.zeros(3)) if t is None else (1, np.asarray(t)) for t in (start_tangent, end_tangent))
    pos = CubicSpline(sigma, np.array([p.translation for p in poses]), axis=0, bc_type=bc)
    rot = RotationSpline(sigma, Rotation.from_matrix(np.array([p.rotation for p in poses])))
    out = []
    for k in range(len(poses) - 1):
        n = max(MIN_SAMPLES, int(np.ceil((sigma[k + 1] - sigma[k]) / CART_STEP)) + 1)
        sg = np.linspace(sigma[k], sigma[k + 1], n)
        R, P = rot(sg).as_matrix(), pos(sg)
        R[0], R[-1], P[0], P[-1] = poses[k].rotation, poses[k + 1].rotation, poses[k].translation, poses[k + 1].translation
        out.append([pin.SE3(r, p) for r, p in zip(R, P)])
    return out


ORBIT_MIN_RADIUS = 0.02  # m, the camera must be at least this far from the orbit target
ORBIT_MAX_ELEVATION = 1.4  # rad, above this the camera is (nearly) straight above or below the target
UP = np.array([0.0, 0.0, 1.0])


def look_at(pos, target) -> np.ndarray:
    """Level camera rotation: +Z towards the target, +X right, +Y down."""
    z = target - pos
    z = z / np.linalg.norm(z)
    x = np.cross(z, UP)
    x /= np.linalg.norm(x)
    return np.column_stack([x, np.cross(z, x), z])


def _spherical(p, c) -> tuple[float, float, float]:
    d = p - c
    r = float(np.linalg.norm(d))
    return r, float(np.arctan2(d[1], d[0])), float(np.arcsin(np.clip(d[2] / max(r, 1e-12), -1, 1)))


def orbit_check(a: pin.SE3, b: pin.SE3, target) -> str | None:
    """Why an orbit between these poses is not defined, or None."""
    c = np.asarray(target, dtype=float)
    for p in (a.translation, b.translation):
        r, _, el = _spherical(p, c)
        if r < ORBIT_MIN_RADIUS:
            return f"相机离目标点不到 {ORBIT_MIN_RADIUS * 100:.0f} cm"
        if abs(el) > ORBIT_MAX_ELEVATION:
            return "相机几乎在目标点正上方或正下方，绕的方向不确定"
    return None


def orbit_pose(a: pin.SE3, b: pin.SE3, target, u: float) -> pin.SE3:
    """Around the target: radius, azimuth (the shorter way) and elevation change linearly with u.
    The camera aims at the target; the difference between each end node's own orientation and
    aiming straight at the target (framing offset, roll) changes linearly from start to end."""
    c = np.asarray(target, dtype=float)
    ra, aza, ela = _spherical(a.translation, c)
    rb, azb, elb = _spherical(b.translation, c)
    daz = (azb - aza + np.pi) % (2 * np.pi) - np.pi
    r, az, el = ra + u * (rb - ra), aza + u * daz, ela + u * (elb - ela)
    p = c + r * np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
    da = look_at(a.translation, c).T @ a.rotation
    db = look_at(b.translation, c).T @ b.rotation
    return pin.SE3(look_at(p, c) @ da @ pin.exp3(u * pin.log3(da.T @ db)), p)


def orbit_targets(a: pin.SE3, b: pin.SE3, target) -> list[pin.SE3]:
    coarse = [orbit_pose(a, b, target, u) for u in np.linspace(0.0, 1.0, 21)]
    length = sum(pseudo_dist(x, y) for x, y in zip(coarse[:-1], coarse[1:]))
    n = max(MIN_SAMPLES, int(np.ceil(length / CART_STEP)) + 1)
    return [orbit_pose(a, b, target, u) for u in np.linspace(0.0, 1.0, n)]


def track(arm: ArmModel, camera: CameraProfile, targets: list[pin.SE3], q_start, q_end) -> tuple[np.ndarray, PathProblem | None]:
    """Joint angles along camera poses, each IK started from the previous answer. Fails on
    an unreachable pose, a joint jump, a near-singular pose, or arriving at other joint angles
    than the end node's own. Arms with more than 6 joints go through _track_redundant."""
    if arm.model.nv > 6:
        return _track_redundant(arm, camera, targets, q_start, q_end)
    cam_inv = pose_to_se3(camera.tool0_to_camera).inverse()
    q = np.asarray(q_start, dtype=float)
    out = [q]
    n = len(targets)
    for i, target in enumerate(targets[1:], start=1):
        goal = target * cam_inv
        prev = q
        for _ in range(TRACK_ITER):
            err = pin.log6(arm.tool0_se3(q).inverse() * goal).vector
            if np.linalg.norm(err[:3]) < TRACK_POS_TOL and np.linalg.norm(err[3:]) < TRACK_ROT_TOL:
                break
            pin.computeJointJacobians(arm.model, arm.data, q)
            jac = pin.getFrameJacobian(arm.model, arm.data, arm.tool0_id, pin.LOCAL)
            q = pin.integrate(arm.model, q, jac.T @ np.linalg.solve(jac @ jac.T + TRACK_DAMPING * np.eye(6), err))
        else:
            return np.array(out), PathProblem(ErrorCode.UNREACHABLE, f"走到 {100 * i / (n - 1):.0f}% 处相机位姿到不了")
        jump = np.max(np.abs(q - prev))
        if jump > JUMP_MAX:
            return np.array(out), PathProblem(ErrorCode.JOINT_JUMP,
                                              f"走到 {100 * i / (n - 1):.0f}% 处关节角突变 {jump:.2f} rad")
        pin.computeJointJacobians(arm.model, arm.data, q)
        jac = pin.getFrameJacobian(arm.model, arm.data, arm.tool0_id, pin.LOCAL)
        if np.linalg.svd(jac, compute_uv=False)[-1] < SING_MIN:
            return np.array(out), PathProblem(ErrorCode.SINGULAR, f"走到 {100 * i / (n - 1):.0f}% 处接近奇异位形")
        out.append(q)
    qs = np.array(out)
    if np.max(np.abs(qs[-1] - np.asarray(q_end))) > NODE_MATCH:
        return qs, PathProblem(ErrorCode.JOINT_JUMP, "沿路线走到终点时的关节角和终点节点自己的不一样（逆运动学换了一组解）")
    return qs, None


def _track_redundant(arm: ArmModel, camera: CameraProfile, targets: list[pin.SE3], q_start,
                     q_end) -> tuple[np.ndarray, PathProblem | None]:
    """track() for more than 6 joints. If the start node's side runs into a problem, the same
    route is also tried from the end node back (the pull may settle on another family of joint
    angles); the reversed answer must pass the same checks as a forward run, the end node's
    singularity included, else the first problem stands."""
    qs, problem = _track_pull(arm, camera, targets, q_start, q_end)
    if problem is None:
        return qs, None
    back, back_problem = _track_pull(arm, camera, targets[::-1], q_end, q_start)
    if back_problem is None and not _singular(arm, back[0]):  # a forward run checks the end node too
        return back[::-1].copy(), None
    return qs, problem


def _singular(arm: ArmModel, q) -> bool:
    pin.computeJointJacobians(arm.model, arm.data, q)
    jac = pin.getFrameJacobian(arm.model, arm.data, arm.tool0_id, pin.LOCAL)
    return np.linalg.svd(jac, compute_uv=False)[-1] < SING_MIN


def _track_pull(arm: ArmModel, camera: CameraProfile, targets: list[pin.SE3], q_start,
                q_end) -> tuple[np.ndarray, PathProblem | None]:
    """IK along the camera poses that also pulls the joints, without moving the camera, towards
    the joint line from q_start to q_end (eased in and out, at most NULL_STEP per iteration; the
    last TRACK_ITER iterations only settle the camera pose). Same checks as track()."""
    cam_inv = pose_to_se3(camera.tool0_to_camera).inverse()
    q_a, q_b = np.asarray(q_start, dtype=float), np.asarray(q_end, dtype=float)
    q = q_a
    out = [q]
    n = len(targets)
    for i, target in enumerate(targets[1:], start=1):
        goal = target * cam_inv
        u = i / (n - 1)
        ref = q_a + (q_b - q_a) * (u ** 4 * (35 + u * (-84 + u * (70 - 20 * u))))  # where the joints should be here
        prev = q
        for it in range(2 * TRACK_ITER):
            err = pin.log6(arm.tool0_se3(q).inverse() * goal).vector
            reached = np.linalg.norm(err[:3]) < TRACK_POS_TOL and np.linalg.norm(err[3:]) < TRACK_ROT_TOL
            pin.computeJointJacobians(arm.model, arm.data, q)
            jac = pin.getFrameJacobian(arm.model, arm.data, arm.tool0_id, pin.LOCAL)
            jinv = jac.T @ np.linalg.inv(jac @ jac.T + TRACK_DAMPING * np.eye(6))
            pull = np.zeros_like(q)
            if it < TRACK_ITER:  # the part of (ref - q) that leaves the camera where it is
                d = ref - q
                pull = d - jinv @ (jac @ d)
                pull *= min(1.0, NULL_STEP / max(float(np.max(np.abs(pull))), 1e-12))
            if reached and np.max(np.abs(pull)) < NULL_TOL:
                break
            q = pin.integrate(arm.model, q, jinv @ err + pull)
        else:
            return np.array(out), PathProblem(ErrorCode.UNREACHABLE, f"走到 {100 * i / (n - 1):.0f}% 处相机位姿到不了")
        jump = np.max(np.abs(q - prev))
        if jump > JUMP_MAX:
            return np.array(out), PathProblem(ErrorCode.JOINT_JUMP,
                                              f"走到 {100 * i / (n - 1):.0f}% 处关节角突变 {jump:.2f} rad")
        pin.computeJointJacobians(arm.model, arm.data, q)
        jac = pin.getFrameJacobian(arm.model, arm.data, arm.tool0_id, pin.LOCAL)
        if np.linalg.svd(jac, compute_uv=False)[-1] < SING_MIN:
            return np.array(out), PathProblem(ErrorCode.SINGULAR, f"走到 {100 * i / (n - 1):.0f}% 处接近奇异位形")
        out.append(q)
    qs = np.array(out)
    if np.max(np.abs(qs[-1] - q_b)) > NODE_MATCH:
        return qs, PathProblem(ErrorCode.JOINT_JUMP, "沿路线走到终点时的关节角和终点节点自己的不一样（逆运动学换了一组解）")
    return qs, None


def edge_path(arm: ArmModel, camera: CameraProfile, qs: np.ndarray) -> EdgePath | None:
    """q(s) through the samples; None when the camera hardly moves (DEGENERATE)."""
    s = pseudo_arclength(arm, camera, qs)
    if s[-1] < MIN_LENGTH:
        return None
    keep = np.concatenate([[True], np.diff(s) > 1e-9])  # s must strictly increase
    s, qs = s[keep], qs[keep]
    return EdgePath(float(s[-1]), CubicSpline(s, qs, axis=0), s, qs)


BLEND_FRACTION = 0.2  # corner window: this share of the shorter neighbouring edge …
BLEND_MAX = 0.05  # … but at most this, m (pseudo-arclength), on each side of the node


def _quintic(tau: np.ndarray, h: float, p0, v0, a0, p1, v1, a1) -> np.ndarray:
    """Quintic Hermite on τ ∈ [0, 1] over length h, matching position, slope and curvature."""
    t = tau[:, None]
    t3, t4, t5 = t**3, t**4, t**5
    return ((1 - 10 * t3 + 15 * t4 - 6 * t5) * p0 + (t - 6 * t3 + 8 * t4 - 3 * t5) * h * v0
            + (0.5 * t**2 - 1.5 * t3 + 1.5 * t4 - 0.5 * t5) * h**2 * a0
            + (0.5 * t3 - t4 + 0.5 * t5) * h**2 * a1 + (-4 * t3 + 7 * t4 - 3 * t5) * h * v1
            + (10 * t3 - 15 * t4 + 6 * t5) * p1)


class MovePath:
    """q(s) of one move (stop node to stop node): the edges end to end on one pseudo-arclength,
    with a joint-space quintic in place of every corner at a pass-through node, so q, dq/ds and
    d²q/ds² are continuous (architecture doc, "编排算法" step 3, 拐角过渡)."""

    def __init__(self, paths: list[EdgePath], smooth_joins: list[bool]):
        """smooth_joins[i]: the join between paths[i] and paths[i + 1] needs no blend (spline–spline)."""
        self.paths = paths
        self.n = paths[0].q_of_s(0).size
        self.node_s = np.concatenate([[0.0], np.cumsum([p.length for p in paths])])
        self.blends = []  # (s_a, s_b, p0, v0, a0, p1, v1, a1)
        for i in range(len(paths) - 1):
            if smooth_joins[i]:
                continue
            a, b = paths[i], paths[i + 1]
            d = min(BLEND_FRACTION * min(a.length, b.length), BLEND_MAX)
            sa, sb = a.length - d, d
            end = [a.q_of_s(sa, nu) for nu in (0, 1, 2)]
            start = [b.q_of_s(sb, nu) for nu in (0, 1, 2)]
            self.blends.append((self.node_s[i + 1] - d, self.node_s[i + 1] + d, *end, *start))

    @property
    def length(self) -> float:
        return float(self.node_s[-1])

    def __call__(self, s) -> np.ndarray:
        s = np.clip(np.asarray(s, dtype=float), 0.0, self.length)
        e = np.clip(np.searchsorted(self.node_s, s, side="right") - 1, 0, len(self.paths) - 1)
        q = np.empty((len(s), self.n))
        for j, p in enumerate(self.paths):
            m = e == j
            q[m] = p(s[m] - self.node_s[j])
        for sa, sb, p0, v0, a0, p1, v1, a1 in self.blends:
            m = (s > sa) & (s < sb)
            if m.any():
                h = sb - sa
                q[m] = _quintic((s[m] - sa) / h, h, p0, v0, a0, p1, v1, a1)
        return q
