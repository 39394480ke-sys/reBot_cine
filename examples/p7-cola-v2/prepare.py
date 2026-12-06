"""Build cine projects for one or two P7 arms on the computer. Board access only uses HTTP GET."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen
from uuid import uuid4

import numpy as np

HERE = Path(__file__).resolve().parent
REPO = Path.cwd()  # Also supports the standalone ZIP when run from a cine checkout.
sys.path.insert(0, str(REPO))
from shared.contracts import CameraProfile, CameraRef, Edge, Node, Project, RobotConfig
from shared.planner.plan import plan
from shared.planner.paths import joint_samples, pseudo_arclength
from shared.validation import ArmModel

# Source frame numbers inclusive. The bottle stays on its mark until the end of block 01.
BLOCKS = [
    ("01", "点头到夹瓶", 1),
    ("02", "举瓶环绕", 1),
    ("03", "镜前干杯和回望", 2),
]
JOINTS = [f"joint{i}" for i in range(1, 8)]
FPS = 30


def read_profile(role, spec):
    if spec:
        base, name = spec
        if not base.startswith(("http://", "https://")):
            raise ValueError(f"{role} 板地址应以 http:// 或 https:// 开头")
        def get(path):
            with urlopen(base.rstrip("/") + "/api/" + path, timeout=10) as response:
                return json.load(response)
        cfg = RobotConfig.model_validate(get("robot_config"))
        cam = CameraProfile.model_validate(get("cameras/" + quote(name, safe="")))
        if not cfg.calibrated or cam.name != name:
            raise ValueError(f"{role} 请核对板上 P7 的标定状态和工具名")
    else:
        cfg = RobotConfig.model_validate_json((REPO / "shared/robot/p7/defaults/robot_config.json").read_text())
        # The cine camera convention is +X right, +Y down, +Z forward.
        pos = [.004, .014, .060] if role == "A" else [0., 0., .150]
        rot = [2**-.5, 0., 0., 2**-.5] if role == "A" else [1., 0., 0., 0.]
        cam = CameraProfile(name="preview-" + role, version=1, mass=0., com=[0., 0., 0.],
                            tool0_to_camera=dict(pos=pos, quat=dict(zip("wxyz", rot))))
    if spec and cam.name == "none":
        print(f"{role} 当前使用无工具配置，此次工程仅供空载走位。")
    if cfg.real_driver != "airbot_p7" or cfg.joint_names != JOINTS:
        raise ValueError(f"{role} 的驱动或轴顺序与白模 P7 不匹配")
    return cfg, cam, ArmModel(cfg)


# Poses at action beats, including both peaks and the return of each nod.
# Every retained beat ends at rest for initial commissioning on separate controllers.
BEATS = {
    "solo-orbit": [165, 189, 214, 239, 252],
    "01": [0, 6, 20, 30, 38, 45, 52, 60, 67, 76, 91, 108, 122, 132],
    "02": [132, 149, 165, 189, 214, 239, 261, 265, 270, 274, 279, 283, 290, 296, 303, 321, 338, 357, 371],
    "03": [0, 11, 18, 25, 30, 37, 44, 49, 52, 55, 58, 62, 68, 75, 87, 98, 108, 123, 139, 147, 155, 162, 176],
}


def make_project(label, title, role, q, durations, profile):
    cfg, cam, arm = profile
    nodes, edges = [], []
    for i in BEATS[label]:
        # Allow near-stationary tool beats to be held on the existing node.
        # Keep the shared end/start q at the hand grip between blocks 01 and 02.
        hold = nodes and (np.max(np.abs(q[i] - np.asarray(nodes[-1].q))) < .006
                          or pseudo_arclength(arm, cam, joint_samples(nodes[-1].q, q[i]))[-1] < .001)
        if hold:
            if i == BEATS[label][-1]:
                nodes[-1].q = q[i].tolist()
                nodes[-1].pose = arm.camera_pose(q[i], cam)
            nodes[-1].dwell += durations[i]
        else:
            node = Node(id=f"frame-{i}", name=f"{i/FPS:.2f} s", q=q[i].tolist(),
                        stop=label != "solo-orbit" or i in (BEATS[label][0], BEATS[label][-1]),
                        pose=arm.camera_pose(q[i], cam), canvas_xy=[60 + len(nodes) * 160, 120])
            if nodes:
                edges.append(Edge(id=f"to-{i}", from_=nodes[-1].id, to=node.id, type="joint",
                                  duration=durations[i]))
            nodes.append(node)
    return Project(id=str(uuid4()), name=f"可乐 {label} {title} · {role}臂",
                   robot_config_version=cfg.version, camera=CameraRef(name=cam.name, version=cam.version),
                   nodes=nodes, edges=edges, updated_at=datetime.now(timezone.utc))


def build(args):
    boards = {r: spec for r, spec in (("A", args.a), ("B", args.b)) if spec}
    if bool(boards) == args.preview:
        raise ValueError("请选择 --preview，或用 --a、--b 指定一台或两台现场 P7")
    if args.a and args.b and args.a[0].rstrip("/") == args.b[0].rstrip("/"):
        raise ValueError("同一台 P7 请只填 --a 或 --b")
    if args.out.exists():
        raise ValueError(f"输出目录已存在，请使用新目录：{args.out}")
    profiles = {r: read_profile(r, spec) for r, spec in (boards or {"A": None, "B": None}).items()}
    blocks = list(BLOCKS)
    if list(profiles) == ["A"]:
        blocks.append(("solo-orbit", "单机固定瓶环绕", 1))
    exports, report = {}, []
    for label, title, take in blocks:
        motion = np.genfromtxt(HERE / "motion" / f"take{take}.csv", delimiter=",", names=True)
        joints = {r: np.column_stack([motion[f"{r}_{j}_rad"] for j in JOINTS]) for r in profiles}
        beats = BEATS[label]
        durations = {b: max(.5, (b-a) / FPS) for a, b in zip(beats, beats[1:])}
        # Assign each beat the slower of the two plans. A stationary arm waits on that beat.
        for attempt in range(4):
            requested = durations.copy()
            block = []
            for r, (cfg, cam, arm) in profiles.items():
                project = make_project(label, title, r, joints[r], durations, profiles[r])
                result = plan(project, cfg, cam, arm)
                if not result.ok:
                    raise ValueError(f"{label}/{r} 规划失败：" + "；".join(i.message for i in result.issues))
                for interval, edge in zip(result.intervals, project.edges, strict=True):
                    frame = int(edge.to.removeprefix("frame-"))
                    requested[frame] = max(requested[frame], interval.duration)
                block.append((r, project, result.trajectory))
            if all(requested[i] - durations[i] < 1e-6 for i in durations):
                break
            durations = {i: float(np.ceil((v + .04)*20)/20) for i,v in requested.items()}
        else:
            raise ValueError(f"{label} 规划时长未收敛")
        seconds = {}
        for r, project, traj in block:
            seconds[r] = (len(traj.q) - 1) * traj.dt
            if abs(seconds[r] - sum(durations.values())) > .025:
                raise ValueError(f"{label}/{r} 时长未对齐")
            exports[f"{label}-{r}.project.json"] = project.model_dump_json(by_alias=True, indent=2)
        times = dict(zip(beats, np.cumsum([0.] + list(durations.values())).round(6).tolist()))
        report.append(dict(block=label, take=take, film_frame_to_project_s=times, duration_s=seconds))
        times_text = " / ".join(f"{r} {value:.2f}s" for r, value in seconds.items())
        print(f"{label} {title}  {times_text}")
    args.out.mkdir(parents=True)
    for name, content in exports.items():
        (args.out / name).write_text(content + "\n", encoding="utf-8")
    (args.out / "timing.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true", help="用 P7 出厂配置和白模工具在本机预演")
    parser.add_argument("--a", nargs=2, metavar=("BOARD_URL", "TOOL_NAME"))
    parser.add_argument("--b", nargs=2, metavar=("BOARD_URL", "TOOL_NAME"))
    parser.add_argument("--out", type=Path, required=True)
    try:
        build(parser.parse_args())
    except (ValueError, OSError) as exc:
        sys.exit(str(exc))
