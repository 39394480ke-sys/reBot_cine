"""Author three dual-P7 shots in the repository's calibrated ball scene."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from previz.ball_cine import ball_cine as s
from shared.contracts import CameraProfile, CameraRef, Edge, Node, Project, Track
from shared.planner import plan
from shared.validation import ArmModel

TITLES = {"lock": "球定景移", "chase": "慢半拍追球", "loop": "取放回环"}


def look_at(eye, target):
    return eye, s.look_frame(eye, target)


def camera_pos(ball, angle, radius, height):
    a = np.radians(angle)
    return ball + np.array([-radius * np.cos(a), -radius * np.sin(a), height])


def grip_pose(ball, rotation):
    return ball - rotation @ s.OFF, rotation


def lock():
    ball = np.array([0.0, -0.014, 0.173])
    poses = []
    for az in np.linspace(45, 64, 7):
        eye = camera_pos(ball, az, 0.161, 0.012)
        camera = look_at(eye, ball)
        r = camera[1]
        face = s.cols(r[:, 2], r[:, 0], r[:, 1])
        poses.append((grip_pose(ball, face @ s.K_REL.T), camera))
    return (
        poses,
        list(range(7)),
        ["左侧锁定", "一起起弧", "跟住标记", "中线", "右侧视差", "收弧", "定格"],
        [0.86] * 6,
        [0.35] * 7,
        {0, 6},
    )


def chase():
    # Each sample pairs the prop with a lens pose. The first two camera targets are identical.
    start = np.array([0.014, -0.014, 0.164])
    travel = np.array([-0.066, 0.038, 0.014])
    end = start + travel
    opening = camera_pos(start, 54, 0.180, 0.025)
    positions = [0, 0.46, 0.82, 1.0, 1.04, 1.0]
    follow = [0, 0, 0.25, 0.67, 0.94, 1.0]
    angles = [-20, -15, -10, -7, -6, -6]
    poses = []
    for f, u, yaw in zip(positions, follow, angles, strict=True):
        ball = start + f * travel
        aim = start + u * travel
        eye = s.lerp(opening, camera_pos(end, 61, 0.175, 0.024), u)
        poses.append((grip_pose(ball, s.rotz(np.radians(yaw)) @ s.R_F), look_at(eye, aim)))
    return (
        poses,
        list(range(6)),
        ["等球", "球先走", "镜头追上来", "进入同速", "收回画心", "追稳"],
        [0.63, 0.80, 0.95, 0.77, 0.55],
        [0.35] * 6,
        {0, 5},
    )


def loop():
    poses = []
    for t in (0, 2.25, 2.85, 4.35, 5.05, 6.2):
        k = s.path(t)
        poses.append(((k["grip"], k["gR"]), look_at(k["cam"], k["look"])))
    # Begin above the nest with the jaws open; both visits use the same approach corridor.
    for i, height in enumerate((0.087, 0.035)):
        approach = s.NEST + height * s.R_G[:, 0]
        poses[i] = (grip_pose(approach, s.R_G), poses[i][1])
    # The lens rises with the presented ball, then dives while A lowers and turns it.
    ball = s.P_F
    poses[5] = (poses[5][0], look_at(camera_pos(ball, 63, 0.185, 0.145), ball))
    ball = np.array([-0.004, -0.024, 0.173])
    poses.append(
        (grip_pose(ball, s.rotz(np.radians(-6)) @ s.R_F), look_at(camera_pos(ball, 64, 0.139, 0.024), ball))
    )
    order = [0, 1, 2, 2, 3, 4, 5, 6, 5, 4, 3, 2, 2, 1, 0]
    names = [
        "开场",
        "靠近球",
        "夹持位",
        "夹稳",
        "举球",
        "转面",
        "抬高镜头",
        "俯冲落点",
        "镜头退回",
        "翻回",
        "下降",
        "球就位",
        "松开",
        "退爪",
        "回到开场",
    ]
    edges = [1.7, 1.4, 0.65, 1.75, 1.6, 1.7, 1.85, 1.85, 1.7, 1.6, 1.75, 0.65, 1.4, 1.7]
    return (
        poses,
        order,
        names,
        edges,
        [0, 0, 0, 0.35, 0.35, 0.35, 0.35, 0.35, 0.35, 0.35, 0.35, 0.35, 0, 0, 0],
        {0, 2, 3, 7, 11, 12, 14},
    )


def build(key, folder):
    rig = s.Rig()
    poses, order, names, durations, grip, stops = {"lock": lock, "chase": chase, "loop": loop}[key]()
    tool = CameraProfile.model_validate_json((ROOT / "shared/robot/defaults/cameras/none.json").read_bytes())
    configs = {"a": rig.A.cfg, "b": rig.B.cfg}
    models = {slot: ArmModel(cfg) for slot, cfg in configs.items()}
    tracks = {}
    for si, (slot, arm) in enumerate((("a", rig.A), ("b", rig.B))):
        goals = [p[si] for p in poses]
        qs, err = s.track_best(arm, goals, si + 1)
        print(key, slot, "IK", err.round(2), flush=True)
        if err.max() > 1:
            raise ValueError(f"{slot} target {err.argmax()} unreachable")
        for i in range(1, len(qs)):
            if np.array_equal(goals[i - 1][0], goals[i][0]) and np.array_equal(goals[i - 1][1], goals[i][1]):
                qs[i] = qs[i - 1]
        nodes = []
        for i, j in enumerate(order):
            q = qs[j]
            nodes.append(
                Node(
                    id=f"n{i}",
                    name=names[i],
                    q=q.tolist(),
                    pose=models[slot].camera_pose(q, tool),
                    stop=i in stops,
                    dwell=0.30 if i in (0, len(order) - 1) else 0,
                    gripper=grip[i] if slot == "a" else None,
                    canvas_xy=[40 + (i % 8) * 150, 75 + (i // 8) * 120],
                )
            )
        edges = [
            Edge(id=f"e{i}", from_=nodes[i].id, to=nodes[i + 1].id, type="joint", duration=t)
            for i, t in enumerate(durations)
        ]
        tracks[slot] = Track(
            robot_config_version=arm.cfg.version,
            camera=CameraRef(name=tool.name, version=tool.version),
            nodes=nodes,
            edges=edges,
        )
    project = Project(
        id="p7-duet-" + key,
        name="双 P7 · " + TITLES[key],
        updated_at=datetime.now(timezone.utc),
        tracks=tracks,
    )
    for _ in range(8):
        results = {a: plan(project, a, c, tool, models[a]) for a, c in configs.items()}
        for a, r in results.items():
            if not r.ok:
                raise ValueError((a, [(v.message, v.time) for v in r.issues]))
        asked = np.array([e.duration for e in project.tracks["a"].edges])
        wanted = np.maximum(*[[v.duration for v in r.intervals] for r in results.values()])
        if np.max(wanted - asked) < 1e-7:
            break
        for track in project.tracks.values():
            for e, t in zip(
                track.edges,
                np.where(wanted > asked + 1e-7, np.ceil((wanted + 0.015) * 100) / 100, asked),
                strict=True,
            ):
                e.duration = float(t)
    else:
        raise ValueError("timelines did not converge")
    a, b = (results[x] for x in ("a", "b"))
    if (
        a.trajectory.dt != b.trajectory.dt
        or len(a.trajectory.q) != len(b.trajectory.q)
        or not np.allclose([n.time for n in a.node_times], [n.time for n in b.node_times], atol=1e-7, rtol=0)
    ):
        raise ValueError("两臂时钟或节点时刻不一致")
    folder.mkdir(exist_ok=True, parents=True)
    (folder / "project.json").write_text(
        project.model_dump_json(indent=2, by_alias=True, exclude_none=True) + "\n"
    )
    for a, r in results.items():
        print(a, len(r.trajectory.q), [(n.node_id, round(n.time, 3)) for n in r.node_times], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("shot", choices=TITLES)
    cli.add_argument("--out", type=Path, default=HERE / "out")
    args = cli.parse_args()
    build(args.shot, args.out / args.shot)
