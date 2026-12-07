"""Check or render the published dual-P7 shot orders using the local cine models."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import itertools
import math
from pathlib import Path
import sys
import tempfile

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from previz.ball_cine import ball_cine as scene
from shared.contracts import CameraProfile, Project
from shared.planner import plan
from shared.planner.collision import pair_checker
from shared.validation import ArmModel

ORDERS = ["-".join(order) for order in itertools.permutations(("dive", "arc", "roll"))]


def plan_order(project, rig):
    configs = {"a": rig.A.cfg, "b": rig.B.cfg}
    tool = CameraProfile.model_validate_json((ROOT / "shared/robot/defaults/cameras/none.json").read_bytes())
    results = {}
    for slot, cfg in configs.items():
        track = project.tracks[slot]
        if track.camera.name != tool.name or track.camera.version != tool.version:
            raise ValueError(f"{slot}: this preview expects the built-in none profile")
        result = plan(project, slot, cfg, tool, ArmModel(cfg))
        if not result.ok:
            raise ValueError(f"{slot}: " + "；".join(issue.message for issue in result.issues))
        results[slot] = result
    a, b = (results[slot].trajectory for slot in ("a", "b"))
    if a.dt != b.dt or len(a.q) != len(b.q):
        raise ValueError("两臂的采样时钟或总时长不同")
    beats = [
        [(node.node_id, round(node.time, 6)) for node in results[slot].node_times] for slot in ("a", "b")
    ]
    if beats[0] != beats[1]:
        raise ValueError("两臂的节点时刻不同")
    if not a.gripper or any(abs(k.closure - scene.GRIP_HOLD) > 1e-6 for k in a.gripper) or b.gripper:
        raise ValueError("本场景要求 A 全程持球，B 携带相机")
    qa, qb = np.asarray(a.q), np.asarray(b.q)
    arms = [
        (slot, cfg.mjcf, (tuple(scene.PLACE[slot].pos), scene.PLACE[slot].yaw))
        for slot, cfg in configs.items()
    ]
    hit = pair_checker(arms).check(qa, qb, a.dt)
    if hit:
        raise ValueError(hit.message(a.dt))
    return qa, qb, a.dt, beats[0]


def resample(q, times, dt):
    # Include the exact last sample when validating; video frames have fixed 30 Hz timestamps.
    x = np.clip(times / dt, 0, len(q) - 1)
    i = x.astype(int)
    return q[i] + (q[np.minimum(i + 1, len(q) - 1)] - q[i]) * (x - i)[:, None]


def check_scene(rig, times, qa, qb):
    states = [(t, a, b, scene.GEAR_HOLD, True) for t, a, b in zip(times, qa, qb, strict=True)]
    clearance = scene.check(rig, states)
    half_fov = np.tan(np.radians([scene.HFOV_DEG, scene.VFOV_DEG]) / 2)
    cam_id = rig.m.camera("pov").id
    max_extent = 0.0
    for t, a, b, gear, held in states:
        rig.pose(a, b, gear, held)
        ball = rig.d.xpos[rig.ball]
        for group in ("转盘", "白背景板"):
            value = scene.gap(rig.m, rig.d, rig.G["ball"], rig.G[group])
            label = "球–" + group
            if label not in clearance or value < clearance[label][0]:
                clearance[label] = value, t
        rel = rig.d.cam_xmat[cam_id].reshape(3, 3).T @ (ball - rig.d.cam_xpos[cam_id])
        depth = -rel[2]
        if depth <= scene.R_BALL:
            raise ValueError(f"{t:.2f}s: 球心越过镜头近面")
        tangent = np.arctan2(np.abs(rel[:2]), depth) + np.arcsin(scene.R_BALL / np.hypot(rel[:2], depth))
        extent = float(np.max(np.tan(tangent) / half_fov))
        if extent >= 1:
            raise ValueError(f"{t:.2f}s: 球体超出画幅 ({extent:.3f})")
        max_extent = max(max_extent, extent)
    for label, (distance, t) in clearance.items():
        if distance < 0.005:
            raise ValueError(f"{label}: {t:.2f}s 间距仅 {distance * 1000:.1f} mm")
    return clearance["A–B"][0], max_extent


def render(order, rig, qa, qb, output, compare):
    output.mkdir(parents=True, exist_ok=True)
    target = output / (order + ("-comparison.mp4" if compare else ".mp4"))
    with tempfile.TemporaryDirectory(dir=output) as tmp, ExitStack() as stack:
        temp = Path(tmp) / "preview.mp4"
        film = scene.Film(rig)
        stack.callback(film.close)
        width = scene.W * (2 if compare else 1)
        with scene.encode(temp, f"{width}x{scene.H}") as encoder:
            for i, (a, b) in enumerate(zip(qa, qb, strict=True)):
                rig.pose(a, b, scene.GEAR_HOLD, True)
                image = film.view("pov", film.o_pov)
                if compare:
                    over = scene.stamp(
                        film.view("over", film.o_over), f"双 P7  ·  {i / scene.FPS:.1f} s", 14, 14, 22
                    )
                    image = np.hstack([over, image])
                encoder.stdin.write(image.tobytes())
            encoder.stdin.close()
            if encoder.wait(timeout=60):
                raise RuntimeError("FFmpeg 编码失败")
        temp.replace(target)
    print(target, flush=True)


def run(order, args):
    project = Project.model_validate_json((HERE / order / "project.json").read_bytes())
    rig = scene.Rig()
    qa, qb, dt, beats = plan_order(project, rig)
    end = (len(qa) - 1) * dt
    nframes = math.ceil(end * scene.FPS - 1e-8)
    times = np.arange(nframes) / scene.FPS
    checks = np.unique(np.r_[times, end, [t for _, t in beats]])
    clearance, extent = check_scene(rig, checks, resample(qa, checks, dt), resample(qb, checks, dt))
    print(
        f"{order}: {end:.3f} s | {len(qa)} 点/臂 | 双臂含球最近 {clearance * 100:.1f} cm | 球体最外缘距画心（相对半幅） {extent:.1%}",
        flush=True,
    )
    if args.mode == "render":
        render(order, rig, resample(qa, times, dt), resample(qb, times, dt), args.out, args.compare)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=["check", "render"])
    cli.add_argument("order", choices=[*ORDERS, "all"])
    cli.add_argument("--out", type=Path, default=HERE / "out")
    cli.add_argument("--compare", action="store_true", help="在成片左侧并排显示两臂旁观视角")
    args = cli.parse_args()
    for item in ORDERS if args.order == "all" else [args.order]:
        run(item, args)
