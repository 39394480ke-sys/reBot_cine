"""Three offline P7 camera takes. Run from any directory with the repository's cine Python."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from previz.ball_cine import ball_cine as scene
from shared.contracts import CameraProfile, CameraRef, Node, Edge, Project, Track, Trajectory
from shared.planner import plan
from shared.planner.collision import pair_checker
from shared.validation import ArmModel


@dataclass(frozen=True)
class Frame:
    beat: str
    # Ball centre in world metres; yaw of the face from the original face-on pose.
    ball: tuple[float, float, float]
    yaw: float
    # Lens relative to ball: azimuth (deg), horizontal distance and height (m), roll (deg).
    az: float
    radius: float
    height: float
    roll: float = 0
    # Where to aim relative to the ball centre, in horizontal & vertical camera-plane metres.
    aim: tuple[float, float] = (0, 0)


@dataclass(frozen=True)
class Shot:
    title: str
    frames: tuple[Frame, ...]
    seconds: tuple[float, ...]


SHOTS = {
    "dive": Shot(
        "俯冲亮相",
        (
            Frame("高处找球", (0.008, -0.010, 0.146), -17, 66, 0.220, 0.235, -7, (0.022, -0.012)),
            Frame("压低镜头", (0.004, -0.016, 0.151), -11, 64, 0.176, 0.140, -5, (0.012, -0.007)),
            Frame("掠到球前", (-0.002, -0.025, 0.161), -5, 64, 0.129, 0.040, -2),
            Frame("正脸落点", (-0.006, -0.029, 0.166), -2, 66, 0.104, 0.005),
        ),
        (1.70, 1.35, 1.15),
    ),
    "arc": Shot(
        "横掠转面",
        (
            Frame("侧面入画", (-0.003, -0.010, 0.174), -30, 53, 0.168, 0.044, 0, (-0.046, 0.004)),
            Frame("绕过指尖", (0.005, -0.012, 0.180), -20, 59, 0.170, 0.045, 0, (-0.010, 0.003)),
            Frame("交错掠过", (0.015, -0.020, 0.187), -10, 67, 0.172, 0.044, 0, (0.020, 0)),
            Frame("留出反侧", (0.012, -0.013, 0.181), -4, 68, 0.165, 0.032, 0, (0.025, 0)),
        ),
        (1.45, 1.55, 1.5),
    ),
    "roll": Shot(
        "翻腕拉远",
        (
            Frame("斜框近景", (0.002, -0.030, 0.167), -7, 69, 0.119, 0.018, -25),
            Frame("球迎镜头", (-0.002, -0.020, 0.175), -12, 65, 0.144, 0.031, -11),
            Frame("地平线翻过", (0.004, -0.009, 0.187), -17, 60, 0.183, 0.048, 6),
            Frame("露出双指", (0.014, -0.004, 0.193), -23, 55, 0.218, 0.060, 19),
        ),
        (1.5, 1.6, 1.65),
    ),
}


def targets(frame):
    ball = np.array(frame.ball)
    grip_R = scene.rotz(np.radians(frame.yaw)) @ scene.R_F
    az = np.radians(frame.az)
    lens = ball + [-np.cos(az) * frame.radius, -np.sin(az) * frame.radius, frame.height]
    axes = scene.look_frame(lens, ball)
    aim = ball + axes[:, :2] @ frame.aim
    return (
        (ball - grip_R @ scene.OFF, grip_R),
        (lens, scene.look_frame(lens, aim) @ scene.rotz(np.radians(frame.roll))),
    )


def make_project(key, shot, rig):
    configs = {"a": rig.A.cfg, "b": rig.B.cfg}
    models = {a: ArmModel(config) for a, config in configs.items()}
    tool = CameraProfile.model_validate_json((ROOT / "shared/robot/defaults/cameras/none.json").read_bytes())
    poses = [targets(f) for f in shot.frames]
    tracks = {}
    for side, (slot, arm) in enumerate((("a", rig.A), ("b", rig.B))):
        qs, errors = scene.track_best(arm, [p[side] for p in poses], 1 + side)
        print(slot, "IK residuals (mm or deg):", errors.round(2), flush=True)
        if max(errors) > 1:
            raise ValueError(f"{shot.title} {slot}: target outside calibrated reach")
        nodes = []
        for i, (f, q) in enumerate(zip(shot.frames, qs, strict=True)):
            nodes.append(
                Node(
                    id=f"n{i}",
                    name=f.beat,
                    q=q.tolist(),
                    pose=models[slot].camera_pose(q, tool),
                    canvas_xy=[40 + i * 150, 80],
                    stop=i in (0, len(qs) - 1),
                    dwell=0.25 if i == 0 else (0.60 if i == len(qs) - 1 else 0),
                    gripper=scene.GRIP_HOLD if slot == "a" else None,
                )
            )
        edges = [
            Edge(id=f"e{i}", from_=nodes[i].id, to=nodes[i + 1].id, type="joint", duration=t)
            for i, t in enumerate(shot.seconds)
        ]
        tracks[slot] = Track(
            robot_config_version=configs[slot].version,
            camera=CameraRef(name=tool.name, version=tool.version),
            nodes=nodes,
            edges=edges,
        )
    project = Project(
        id="p7-ball-study-" + key,
        name="小球 · " + shot.title,
        tracks=tracks,
        updated_at=datetime.now(timezone.utc),
    )
    for _ in range(6):
        results = {a: plan(project, a, cfg, tool, models[a]) for a, cfg in configs.items()}
        for slot, result in results.items():
            if not result.ok:
                raise ValueError(f"{shot.title} {slot}: {[v.message for v in result.issues]}")
        wanted = np.maximum(*[[iv.duration for iv in v.intervals] for v in results.values()])
        asked = np.array([e.duration for e in project.tracks["a"].edges])
        if np.max(wanted - asked) < 1e-7:
            break
        for track in project.tracks.values():
            for e, t in zip(track.edges, np.ceil((wanted + 0.015) * 100) / 100, strict=True):
                e.duration = float(t)
    else:
        raise ValueError("timelines did not converge")
    traj = {a: res.trajectory for a, res in results.items()}
    if (
        traj["a"].dt != traj["b"].dt
        or len(traj["a"].q) != len(traj["b"].q)
        or not np.allclose(
            [n.time for n in results["a"].node_times],
            [n.time for n in results["b"].node_times],
            atol=1e-7,
            rtol=0,
        )
    ):
        raise ValueError("tracks lost synchronization")
    pair = [(a, configs[a].mjcf, (tuple(scene.PLACE[a].pos), scene.PLACE[a].yaw)) for a in ("a", "b")]
    hit = pair_checker(pair).check(np.array(traj["a"].q), np.array(traj["b"].q), traj["a"].dt)
    if hit:
        raise ValueError(hit.message(traj["a"].dt))
    marks = {f.beat: n.time for f, n in zip(shot.frames, results["b"].node_times, strict=True)}
    return project, traj, marks


def sample_q(tr, t):
    idx = np.clip(t / tr.dt, 0, len(tr.q) - 1)
    i = int(idx)
    return scene.lerp(tr.q[i], tr.q[min(i + 1, len(tr.q) - 1)], idx - i)


def build(key, folder):
    shot, rig = SHOTS[key], scene.Rig()
    project, tr, marks = make_project(key, shot, rig)
    end = (len(tr["a"].q) - 1) * tr["a"].dt
    times = np.r_[np.arange(0, end - 1e-8, 1 / scene.FPS), end]
    states = [(t, sample_q(tr["a"], t), sample_q(tr["b"], t), scene.GEAR_HOLD, True) for t in times]
    clearance = scene.check(rig, states)
    # Verify the complete sphere fits the real lens throughout the planned move.
    frame_extents, lens_path, distances, pitches = [], [], [], []
    cid = rig.m.camera("pov").id
    for t, qa, qb, gear, held in states:
        rig.pose(qa, qb, gear, held)
        lens = rig.d.cam_xpos[cid].copy()
        sphere = rig.d.xpos[rig.ball]
        # A holds the ball throughout; also check the prop itself against the set.
        for group in ("转盘", "白背景板"):
            distance = scene.gap(rig.m, rig.d, rig.G["ball"], rig.G[group])
            label = "球–" + group
            if label not in clearance or distance < clearance[label][0]:
                clearance[label] = distance, t
        rel = rig.d.cam_xmat[cid].reshape(3, 3).T @ (sphere - lens)
        depth = -rel[2]
        if depth <= scene.R_BALL:
            raise ValueError("ball behind near plane")
        half = np.tan(np.radians([scene.HFOV_DEG, scene.VFOV_DEG]) / 2)
        # Tangents to the sphere projected on each image axis.
        axis_angle = np.arctan2(np.abs(rel[:2]), depth)
        radius_angle = np.arcsin(scene.R_BALL / np.hypot(rel[:2], depth))
        frame_extents.append(np.tan(axis_angle + radius_angle) / half)
        lens_path.append(lens)
        distances.append(float(np.linalg.norm(lens - sphere)))
        pitches.append(
            float(np.degrees(np.arctan2(lens[2] - sphere[2], np.linalg.norm((lens - sphere)[:2]))))
        )
    if min(v[0] for v in clearance.values()) < 0.005:
        raise ValueError(f"{key}: insufficient set clearance")
    if np.max(frame_extents) >= 1:
        raise ValueError(f"{key}: sphere leaves frame: {np.max(frame_extents, axis=0)}")
    folder.mkdir(parents=True, exist_ok=True)

    def dump(name, obj):
        (folder / name).write_text(
            json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
        )

    dump("project.json", project.model_dump(mode="json", by_alias=True, exclude_none=True))
    # The dense 200 Hz arrays are machine input; keep editable keyframes in project.json.
    trajectory_data = {
        **{a: v.model_dump(mode="json", exclude_none=True) for a, v in tr.items()},
        "marks": marks,
    }
    (folder / "trajectory.json").write_text(
        json.dumps(trajectory_data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    with (folder / "joints.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "frame",
                "time_s",
                *[f"{tag}_joint{i}_rad" for tag in ("a", "b") for i in range(1, 8)],
                "gripper_gear",
                "ball_held",
            ]
        )
        for i, (t, qa, qb, _, _) in enumerate(states):
            writer.writerow(
                [i, round(t, 7), *np.round(qb, 9), *np.round(qa, 9), scene.GRIP_HOLD * scene.GEAR_CLOSED, 1]
            )
    dump(
        "joints.meta.json",
        dict(
            camera_arm="b",
            one_take=[0, end],
            marks=[[v, k] for k, v in marks.items()],
            placement={a: [*p.pos[:2], p.yaw] for a, p in scene.PLACE.items()},
        ),
    )
    dump(
        "check.json",
        dict(
            duration_s=end,
            dt=tr["a"].dt,
            samples=len(tr["a"].q),
            marks=marks,
            clearance_m={k: float(v[0]) for k, v in clearance.items()},
            lens_start_m=lens_path[0].tolist(),
            lens_end_m=lens_path[-1].tolist(),
            viewing_distance_m=[distances[0], distances[-1]],
            elevation_deg=[pitches[0], pitches[-1]],
            max_frame_fraction=np.max(frame_extents, axis=0).tolist(),
        ),
    )
    print(f"{shot.title}: {end:.3f} s", flush=True)


def render(key, folder):
    data = json.loads((folder / "trajectory.json").read_text())
    tr = {a: Trajectory.model_validate(data[a]) for a in ("a", "b")}
    end = (len(tr["b"].q) - 1) * tr["b"].dt
    rig = scene.Rig()
    film = scene.Film(rig)
    try:
        # Both files use this one clock. The camera-only cut has no text or digital camera moves.
        with ExitStack() as stack:
            pov = stack.enter_context(scene.encode(folder / "camera.mp4", f"{scene.W}x{scene.H}"))
            duo = stack.enter_context(scene.encode(folder / "comparison.mp4", f"{2 * scene.W}x{scene.H}"))
            for i in range(math.ceil(end * scene.FPS - 1e-8)):
                t = i / scene.FPS
                rig.pose(sample_q(tr["a"], t), sample_q(tr["b"], t), scene.GEAR_HOLD, True)
                right = film.view("pov", film.o_pov)
                left = film.view("over", film.o_over)
                left = scene.stamp(left, f"{SHOTS[key].title}  ·  {t:.1f} s", 14, 14, 22)
                pov.stdin.write(right.tobytes())
                duo.stdin.write(np.hstack([left, right]).tobytes())
            for proc in (pov, duo):
                proc.stdin.close()
                if proc.wait(timeout=60):
                    raise RuntimeError("ffmpeg failed")
    finally:
        film.close()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=["build", "render"])
    cli.add_argument("shot", choices=SHOTS)
    cli.add_argument("--out", type=Path, default=HERE / "out")
    args = cli.parse_args()
    (build if args.mode == "build" else render)(args.shot, args.out / args.shot)
