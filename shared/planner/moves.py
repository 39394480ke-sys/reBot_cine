"""点到点移动的目标求解与路径预检；无 AI、存储或控制通道依赖。"""
import numpy as np
import pinocchio as pin
from scipy.spatial.transform import Rotation
from shared.contracts import MovePreview
from shared.validation import check_joint_limits, check_workspace, se3_to_pose
from .paths import joint_samples, look_at
from .collision import checker


def vector(value, size, label):
    try:
        out = np.asarray(value, dtype=float)
    except (ValueError, TypeError):
        raise ValueError(f"{label}必须是 {size} 个有限数值") from None
    if out.shape != (size,) or not np.isfinite(out).all():
        raise ValueError(f"{label}必须是 {size} 个有限数值")
    return out


def target_joints(config, *, node=None, keypose=None, q=None):
    """节点、关键姿态、弧度角三选一，始终取保存的 q。"""
    if sum(x is not None for x in (node, keypose, q)) != 1:
        raise ValueError("节点、关键姿态、关节角必须且只能指定一种")
    return vector(node.q if node is not None else keypose.q if keypose is not None else q, len(config.joint_names), "VERSION_MISMATCH：关节角").tolist()


def _solve(arm, camera, start, pose):
    result = arm.solve_ik(se3_to_pose(pose), start, camera)
    if not result.ok:
        raise ValueError("目标相机位姿不可达：逆运动学未收敛或受关节限位限制")
    return result.q


def nudge_camera(arm, camera, q, dx=0, dy=0, dz=0, yaw=0, pitch=0, roll=0):
    """相机局部 +X右、+Y下、+Z前；yaw绕Y、pitch绕X、roll绕Z，内禀 Y-X-Z 顺序。"""
    q = vector(q, arm.model.nq, "VERSION_MISMATCH：当前关节角")
    delta = vector([dx, dy, dz, yaw, pitch, roll], 6, "微调参数")
    current = arm.camera_se3(q, camera)
    rot = Rotation.from_euler("YXZ", delta[3:]).as_matrix()
    goal = pin.SE3(current.rotation @ rot, current.translation + current.rotation @ delta[:3])
    return _solve(arm, camera, q, goal)


def level_camera(arm, camera, q, *, roll_only: bool = False):
    """Level the camera at its optical center, preserving heading or the full optical axis."""
    q = vector(q, arm.model.nq, "VERSION_MISMATCH：当前关节角")
    current = arm.camera_se3(q, camera)
    direction = current.rotation[:, 2].copy()
    if np.linalg.norm(direction[:2]) < 1e-3:
        raise ValueError("镜头接近正上方或正下方，请先手动确定水平朝向")
    if not roll_only:
        direction[2] = 0.0
    goal = look_at(current.translation, current.translation + direction)
    if Rotation.from_matrix(current.rotation.T @ goal).magnitude() < 1e-3:
        return None
    return _solve(arm, camera, q, pin.SE3(goal, current.translation))


def aim_camera(arm, camera, q, pos):
    """光心不动，+Z光轴对准底座坐标点，+X保持水平。"""
    q, pos = vector(q, arm.model.nq, "VERSION_MISMATCH：当前关节角"), vector(pos, 3, "目标点坐标")
    current = arm.camera_se3(q, camera)
    direction = pos - current.translation
    if np.linalg.norm(direction) < 1e-8:
        raise ValueError("目标点与相机光心重合，无法确定朝向")
    if np.linalg.norm(direction[:2]) < 1e-8:
        raise ValueError("目标点在光心正上方或正下方，水平横滚方向不确定")
    return _solve(arm, camera, q, pin.SE3(look_at(current.translation, pos), current.translation))


def pull_in(q, config):
    """与 Executor.move_to 相同：仅将容差内的越界角度收回到限位。"""
    q = vector(q, len(config.joint_names), "VERSION_MISMATCH：关节角")
    lo, hi = np.asarray(config.q_min), np.asarray(config.q_max)
    near = (q >= lo - config.start_tolerance) & (q <= hi + config.start_tolerance)
    return np.where(near, np.clip(q, lo, hi), q)


def check_move(arm, camera, start, target):
    """逐采样点检查，拒绝第一个限位、高度或网格碰撞问题；不推算时间。"""
    start, target = pull_in(start, arm.config), pull_in(target, arm.config)
    # Reject absurd target values before allocating samples.
    problem = check_joint_limits(start, arm.config) or check_joint_limits(target, arm.config)
    if problem:
        raise ValueError(problem.message)
    samples = joint_samples(start, target)
    collision = checker(arm.config)
    for i, q in enumerate(samples):
        problem = check_joint_limits(q, arm.config) or check_workspace([q], arm.config, camera, arm)
        if problem:
            raise ValueError(f"路径 {100*i/(len(samples)-1):.0f}%：{problem.message}")
        hit = collision.check(np.asarray([q]), [0])
        if hit:
            raise ValueError(f"路径 {100*i/(len(samples)-1):.0f}% 碰撞：{hit.part_name}与{hit.other_name}相距 "
                             f"{hit.distance*1000:.1f} mm，要求至少 {hit.limit*1000:.1f} mm")
    deltas = np.abs(target-start)
    return MovePreview(joint_deltas=deltas.tolist(), max_angle=float(max(deltas)),
                       limits_ok=True, height_ok=True, collision_ok=True, target_pose=arm.camera_pose(target, camera))
