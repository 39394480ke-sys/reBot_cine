"""Generate and validate cine v2 light-bar projects on the Mac. Network access is GET only."""
import argparse
import csv
import json
import math
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit
from urllib.request import urlopen
from uuid import uuid4

import numpy as np

# The asset PR targets p7. Use the dual-arm controller's own contracts and planner from main.
REPO = Path.cwd()
HERE = Path(__file__).resolve().parent
if not (REPO / "shared/contracts/arms.py").is_file():
    sys.exit("请从队长私有 main 双臂控制台仓库根目录运行本脚本（PR 的 p7 基线是旧单轨控制台）。")
sys.path.insert(0, str(REPO))
from shared.contracts import ArmList, CameraProfile, CameraRef, Edge, Node, Project, RobotConfig, Scene, Track
from shared.planner import plan
from shared.planner.collision import pair_checker
from shared.validation import ArmModel

MODEL_DIR = REPO / "shared/robot"
ROLES = ("left", "right")
LABEL = {"left": "左 · 暖橙", "right": "右 · 冰蓝"}
JOINTS = [f"joint{i}" for i in range(1, 8)]
FRAMES = (0, 32, 48, 64, 87, 121, 136, 152)
ARRIVALS = (0, 32/24, 48/24, 64/24, 3.60, 121/24, 136/24, 6.30)
DWELL = (0.45, 0, 0, 0, 0.75, 0, 0, 0.70)
NAMES = ("暖光起点", "送灯", "双色交接", "退暖灯", "冷光定格", "回到双色", "收势", "双色终点")


def get_json(url):
    with urlopen(url, timeout=8) as response:
        return json.load(response)


def read_profiles(args, slots):
    factory = RobotConfig.model_validate_json((MODEL_DIR / "p7/defaults/robot_config.json").read_bytes())
    if args.preview:
        empty = CameraProfile.model_validate_json((MODEL_DIR / "defaults/cameras/none.json").read_bytes())
        return {role: (factory, empty) for role in ROLES}
    console = args.console.rstrip("/")
    if urlsplit(console).scheme not in ("http", "https"):
        raise ValueError("控制台地址应以 http:// 或 https:// 开头")
    entries = ArmList.model_validate(get_json(console + "/api/settings"))
    if len(entries.arms) != 2:
        raise ValueError("控制台设置里需要有两台不同的 P7")
    result = {}
    for role, name in zip(ROLES, (args.left_tool, args.right_tool), strict=True):
        entry = entries.get(slots[role])
        host = f"[{entry.host}]" if ":" in entry.host and not entry.host.startswith("[") else entry.host
        base = f"http://{host}:{entry.port}/api/"
        cfg = RobotConfig.model_validate(get_json(base + "robot_config"))
        tool = CameraProfile.model_validate(get_json(base + "cameras/" + quote(name, safe="")))
        state = get_json(base + "status")
        if state["is_sim"] or state["fault"]:
            raise ValueError(f"{role}/{entry.name} 在仿真模式或报告故障，请在控制台核对状态")
        if (not cfg.calibrated or cfg.real_driver != "airbot_p7" or cfg.joint_names != JOINTS
                or (cfg.urdf, cfg.mjcf) != (factory.urdf, factory.mjcf)):
            raise ValueError(f"{role}/{entry.name} 的 P7 型号、七轴顺序或标定状态不符")
        if tool.name != name or state["robot_config_version"] != cfg.version:
            raise ValueError(f"{role}/{entry.name} 配置有变，请重新核对板和工具")
        print(f"{role} → {entry.id.upper()} {entry.name} @ {entry.host}:{entry.port}，工具 {name} v{tool.version}")
        result[role] = cfg, tool
    return result


def read_joints():
    with (HERE.parent / "joints.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    times = [float(row["time_s"]) for row in rows]
    if len(rows) != 168 or not np.allclose(times, np.arange(168) / 24, atol=1e-8, rtol=0):
        raise ValueError("需要这版 24 fps、168 帧的 joints.csv")
    data = {role: np.array([[float(row[f"{tag}_j{i}_rad"]) for i in range(1, 8)] for row in rows])
            for role, tag in zip(ROLES, ("L", "R"))}
    if not all(np.isfinite(q).all() for q in data.values()):
        raise ValueError("关节表含有非有限数值")
    return data


def build(args):
    slots = {"left": args.left_slot, "right": "a" if args.left_slot == "b" else "b"}
    profiles = read_profiles(args, slots)
    if len({cfg.sample_rate for cfg, tool in profiles.values()}) != 1:
        raise ValueError("两块板的采样率不同，不能按同一个时间网格检查双轨")
    scene = Scene(arms=[dict(arm=slots["left"], pos=[-.29, -.54, 0], yaw=math.radians(100)),
                        dict(arm=slots["right"], pos=[.29, -.54, 0], yaw=math.radians(80))],
                  turntable_diameter=.13, target=[0, 0, .143])
    data = read_joints()
    tracks, models = {}, {}
    if not math.isfinite(args.time_scale) or args.time_scale < 1:
        raise ValueError("--time-scale 需要大于或等于 1 的有限倍数")
    dwell = np.array(DWELL) * args.time_scale
    durations = np.diff(ARRIVALS) * args.time_scale - dwell[:-1]
    for role, (cfg, tool) in profiles.items():
        arm = models[role] = ArmModel(cfg)
        frames = list(FRAMES)
        if args.reduced_reach:
            # Retain a measured pose from the same source sweep; never clip a joint independently.
            if role == "left":
                frames[0] = 28
            else:
                frames[4] = 69
        nodes = []
        for i, f in enumerate(frames):
            q = data[role][f]
            if np.any(q < cfg.q_min) or np.any(q > cfg.q_max):
                raise ValueError(f"{LABEL[role]} 白模帧 {f} 超出本板关节限位。核对配置；旧 J4 上限可试 --reduced-reach。")
            nodes.append(Node(id=f"n{i}", name=NAMES[i], q=q.tolist(), pose=arm.camera_pose(q, tool),
                              stop=dwell[i] > 0, dwell=dwell[i], canvas_xy=[40+160*i, 100]))
        edges = [Edge(id=f"e{i}", from_=nodes[i].id, to=nodes[i+1].id, type="joint", duration=t)
                 for i, t in enumerate(durations)]
        tracks[slots[role]] = Track(robot_config_version=cfg.version, camera=CameraRef(name=tool.name, version=tool.version),
                                   nodes=nodes, edges=edges)

    stamp = datetime.now(timezone.utc)
    def project(name, selection):
        return Project(id=str(uuid4()), name=name, tracks=selection, updated_at=stamp)

    prefix = "移灯样例" if args.preview else "现场移灯"
    if args.time_scale != 1:
        prefix += f" · 慢排 ×{args.time_scale:g}"
    if args.reduced_reach:
        prefix += " · 收短行程"
    both = project(prefix + " · 双 P7 同步", tracks)
    # The planner may stretch either continuous move to meet the board's V/A/jerk limits.
    # Ask both arms for the same durations and replan until every beat agrees.
    for _ in range(5):
        requested = durations.copy()
        results = {}
        for role, (cfg, tool) in profiles.items():
            result = plan(both, slots[role], cfg, tool, models[role])
            if not result.ok:
                raise ValueError(f"{LABEL[role]} 规划失败：" + "；".join(i.message for i in result.issues))
            results[role] = result
            requested = np.maximum(requested, [iv.duration for iv in result.intervals])
        if np.max(requested - durations) < 1e-7:
            break
        durations = np.ceil((requested + .002) * 100) / 100
        for track in both.tracks.values():
            for edge, t in zip(track.edges, durations, strict=True):
                edge.duration = float(t)
    else:
        raise ValueError("两轨节拍没有收敛")
    left, right = (results[role].trajectory for role in ROLES)
    seconds = (len(left.q)-1) * left.dt
    beats = [n.time for n in results["left"].node_times]
    if len(left.q) != len(right.q) or not np.allclose(beats, [n.time for n in results["right"].node_times], atol=1e-6, rtol=0):
        raise ValueError("左右臂采样数或节点到达时刻不一致")
    pair = [(LABEL[r], profiles[r][0].mjcf, (tuple(p.pos), p.yaw)) for r, p in zip(ROLES, scene.arms, strict=True)]
    hit = pair_checker(pair).check(np.asarray(left.q), np.asarray(right.q), left.dt)
    if hit:
        raise ValueError(hit.message(left.dt))
    exports = {"both.project.json": both, "scene.json": scene}
    for role in ROLES:
        slot = slots[role]
        exports[f"{role}.project.json"] = project(prefix + " · " + LABEL[role], {slot: both.tracks[slot]})
    timing = dict(left_slot=slots["left"], right_slot=slots["right"], reduced_reach=args.reduced_reach,
                  time_scale=args.time_scale, duration_s=round(seconds, 6), samples_per_arm=len(left.q), dt=left.dt,
                  node_arrival_s=dict(zip(NAMES, (round(t, 6) for t in beats), strict=True)))
    dest = args.out.resolve()
    if dest.exists():
        raise ValueError(f"输出目录已存在，请换一个新目录：{dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        folder = Path(tmp) / "field"
        folder.mkdir()
        for file, obj in exports.items():
            (folder / file).write_text(obj.model_dump_json(indent=2, by_alias=True, exclude_none=True)+"\n", encoding="utf-8")
        (folder / "timing.json").write_text(json.dumps(timing, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
        folder.rename(dest)
    print(f"左右各 {len(left.q)} 个采样，同步规划 {seconds:.3f} 秒 → {dest}")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preview", action="store_true", help="使用本地 P7 出厂配置和内置 none 工具")
    mode.add_argument("--console", help="Mac 双臂控制台 URL：只读设置，再读两板配置")
    parser.add_argument("--left-slot", required=True, choices=["a", "b"], help="面向可乐瓶时，暖橙左臂的控制台槽位")
    parser.add_argument("--left-tool", help="左板当前挂载的工具配置名")
    parser.add_argument("--right-tool", help="右板当前挂载的工具配置名")
    parser.add_argument("--reduced-reach", action="store_true", help="近瓶端改用同一路径上收回少许的两个实有姿态")
    parser.add_argument("--time-scale", type=float, default=1, help="将原始节拍拉长，例如空载排练用 3；规划器可再延长")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.console and not (args.left_tool and args.right_tool):
        parser.error("现场生成需要 --left-tool 和 --right-tool")
    try:
        build(args)
    except (ValueError, OSError, KeyError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
