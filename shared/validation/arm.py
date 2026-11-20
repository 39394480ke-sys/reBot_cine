"""Arm model on Pinocchio: forward/inverse kinematics and gravity torque, camera included.

Only Pinocchio and NumPy are used here, so the Raspberry Pi can import it too.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pinocchio as pin

from shared.contracts import CameraProfile, Pose, Quat, RobotConfig

ROBOT_DIR = Path(__file__).resolve().parents[1] / "robot"
TOOL0 = "tool0"
# Payload fit: joints whose static friction gets a constant per run of poses where they stay put,
# and how far (rad) a joint may differ between two poses and still count as not moved.
FRICTION_CONST_JOINTS = (1, 2)
FRICTION_RUN_TOL = 0.02


def pose_to_se3(pose: Pose) -> pin.SE3:
    q = pose.quat
    rot = pin.Quaternion(q.w, q.x, q.y, q.z).normalized().toRotationMatrix()
    return pin.SE3(rot, np.asarray(pose.pos, dtype=float))


def se3_to_pose(t: pin.SE3) -> Pose:
    c = pin.Quaternion(t.rotation).coeffs()  # x, y, z, w
    return Pose(
        pos=[float(v) for v in t.translation],
        quat=Quat(w=float(c[3]), x=float(c[0]), y=float(c[1]), z=float(c[2])),
    )


@dataclass
class IKResult:
    q: list[float]
    ok: bool
    pos_err: float  # m
    rot_err: float  # rad


class ArmModel:
    """One arm model, built from RobotConfig.urdf. Not thread-safe: one instance per thread."""

    # IK settings (damped least squares, same approach as control_py's CLIK)
    IK_MAX_ITER = 300
    IK_POS_TOL = 1e-4  # m
    IK_ROT_TOL = 1e-3  # rad
    IK_DAMPING = 1e-6

    def __init__(self, config: RobotConfig, robot_dir: Path = ROBOT_DIR):
        self.config = config
        self.model = pin.buildModelFromUrdf(str(robot_dir / config.urdf))
        self.data = self.model.createData()
        names = list(self.model.names)[1:]
        if names != config.joint_names:
            raise ValueError(f"URDF joints {names} do not match RobotConfig.joint_names")
        self.tool0_id = self.model.getFrameId(TOOL0)
        self.tool_joint_id = self.model.frames[self.tool0_id].parentJoint
        self.q_min = np.asarray(config.q_min, dtype=float)
        self.q_max = np.asarray(config.q_max, dtype=float)

    # ── forward kinematics ──────────────────────────────────────────────

    def tool0_se3(self, q) -> pin.SE3:
        pin.framesForwardKinematics(self.model, self.data, np.asarray(q, dtype=float))
        return self.data.oMf[self.tool0_id].copy()

    def camera_se3(self, q, camera: CameraProfile) -> pin.SE3:
        return self.tool0_se3(q) * pose_to_se3(camera.tool0_to_camera)

    def camera_pose(self, q, camera: CameraProfile) -> Pose:
        return se3_to_pose(self.camera_se3(q, camera))

    # ── inverse kinematics ──────────────────────────────────────────────

    def solve_ik(self, target: Pose, q_seed, camera: CameraProfile) -> IKResult:
        """Joint angles that put the camera optical centre at `target`, starting from q_seed."""
        goal = pose_to_se3(target) * pose_to_se3(camera.tool0_to_camera).inverse()
        q = np.clip(np.asarray(q_seed, dtype=float), self.q_min, self.q_max)
        err = self._ik_error(q, goal)
        for _ in range(self.IK_MAX_ITER):
            if self._converged(err):
                break
            pin.computeJointJacobians(self.model, self.data, q)
            jac = pin.getFrameJacobian(self.model, self.data, self.tool0_id, pin.LOCAL)
            lam = self.IK_DAMPING * max(1.0, float(np.linalg.norm(err)) * 10.0)
            dq = jac.T @ np.linalg.solve(jac @ jac.T + lam * np.eye(6), err)
            # backtracking line search, at most 4 halvings
            step = 1.0
            for _ in range(5):
                q_new = np.clip(pin.integrate(self.model, q, step * dq), self.q_min, self.q_max)
                err_new = self._ik_error(q_new, goal)
                if np.linalg.norm(err_new) < np.linalg.norm(err):
                    q, err = q_new, err_new
                    break
                step *= 0.5
            else:
                break  # no progress
        return IKResult(
            q=[float(v) for v in q],
            ok=self._converged(err),
            pos_err=float(np.linalg.norm(err[:3])),
            rot_err=float(np.linalg.norm(err[3:])),
        )

    def _ik_error(self, q, goal: pin.SE3) -> np.ndarray:
        return pin.log6(self.tool0_se3(q).inverse() * goal).vector

    def _converged(self, err: np.ndarray) -> bool:
        return np.linalg.norm(err[:3]) < self.IK_POS_TOL and np.linalg.norm(err[3:]) < self.IK_ROT_TOL

    # ── gravity ─────────────────────────────────────────────────────────

    def gravity_torque(self, q, camera: CameraProfile) -> list[float]:
        """Torque that holds the arm and the camera still at q, N·m per joint."""
        q = np.asarray(q, dtype=float)
        tau = pin.computeGeneralizedGravity(self.model, self.data, q).copy()
        if camera.mass > 0:
            tau += self._payload_jacobian(q, camera.com).T @ (-camera.mass * self.model.gravity.linear)
        return [float(v) for v in tau]

    def arm_gravity_torque(self, q) -> list[float]:
        """Torque that holds the arm alone (no camera) still at q, N·m per joint."""
        return [float(v) for v in pin.computeGeneralizedGravity(self.model, self.data, np.asarray(q, dtype=float))]

    def payload_regressor(self, q) -> np.ndarray:
        """n×4 matrix Y: holding torque of a payload = Y @ [m, m·cx, m·cy, m·cz], com in tool0."""
        q = np.asarray(q, dtype=float)
        pin.computeJointJacobians(self.model, self.data, q)
        pin.updateFramePlacements(self.model, self.data)
        jac = pin.getJointJacobian(self.model, self.data, self.tool_joint_id, pin.LOCAL_WORLD_ALIGNED)
        jv, jw = jac[:3], jac[3:]
        up = -self.model.gravity.linear  # holding force per kg, pointing up
        tool0 = self.data.oMf[self.tool0_id]
        d = tool0.translation - self.data.oMi[self.tool_joint_id].translation
        col_m = jv.T @ up + jw.T @ np.cross(d, up)
        cols_mc = jw.T @ (-pin.skew(up) @ tool0.rotation)
        return np.column_stack([col_m, cols_mc])

    def fit_payload(self, qs, taus) -> tuple[float, list[float], float]:
        """Least-squares payload from measured holding torques at several poses.

        Returns mass (kg), centre of mass relative to tool0 (m) and the RMS of the fit
        residual over all joints except j1 (N·m). The arm's own gravity (no camera) is taken off first.

        j2 and j3 get one extra constant for each run of consecutive poses in which that joint
        did not move: static friction holds a fixed torque there that would otherwise read as
        payload. j1 (vertical axis, friction only) is left out.
        """
        qs = [np.asarray(q, dtype=float) for q in qs]
        consts = []  # one column per (joint, run of poses where it stayed put), n rows per pose
        for j in FRICTION_CONST_JOINTS:
            if j >= self.model.nv:
                continue
            col = np.zeros((len(qs), self.model.nv))
            for k, q in enumerate(qs):
                if k and abs(q[j] - qs[k - 1][j]) > FRICTION_RUN_TOL:
                    consts.append(col)
                    col = np.zeros((len(qs), self.model.nv))
                col[k, j] = 1.0
            consts.append(col)
        rows = [np.column_stack([self.payload_regressor(q)] + [c[k] for c in consts]) for k, q in enumerate(qs)]
        rest = [np.asarray(t, dtype=float) - np.asarray(self.arm_gravity_torque(q)) for q, t in zip(qs, taus)]
        y_mat, y = np.vstack([r[1:] for r in rows]), np.concatenate([r[1:] for r in rest])
        x, *_ = np.linalg.lstsq(y_mat, y, rcond=None)
        mass = float(x[0])
        com = [float(v) for v in (x[1:4] / mass)] if abs(mass) > 1e-6 else [0.0, 0.0, 0.0]
        rms = float(np.sqrt(np.mean((y_mat @ x - y) ** 2)))
        return mass, com, rms

    def _payload_jacobian(self, q, com_in_tool0) -> np.ndarray:
        """3×n linear Jacobian (world frame) of a point given in the tool0 frame."""
        pin.computeJointJacobians(self.model, self.data, q)
        pin.updateFramePlacements(self.model, self.data)
        point = self.data.oMf[self.tool0_id].act(np.asarray(com_in_tool0, dtype=float))
        jac = pin.getJointJacobian(self.model, self.data, self.tool_joint_id, pin.LOCAL_WORLD_ALIGNED)
        r = point - self.data.oMi[self.tool_joint_id].translation
        return jac[:3] - pin.skew(r) @ jac[3:]
