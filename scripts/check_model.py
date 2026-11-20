"""Stage-1 acceptance check. Run on both machines:  python scripts/check_model.py

Prints the tool0 pose at all-zero joints (must equal the reference point in the data doc),
an IK round trip, and the gravity torque with and without a test payload.
"""

import numpy as np
import pinocchio as pin

from shared.contracts import CameraProfile, IDENTITY_POSE, JointCommand
from shared.library import FACTORY_DIR, Store
from shared.validation import ArmModel, check_trajectory, se3_to_pose
from shared.contracts import CameraRef, CommandResult, Edge, Trajectory

REF_POS = np.array([0.157600, 0.0, 0.140700])
REF_QUAT = {"w": 0.0, "x": 0.707107, "y": 0.0, "z": 0.707107}


def line(ok: bool, text: str) -> bool:
    print(("通过 " if ok else "失败 ") + text)
    return ok


def main() -> None:
    import tempfile

    store = Store(tempfile.mkdtemp())  # factory defaults only, nothing real is touched
    config, none = store.robot_config(), store.camera("none")
    arm = ArmModel(config)
    results = []

    # 1. reference point
    pose = se3_to_pose(arm.tool0_se3(np.zeros(len(config.joint_names))))
    pos_err = float(np.abs(np.array(pose.pos) - REF_POS).max())
    quat_err = max(abs(getattr(pose.quat, k) - v) for k, v in REF_QUAT.items())
    print(f"     全零关节角 tool0 位置 {np.round(pose.pos, 6).tolist()}  朝向 "
          f"w={pose.quat.w:.6f} x={pose.quat.x:.6f} y={pose.quat.y:.6f} z={pose.quat.z:.6f}")
    results.append(line(pos_err < 1e-6 and quat_err < 1e-6, "基准点和文档一致"))

    # 2. IK round trip: FK of a pose, then IK back from a seed 0.2 rad away
    rng = np.random.default_rng(0)
    worst_pos = worst_rot = 0.0
    fails = 0
    poses = config.payload_calib_q + [list(rng.uniform(arm.q_min * 0.7, arm.q_max * 0.7)) for _ in range(20)]
    for q in poses:
        target = arm.camera_pose(q, none)
        r = arm.solve_ik(target, np.array(q) + rng.uniform(-0.2, 0.2, len(config.joint_names)), none)
        fails += not r.ok
        worst_pos, worst_rot = max(worst_pos, r.pos_err), max(worst_rot, r.rot_err)
    results.append(line(fails == 0, f"逆解回到原位姿 {len(poses)} 次，最大误差 {worst_pos * 1000:.4f} mm / {np.degrees(worst_rot):.4f}°"))

    # 3. gravity: payload term against an independent method (payload added to tool parent inertia)
    q = config.payload_calib_q[0]
    cam = CameraProfile(name="test", version=1, tool0_to_camera=IDENTITY_POSE, mass=0.5, com=[0.0, 0.03, 0.06])
    tau_arm = np.array(arm.gravity_torque(q, none))
    tau_cam = np.array(arm.gravity_torque(q, cam))
    model = arm.model.copy()
    frame = model.frames[arm.tool0_id]
    lever = frame.placement.act(np.array(cam.com))
    model.inertias[arm.tool_joint_id] = model.inertias[arm.tool_joint_id] + pin.Inertia(cam.mass, lever, np.zeros((3, 3)))
    tau_ref = pin.computeGeneralizedGravity(model, model.createData(), np.array(q))
    print(f"     姿态 {q}")
    print(f"     只有机械臂的重力力矩 N·m {np.round(tau_arm, 3).tolist()}")
    print(f"     加 0.5 kg 测试负载后   N·m {np.round(tau_cam, 3).tolist()}")
    results.append(line(np.abs(tau_cam - tau_ref).max() < 1e-9, "负载重力力矩和另一种算法一致"))

    # 4. contracts and the trajectory check
    try:
        JointCommand(q=[0] * len(config.joint_names), dq=None, tau=[0] * len(config.joint_names))
        bad_cmd_rejected = False
    except ValueError:
        bad_cmd_rejected = True
    try:
        Edge.model_validate({"from": "a", "to": "b", "type": "joint", "duration": 1.0})
        bad_cmd_rejected = False  # an edge without id must be rejected
    except ValueError:
        pass
    edge = Edge.model_validate({"id": "e1", "from": "a", "to": "b", "type": "joint", "duration": 1.0})
    reply = CommandResult(request_id="r", ok=True, data={"id": "k1"})
    bad_cmd_rejected &= (Edge.model_validate_json(edge.model_dump_json()) == edge
                         and CommandResult.model_validate_json(reply.model_dump_json()).data == {"id": "k1"})
    hold = Trajectory(id="t", project_id="p", robot_config_version=config.version,
                      camera=CameraRef(name="none", version=none.version), dt=1 / config.sample_rate,
                      q=[config.payload_calib_q[0]] * 50)
    jump = hold.model_copy(update={"q": hold.q[:25] + [[q + 0.1 for q in hold.q[0]]] * 25})
    ok_hold = check_trajectory(hold, config, none, arm) is None
    v = check_trajectory(jump, config, none, arm)
    results.append(line(bad_cmd_rejected and ok_hold and v is not None and v.code == "VEL_LIMIT",
                        f"数据格式和轨迹复核正常（跳变轨迹被拒：{v.message if v else '没拒'}）"))

    print("\n全部通过" if all(results) else "\n有失败项")


if __name__ == "__main__":
    main()
