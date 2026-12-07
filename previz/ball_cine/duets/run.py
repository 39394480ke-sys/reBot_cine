"""Replan a published project locally, check the two-arm action, and render the planned motion."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import sys
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from previz.ball_cine import ball_cine as s
from previz.ball_cine.duets.design import TITLES
from shared.contracts import CameraProfile, Project
from shared.planner import plan
from shared.planner.collision import pair_checker
from shared.validation import ArmModel


def trajectories(project, rig):
    tool = CameraProfile.model_validate_json((ROOT / "shared/robot/defaults/cameras/none.json").read_bytes())
    configs = {"a": rig.A.cfg, "b": rig.B.cfg}
    results = {}
    for slot, cfg in configs.items():
        ref = project.tracks[slot].camera
        if (ref.name, ref.version) != (tool.name, tool.version):
            raise ValueError(f"{slot} 的工程工具与当前仿真工具不一致")
        result = plan(project, slot, cfg, tool, ArmModel(cfg))
        if not result.ok:
            raise ValueError((slot, [i.message for i in result.issues]))
        results[slot] = result
    a, b = (results[x].trajectory for x in ("a", "b"))
    timings = [[round(n.time, 7) for n in result.node_times] for result in results.values()]
    if a.dt != b.dt or len(a.q) != len(b.q) or timings[0] != timings[1]:
        raise ValueError("两台臂的节点或采样时钟不一致")
    qa, qb = np.array(a.q), np.array(b.q)
    pair = [(x, c.mjcf, (tuple(s.PLACE[x].pos), s.PLACE[x].yaw)) for x, c in configs.items()]
    hit = pair_checker(pair).check(qa, qb, a.dt)
    if hit:
        raise ValueError(hit.message(a.dt))
    if not a.gripper or b.gripper:
        raise ValueError("预期 A 有夹爪通道，B 携相机")
    return a, b, timings[0]


def sample(q, t, dt):
    x = np.clip(t / dt, 0, len(q) - 1)
    i = x.astype(int)
    return q[i] + (q[np.minimum(i + 1, len(q) - 1)] - q[i]) * (x - i)[:, None]


def states(qa, qb, dt, keys, times):
    closure = np.interp(times, [k.time for k in keys], [k.closure for k in keys])
    if closure.min() < 0 or closure.max() > s.GRIP_HOLD + 1e-8:
        raise ValueError("夹爪目标不符")
    gear = s.GEAR_OPEN + (s.GEAR_HOLD - s.GEAR_OPEN) * closure / s.GRIP_HOLD
    return list(
        zip(
            times,
            sample(qa, times, dt),
            sample(qb, times, dt),
            gear,
            closure >= s.GRIP_HOLD - 1e-7,
            strict=True,
        )
    )


def check(key, rig, frames, qa, qb, dt, keys):
    gaps = s.check(rig, frames)
    cid = rig.m.camera("pov").id
    focal = s.H / 2 / np.tan(np.radians(s.VFOV_DEG / 2))
    glyph = np.array([[-0.36, -0.30], [-0.36, 0.30], [0.44, 0.30], [0.14, 0], [0.44, -0.30]])
    surface = s.R_BALL * np.column_stack([np.sqrt(1 - (glyph**2).sum(axis=1)), glyph])
    uv = []
    centers = []
    lenses = []
    held_history = []
    seat_error = []
    orient_error = []
    extent = 0.0
    min_stand = 0.3
    for t, a, b, gear, held in frames:
        rig.pose(a, b, gear, held)
        lens = rig.d.cam_xpos[cid].copy()
        ball = rig.d.xpos[rig.ball].copy()
        ball_R = rig.d.xmat[rig.ball].reshape(3, 3)
        cam_R = rig.d.cam_xmat[cid].reshape(3, 3)
        pts = np.vstack([ball, ball + surface @ ball_R.T])
        rel = (pts - lens) @ cam_R
        if -rel[0, 2] <= s.R_BALL:
            raise ValueError("球体过近")
        uv.append(focal * rel[:, :2] / -rel[:, 2, None])
        xy = rel[0, :2]
        depth = -rel[0, 2]
        angle = np.arctan2(abs(xy), depth) + np.arcsin(s.R_BALL / np.hypot(xy, depth))
        extent = max(extent, np.max(focal * np.tan(angle) / [s.W / 2, s.H / 2]))
        centers.append(ball)
        lenses.append(lens)
        min_stand = min(min_stand, s.gap(rig.m, rig.d, rig.G["ball"], rig.G["转盘"]))
        if held_history and held != held_history[-1]:
            R = rig.d.site_xmat[rig.A.sid].reshape(3, 3)
            seat_error.append(np.linalg.norm(rig.d.site_xpos[rig.A.sid] + R @ s.OFF - s.NEST) * 1000)
            orient_error.append(np.degrees(np.linalg.norm(s.rotvec((R @ s.K_REL) @ s.R_REST.T))))
        held_history.append(held)
    uv, centers, lenses = np.array(uv), np.array(centers), np.array(lenses)
    times = np.array([f[0] for f in frames])
    moving = [np.abs(np.diff(q, axis=0)).max(axis=1) / dt > np.radians(0.5) for q in (qa, qb)]
    overlap = float(np.count_nonzero(moving[0] & moving[1]) * dt)
    metrics = dict(
        duration_s=round((len(qa) - 1) * dt, 5),
        samples_per_arm=len(qa),
        simultaneous_motion_s=round(overlap, 3),
        clearance_m={k: round(float(v[0]), 5) for k, v in gaps.items()},
        ball_to_stand_m=round(float(min_stand), 5),
        ball_frame_extent=round(float(extent), 4),
    )
    if key == "lock":
        az = np.unwrap(np.arctan2((lenses - centers)[:, 1], (lenses - centers)[:, 0]))
        metrics.update(
            center_drift_px=float(np.linalg.norm(uv[:, 0], axis=1).max()),
            mark_drift_px=float(np.linalg.norm(uv[:, 1:] - uv[0, 1:], axis=2).max()),
            orbit_deg=float(np.degrees(np.ptp(az))),
        )
    elif key == "chase":
        start = lambda path: times[np.flatnonzero(np.linalg.norm(path - path[0], axis=1) >= 0.002)[0]]
        metrics.update(
            lead_s=float(start(lenses) - start(centers)),
            sideways_px=float(abs(uv[:, 0, 0]).max()),
            finish_offset_px=float(np.linalg.norm(uv[-1, 0])),
        )
    else:
        metrics.update(
            max_lift_cm=float(100 * (centers[:, 2].max() - s.NEST[2])),
            grip_switches=len(seat_error),
            grip_position_error_mm=max(seat_error, default=0),
            grip_orientation_error_deg=max(orient_error, default=0),
            joint_loop_error_rad=float(max(np.max(abs(q[0] - q[-1])) for q in (qa, qb))),
            opens_at_both_ends=bool(
                not held_history[0] and not held_history[-1] and keys[0].closure == keys[-1].closure == 0
            ),
        )
    print(key, json.dumps(metrics, ensure_ascii=False), flush=True)
    if extent >= 1 or min_stand < -0.001 or min(v[0] for v in gaps.values()) < 0.003 or overlap < 1:
        raise ValueError("构图、模型净空或双臂共同运动时间未通过")
    if key == "lock" and (
        metrics["center_drift_px"] > 5 or metrics["mark_drift_px"] > 6 or metrics["orbit_deg"] < 12
    ):
        raise ValueError("绕拍或标记锁定未通过")
    if key == "chase" and (
        metrics["lead_s"] < 0.25 or metrics["sideways_px"] < 60 or metrics["finish_offset_px"] > 5
    ):
        raise ValueError("追拍时间差或收回画心未通过")
    if key == "loop" and (
        metrics["grip_switches"] != 2
        or not metrics["opens_at_both_ends"]
        or metrics["grip_position_error_mm"] > 1
        or metrics["grip_orientation_error_deg"] > 1
        or metrics["max_lift_cm"] < 9
        or metrics["joint_loop_error_rad"] > 1e-6
    ):
        raise ValueError("取放衔接或首尾姿态未闭合")
    return metrics


def render(key, rig, frames, folder):
    with tempfile.TemporaryDirectory(dir=folder) as tmp, ExitStack() as stack:
        film = s.Film(rig)
        stack.callback(film.close)
        outputs = [Path(tmp) / n for n in ("camera.mp4", "comparison.mp4")]
        with ExitStack() as enc:
            pov, duo = [enc.enter_context(s.encode(p, f"{s.W * k}x{s.H}")) for k, p in enumerate(outputs, 1)]
            for t, a, b, gear, held in frames:
                rig.pose(a, b, gear, held)
                right = film.view("pov", film.o_pov)
                left = s.stamp(film.view("over", film.o_over), f"{TITLES[key]}  ·  {t:.1f} s", 14, 14, 22)
                pov.stdin.write(right.tobytes())
                duo.stdin.write(np.hstack([left, right]).tobytes())
            for proc in (pov, duo):
                proc.stdin.close()
                if proc.wait(timeout=60):
                    raise RuntimeError("FFmpeg 编码失败")
        for file in outputs:
            file.replace(folder / file.name)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=["check", "render"])
    cli.add_argument("shot", choices=TITLES)
    cli.add_argument("--projects", type=Path, default=HERE / "takes")
    cli.add_argument("--out", type=Path, default=HERE / "out")
    args = cli.parse_args()
    rig = s.Rig()
    project = Project.model_validate_json((args.projects / args.shot / "project.json").read_bytes())
    a, b, beats = trajectories(project, rig)
    qa, qb, dt, keys = np.asarray(a.q), np.asarray(b.q), a.dt, a.gripper
    end = (len(qa) - 1) * dt
    film_times = np.arange(int(np.ceil(end * s.FPS - 1e-8))) / s.FPS
    checked = np.unique(np.r_[film_times, end, beats, [k.time for k in keys]])
    metrics = check(args.shot, rig, states(qa, qb, dt, keys, checked), qa, qb, dt, keys)
    dest = args.out / args.shot
    dest.mkdir(exist_ok=True, parents=True)
    (dest / "check.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )
    packed = {
        "a": a.model_dump(mode="json", exclude_none=True),
        "b": b.model_dump(mode="json", exclude_none=True),
        "marks": {node.name: t for node, t in zip(project.tracks["a"].nodes, beats, strict=True)},
    }
    (dest / "trajectory.json").write_text(
        json.dumps(packed, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    if args.mode == "render":
        render(args.shot, rig, states(qa, qb, dt, keys, film_times), dest)
