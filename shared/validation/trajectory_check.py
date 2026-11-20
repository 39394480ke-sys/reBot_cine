"""Trajectory check before execution. The Raspberry Pi runs it on every upload;
the planner on the Mac runs the same code, so both sides agree."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from shared.contracts import CameraProfile, ErrorCode, RobotConfig, Trajectory

from .arm import ArmModel

# The trajectory must start and end at rest: it is checked with this many copies of the
# first and last sample added, as if the arm were holding still before and after.
REST_PAD = 3


@dataclass
class Violation:
    code: ErrorCode
    message: str  # first violation: time, joint, actual value, limit
    time: float | None = None
    joint: str | None = None


def check_trajectory(
    traj: Trajectory, config: RobotConfig, camera: CameraProfile, arm: ArmModel
) -> Violation | None:
    """None when the trajectory may run; otherwise the first problem found."""
    if any(len(q) != len(config.joint_names) for q in traj.q):
        return Violation(ErrorCode.VERSION_MISMATCH, "轨迹关节数与当前配置不一致")
    if traj.robot_config_version != config.version:
        return Violation(
            ErrorCode.VERSION_MISMATCH,
            f"轨迹用的机械臂配置版本 {traj.robot_config_version}，当前是 {config.version}",
        )
    if traj.camera.name != camera.name or traj.camera.version != camera.version:
        return Violation(
            ErrorCode.VERSION_MISMATCH,
            f"轨迹用的相机 {traj.camera.name} v{traj.camera.version}，"
            f"当前是 {camera.name} v{camera.version}",
        )
    if abs(traj.dt - 1.0 / config.sample_rate) > 1e-9:
        return Violation(
            ErrorCode.DT_MISMATCH,
            f"轨迹采样周期 {traj.dt} s，应为 {1.0 / config.sample_rate} s",
        )

    q = np.asarray(traj.q, dtype=float)
    dt = traj.dt
    names = config.joint_names

    v = check_joint_limits(q, config, dt)
    if v:
        return v

    padded = np.vstack([np.repeat(q[:1], REST_PAD, 0), q, np.repeat(q[-1:], REST_PAD, 0)])
    vel = np.diff(padded, axis=0) / dt
    acc = np.diff(vel, axis=0) / dt
    jerk = np.diff(acc, axis=0) / dt
    for code, values, limit, label, unit in (
        (ErrorCode.VEL_LIMIT, vel, config.v_max, "速度", "rad/s"),
        (ErrorCode.ACC_LIMIT, acc, config.a_max, "加速度", "rad/s²"),
        (ErrorCode.JERK_LIMIT, jerk, config.j_max, "Jerk", "rad/s³"),
    ):
        over = np.abs(values) > np.asarray(limit) * (1 + 1e-9)
        if over.any():
            i, j = np.argwhere(over)[0]
            t = max(0.0, (i - REST_PAD) * dt)
            return Violation(
                code,
                f"t={t:.3f}s {names[j]} {label} {abs(values[i, j]):.3f} {unit}，"
                f"超过限制 {limit[j]:.3f} {unit}",
                time=t,
                joint=names[j],
            )

    return check_workspace(q, config, camera, arm, dt)


def check_workspace(q, config: RobotConfig, camera: CameraProfile, arm: ArmModel,
                    dt: float | None = None) -> Violation | None:
    """Optical-centre height, using the currently mounted camera."""
    z_min = config.workspace.z_min
    for i, qi in enumerate(q):
        z = arm.camera_se3(qi, camera).translation[2]
        if z < z_min:
            return Violation(
                ErrorCode.WORKSPACE,
                (f"t={i * dt:.3f}s " if dt is not None else f"路径采样点 {i}：")
                + f"相机光心高度 {z:.3f} m，低于下限 {z_min:.3f} m",
                time=i * dt if dt is not None else None,
            )
    return None


def check_joint_limits(q, config: RobotConfig, dt: float | None = None) -> Violation | None:
    """Joint position limits for one pose (shape n) or a sequence (shape N×n)."""
    q = np.atleast_2d(np.asarray(q, dtype=float))
    if q.ndim != 2 or q.shape[1] != len(config.joint_names):
        return Violation(ErrorCode.VERSION_MISMATCH, "关节数与当前配置不一致")
    lo, hi = np.asarray(config.q_min), np.asarray(config.q_max)
    over = (q < lo) | (q > hi)
    if not over.any():
        return None
    i, j = np.argwhere(over)[0]
    limit = lo[j] if q[i, j] < lo[j] else hi[j]
    t = i * dt if dt else None
    where = f"t={t:.3f}s " if t is not None else ""
    return Violation(
        ErrorCode.JOINT_LIMIT,
        f"{where}{config.joint_names[j]} 角度 {q[i, j]:.3f} rad，超出限位 {limit:.3f} rad",
        time=t,
        joint=config.joint_names[j],
    )
