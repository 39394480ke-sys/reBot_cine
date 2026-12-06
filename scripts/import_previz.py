"""Turn a two-arm joint table from a previz (PR #24, previz/ball_ad/白模/关节角_v5.csv) into a
two-track project, slowed down to our limits, and put it in the project library of both boards.

    python scripts/import_previz.py 关节角_v5.csv              plan on the Mac service, save, sync both boards
    python scripts/import_previz.py 关节角_v5.csv --offline    plan here with the factory P7 configs, write JSON only

The table has one row per frame (time_s) and a_joint1_rad … a_joint7_rad, b_joint1_rad … b_joint7_rad.
Each arm's motion becomes nodes joined by joint edges:
- a stretch where an arm stands still (every joint slower than STILL_SPEED for at least STILL_MIN)
  becomes a stop node with that dwell; a still start is the first node's dwell, so both tracks keep
  the table's timing from project time 0 (the first frame where either arm moves);
- while it moves, a node every STEP frames (the planner passes through them with continuous speed).

Slowing down: the planner fits each move of each track to 97% of that arm's limits (with the
pause reserve) on its own, which would pull the two arms apart. So both tracks are planned once,
the largest stretch any move of either arm needs is taken, and every duration and dwell of both
tracks is multiplied by it (plus SLACK). Then no move is stretched further and both arms keep one
timeline, only slower. The gripper arm's nodes take the table's gripper_gear as closure (gear / 11);
the planner and the board turn that into a linear change between nodes.

The previz placement (摆位_v5.csv) is printed for comparison with data/computer/scene.json: planning
on the Mac checks the two arms against each other where scene.json places them, not the previz.

A <table>.meta.json next to the table (written by previz/ball_cine) replaces the v5 defaults: which
arm slot holds the camera, the one-take span and marks, and the placement (already in scene.json's
frame). --traj-out writes both planned trajectories (and the marks in real time) so the previz can
be rendered again on the slowed-down timeline.

Nothing here sends a motion command: it only saves a project and runs the project sync.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shared.contracts import CameraProfile, CameraRef, Edge, Node, PlanResult, Project, RobotConfig, Track  # noqa: E402
import pinocchio as pin  # noqa: E402

from shared.planner.paths import R_EFF  # noqa: E402
from shared.validation import ArmModel  # noqa: E402

STEP = 3  # frames between two pass-through nodes (30 fps table: 0.1 s)
STILL_SPEED = 0.02  # rad/s, an arm is standing still when every joint is slower than this …
STILL_MIN = 0.2  # s … for at least this long
MIN_EDGE = 0.002  # m of camera pseudo-arclength (as the planner measures it): shorter edges are merged
MIN_STOP_EDGE = 0.0005  # m, an edge shorter than this (planner: 0.1 mm) is folded into a dwell
JUMP_MIN = 0.01  # rad
JUMP_FACTOR = 3.0
JUMP_SPREAD = 0.3  # s
SG_WINDOW = 7  # frames
BREAK_COS = 0.5  # the joint velocity turns by more than 60° from one frame to the next: a stop there
BREAK_JUMP = 2.5  # or one frame is this much faster than its neighbour (a jump in the table): a stop there
RATIO_MAX = 6.0  # rad per m: no pass-through node where the joints turn more than this per camera pseudo-arclength
SLACK = 1.03  # on top of a stretch the planner asked for, so the next round fits it
STRETCH_TOL = 0.002  # the planner rounds every move to whole samples: smaller stretches do not count
RESIDUAL = 0.02  # after the first round, stretches this small are left (a few ms; they can keep coming back)
MAX_ROUNDS = 12
ONE_TAKE = (2.0, 9.9)  # s in the table: shots 2 to 5, one take (拍摄脚本.md)
ONE_TAKE_MARKS = [(3.72, "球停住"), (7.35, "正脸"), (9.88, "碰上")]  # ball_v5.py T3, T5, T_HIT
ARMS = ("a", "b")
# 摆位_v5.csv: base origin (x, y m, yaw rad) of the table's A (camera) and B (gripper) arm, lightbox frame
PLACEMENT = {"a": (0.0, -0.92, np.pi / 2), "b": (0.58, 0.02, np.pi)}
GEAR_CLOSED = 11.0  # gripper_gear in the table: 0 fully open … 11 closed (README); closure = gear / 11


def read_table(path: Path, camera_arm: str = "a") -> tuple[np.ndarray, dict[str, np.ndarray], np.ndarray]:
    """Frame times, each arm slot's joints (the table's A is the camera arm, B the gripper arm) and
    the gripper gear column."""
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig")))
    t = np.array([float(r["time_s"]) for r in rows])
    cols = {"a": "a", "b": "b"} if camera_arm == "a" else {"a": "b", "b": "a"}
    q = {a: np.array([[float(r[f"{cols[a]}_joint{j}_rad"]) for j in range(1, 8)] for r in rows]) for a in ARMS}
    gear = np.array([float(r.get("gripper_gear") or 0) for r in rows])
    return t, {a: smooth(t, q[a]) for a in ARMS}, gear


def smooth(t: np.ndarray, q: np.ndarray) -> np.ndarray:
    """The table with its jumps spread out and its frame-to-frame jitter filtered.

    - A jump (one frame moving JUMP_FACTOR times further than the frames around it, at least
      JUMP_MIN): the extra step is spread over JUMP_SPREAD seconds with a smoothstep. Such a step is
      a seam in the previz; the real arm cannot take it in one frame.
    - Then a Savitzky-Golay filter (SG_WINDOW frames, cubic) on every joint while the arm moves;
      frames where it stands still stay as they are.
    """
    from scipy.signal import savgol_filter

    q = q.copy()
    dt = float(np.median(np.diff(t)))
    w = max(1, int(round(JUMP_SPREAD / dt / 2)))
    for i in range(2, len(q) - 3):
        step = q[i + 1] - q[i]
        around = (q[i] - q[i - 1] + q[i + 2] - q[i + 1]) / 2
        extra = step - around
        if np.abs(extra).max() >= JUMP_MIN and np.abs(step).max() > JUMP_FACTOR * max(np.abs(around).max(), 1e-4):
            k = np.arange(len(q))
            x = np.clip((k - (i + 0.5 - w)) / (2 * w), 0.0, 1.0)
            ramp = x * x * x * (x * (6 * x - 15) + 10)  # smoothstep from 0 to 1 across the window
            q += np.outer(ramp - (k > i), extra)
    moving = ~np.concatenate([still_frames(t, q), [True]])
    filtered = savgol_filter(q, SG_WINDOW, 3, axis=0, mode="interp")
    q[moving] = filtered[moving]
    return q


def still_frames(t: np.ndarray, q: np.ndarray) -> np.ndarray:
    """still[i]: the arm stands still over frame i → i+1, counting only runs of STILL_MIN or more."""
    speed = np.abs(np.diff(q, axis=0)).max(axis=1) / np.diff(t)
    still = speed < STILL_SPEED
    out = np.zeros_like(still)
    i = 0
    while i < len(still):
        if still[i]:
            j = i
            while j < len(still) and still[j]:
                j += 1
            if t[j] - t[i] >= STILL_MIN or i == 0 or j == len(still):  # a still start or end always counts
                out[i:j] = True
            i = j
        else:
            i += 1
    return out


def keyframes(t, q, still, arm: ArmModel, camera: CameraProfile, first: int, last: int):
    """[[frame, stop, dwell end frame]] from frame `first` to `last`.

    Stops: still stretches, and breaks (the table jumps: one frame much faster than the next or
    previous, or the joints turn back). Pass-through nodes every STEP frames, but only where the
    camera moves well compared with the joints: the planner times a move along the camera's
    pseudo-arclength, and where the camera hardly moves while the joints turn a lot, several nodes
    in a row make q(s) so uneven that the whole move must be slowed down; one joint edge across
    such a stretch is smooth.
    """
    poses = [arm.camera_se3(x, camera) for x in q]
    ds = np.array([np.linalg.norm(poses[i + 1].translation - poses[i].translation)
                   + R_EFF * np.linalg.norm(pin.log3(poses[i].rotation.T @ poses[i + 1].rotation))
                   for i in range(len(q) - 1)])  # camera pseudo-arclength per frame, as the planner measures it
    v = np.diff(q, axis=0)
    dq = np.abs(v).max(axis=1)
    brk = np.zeros(len(q), dtype=bool)  # a stop at this frame
    for i in range(1, len(v)):
        if still[i - 1] or still[i] or min(dq[i - 1], dq[i]) < 1e-5:
            continue
        cos = v[i - 1] @ v[i] / (np.linalg.norm(v[i - 1]) * np.linalg.norm(v[i]))
        jump = max(dq[i - 1], dq[i]) / min(dq[i - 1], dq[i])
        if cos < BREAK_COS or jump > BREAK_JUMP:
            brk[i] = True
    pass_ok = np.zeros(len(q), dtype=bool)
    for i in range(1, len(q) - 1):
        pass_ok[i] = max(dq[i - 1], dq[i]) <= RATIO_MAX * min(ds[i - 1], ds[i])

    keys: list[list] = []
    i = first
    while True:
        if i < last and still[i]:  # a still stretch: one stop node, dwell until the arm moves again
            j = i
            while j < last and still[j]:
                j += 1
            keys.append([i, True, j])
            i = j
            if i >= last:
                break
            continue
        if not keys or keys[-1][2] != i:
            keys.append([i, bool(brk[i]), i])
        if i >= last:
            break
        # next node: a stop or break within STEP frames, else STEP frames on where a pass-through
        # node may go, else on to where one may go or the next stop
        j = i + 1
        while j < last and not (still[j] or brk[j]) and not (j - i >= STEP and pass_ok[j] and ds[i:j].sum() >= MIN_EDGE):
            j += 1
        i = j
    # an edge the camera hardly moves along (the planner calls it DEGENERATE): its two nodes become
    # one stop that dwells over both, so the timing stays as in the table
    merged = [keys[0]]
    for k in keys[1:]:
        prev = merged[-1]
        if ds[prev[2]:k[0]].sum() < MIN_STOP_EDGE:
            prev[1], prev[2] = True, k[2]
        else:
            merged.append(k)
    merged[0][1] = merged[-1][1] = True  # the planner makes them stops anyway
    return merged


def build(t, qs, configs, cameras, rate: np.ndarray, name: str, project_id: str,
          closure: dict[str, np.ndarray] | None = None) -> tuple[Project, dict]:
    """The project, with frame interval i → i+1 of the table taking rate[i] times as long, and for
    each arm the table frame of every node (node id → frame). closure: per arm slot, the gripper
    closure of every frame (0 open … 1 closed); each node of that arm gets the closure where it
    leaves (a stop: at the end of its dwell, so the gripper moves during the dwell as in the table;
    between nodes it changes linearly)."""
    closure = closure or {}
    clock = np.concatenate([[0.0], np.cumsum(np.diff(t) * rate)])  # project time of each table frame
    moving = [i for a in ARMS for i in np.nonzero(~still_frames(t, qs[a]))[0]]
    first, last_any = min(moving), max(moving) + 1  # project time 0 = first frame where an arm moves
    tracks, frames = {}, {}
    for a in ARMS:
        q = qs[a]
        arm = ArmModel(configs[a])
        keys = keyframes(t, q, still_frames(t, q), arm, cameras[a], first, last_any)
        nodes, edges = [], []
        for n, (i, stop, j) in enumerate(keys):
            nodes.append(Node(id=f"{a}{n}", name=f"{t[i]:.2f}s", q=q[i].tolist(),
                              pose=arm.camera_pose(q[i], cameras[a]), stop=stop,
                              dwell=round(clock[j] - clock[i], 4) if stop else 0.0,
                              gripper=round(float(closure[a][j]), 4) if a in closure else None,
                              canvas_xy=[(n % 12) * 90.0, (n // 12) * 70.0]))
            if n:
                edges.append(Edge(**{"id": f"{a}e{n}", "from": nodes[-2].id, "to": nodes[-1].id, "type": "joint",
                                     "duration": round(clock[i] - clock[keys[n - 1][2]], 4)}))
        tracks[a] = Track(robot_config_version=configs[a].version,
                          camera=CameraRef(name=cameras[a].name, version=cameras[a].version),
                          nodes=nodes, edges=edges)
        frames[a] = {nd.id: (k[0], k[2]) for nd, k in zip(nodes, keys)}
    return Project(id=project_id, name=name, tracks=tracks, updated_at=datetime.now(timezone.utc)), frames


def stretched_moves(result: PlanResult, track: Track, frames: dict) -> list[tuple[int, int, float]]:
    """(first frame, last frame, factor) of every move the planner had to stretch."""
    asked = {(e.from_, e.to): e.duration for e in track.edges}
    stops = {nd.id for nd in track.nodes if nd.stop}
    stops |= {track.nodes[0].id, track.nodes[-1].id}
    out, start, k = [], None, 1.0
    for iv in result.intervals:
        if iv.from_ in stops:
            start, k = frames[iv.from_][1], 1.0
        k = max(k, iv.duration / asked[(iv.from_, iv.to)])
        if iv.to in stops and k > 1.0 + STRETCH_TOL:
            out.append((start, frames[iv.to][0], k))
    return out


def report(result: PlanResult, a: str) -> None:
    if not result.ok:
        for issue in result.issues:
            print(f"  {a.upper()} 臂：{issue.message}")
        raise SystemExit(f"{a.upper()} 臂编排没通过")
    traj = result.trajectory
    print(f"  {a.upper()} 臂：{len(result.node_times)} 个节点，轨迹 {(len(traj.q) - 1) * traj.dt:.2f} s")


class Mac:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # local: never through a proxy

    def call(self, method: str, path: str, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=120) as r:
                text = r.read()
        except urllib.error.HTTPError as e:
            raise SystemExit(f"{method} {path}：{e.code} {e.read().decode(errors='replace')}")
        return json.loads(text) if text else None


def board_camera(mac: Mac, a: str) -> str:
    """Name of the camera mounted on arm a's board now (read from its status push, no control taken)."""
    import asyncio
    import websockets
    arms = {x["id"]: x for x in mac.call("GET", "/api/settings")["arms"]}
    if a not in arms:
        raise SystemExit(f"臂清单里没有 {a.upper()} 臂（启动器里先添加）")
    url = f"ws://{arms[a]['host']}:{arms[a]['port']}/ws/control?client_id=import-previz-{uuid.uuid4()}"

    async def first_status():
        async with websockets.connect(url, open_timeout=3, proxy=None) as ws:
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 3))
                if "state" in msg:
                    return msg["camera"]["name"]
    return asyncio.run(first_status())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("table", type=Path, help="关节角表 CSV")
    ap.add_argument("--name", default="小球广告 v5（白模导入）")
    ap.add_argument("--id", default=None, help="工程 id；不写就新建一个（再导一次会多一个工程）")
    ap.add_argument("--mac", default="http://localhost:8001", help="Mac 本地服务")
    ap.add_argument("--camera-arm", choices=ARMS, default="a",
                    help="拿相机的那台是哪个臂位（表里的 A 是相机臂、B 是夹爪臂）")
    ap.add_argument("--offline", action="store_true", help="不连 Mac 服务：用 P7 出厂配置在本机编排，只写 JSON")
    ap.add_argument("--duration", type=float, default=None,
                    help="不逐段放慢：整条按白模的节奏均匀拉到这么多秒（比白模短就是加快）。超了限制的地方编排器会把那一段单独拉长，两台就不同步了，会提示")
    ap.add_argument("--out", type=Path, default=None, help="另存一份工程 JSON")
    ap.add_argument("--traj-out", type=Path, default=None,
                    help="另存两台编排出的轨迹（JSON：a、b 两条 Trajectory，marks 是各标记的真机时刻），给白模按真机时间线渲染")
    args = ap.parse_args()

    # 表旁边的 <表名>.meta.json（previz/ball_cine 导表时写）：相机臂、一镜到底的时段、标记、摆位，替换下面 v5 的默认值
    global ONE_TAKE, ONE_TAKE_MARKS, PLACEMENT
    meta_path = args.table.with_suffix(".meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else None
    if meta:
        if args.camera_arm != meta["camera_arm"]:
            print(f"按 {meta_path.name}：相机臂是 {meta['camera_arm'].upper()}")
            args.camera_arm = meta["camera_arm"]
        ONE_TAKE = tuple(meta["one_take"])
        ONE_TAKE_MARKS = [tuple(m) for m in meta["marks"]]

    t, qs, gear = read_table(args.table, args.camera_arm)
    gripper = "ab"[ARMS.index(args.camera_arm) ^ 1]
    closure = {gripper: np.clip(gear / GEAR_CLOSED, 0.0, 1.0)} if np.ptp(gear) > 0 else {}
    project_id = args.id or f"previz-{uuid.uuid4().hex[:8]}"

    if args.offline:
        from shared.library.store import FACTORY_CONFIGS, ROBOT_DIR
        from shared.planner import plan as plan_local
        p7 = RobotConfig.model_validate_json(FACTORY_CONFIGS["p7"].read_text(encoding="utf-8"))
        none = CameraProfile.model_validate_json((ROBOT_DIR / "defaults" / "cameras" / "none.json").read_text(encoding="utf-8"))
        configs, cameras = {a: p7 for a in ARMS}, {a: none for a in ARMS}
        models = {a: ArmModel(p7) for a in ARMS}
        plan = lambda project, a: plan_local(project, a, configs[a], cameras[a], models[a])
    else:
        mac = Mac(args.mac)
        configs, cameras = {}, {}
        for a in ARMS:
            print(f"同步 {a.upper()} 臂的配置和相机缓存 …")
            mac.call("POST", f"/api/sync?arm={a}")
            configs[a] = RobotConfig.model_validate(mac.call("GET", f"/api/robot_config?arm={a}"))
            if len(configs[a].joint_names) != 7:
                raise SystemExit(f"{a.upper()} 臂不是 7 个关节，这张表是两台 P7 的")
            cam_name = board_camera(mac, a)
            cams = {c["name"]: c for c in mac.call("GET", f"/api/cameras?arm={a}")}
            cameras[a] = CameraProfile.model_validate(cams[cam_name])
            print(f"  配置 v{configs[a].version}{'' if configs[a].calibrated else '（未标定）'}，相机 {cam_name}")
        plan = lambda project, a: PlanResult.model_validate(
            mac.call("POST", f"/api/plan?arm={a}", project.model_dump(mode="json", by_alias=True)))

    rate = np.ones(len(t) - 1)
    if args.duration:
        project, frames = build(t, qs, configs, cameras, rate, args.name, project_id, closure)
        span = max(sum(e.duration for e in tr.edges) + sum(n.dwell for n in tr.nodes) for tr in project.tracks.values())
        rate *= args.duration / span
        print(f"整条均匀{'放慢' if rate[0] >= 1 else '加快'}到 {args.duration:.1f} s（白模 {span:.1f} s，{rate[0]:.2f} 倍）…")
        project, frames = build(t, qs, configs, cameras, rate, args.name, project_id, closure)
        results = {a: plan(project, a) for a in ARMS}
        moves = [m for a in ARMS for m in stretched_moves(results[a], project.tracks[a], frames[a])]
        if moves:
            print(f"  注意：有 {len(moves)} 段超了我们的限制，编排器把它们单独拉长了（最多 {max(k for _, _, k in moves):.2f} 倍），"
                  "真机上会比工程写的慢，两台也不再同步")
    else:
        print("编排两台，哪里超了我们的限制就在那一段把两台一起放慢 …")
    for round_ in range(1, MAX_ROUNDS + 1 if not args.duration else 1):
        project, frames = build(t, qs, configs, cameras, rate, args.name, project_id, closure)
        results = {a: plan(project, a) for a in ARMS}
        for a in ARMS:
            if not results[a].ok:
                report(results[a], a)
        moves = [m for a in ARMS for m in stretched_moves(results[a], project.tracks[a], frames[a])]
        if not moves or (round_ > 1 and max(k for _, _, k in moves) <= 1 + RESIDUAL):
            if moves:
                print(f"  剩 {len(moves)} 段只差 {max(k for _, _, k in moves) - 1:.1%} 以内，不再放慢")
            break
        need = np.ones_like(rate)  # where an A move and a B move overlap, the larger factor, not both
        for i, j, k in moves:
            need[i:j] = np.maximum(need[i:j], k * SLACK)
        rate *= need
        print(f"  第 {round_} 轮：{len(moves)} 段还要放慢，最多 {max(k for _, _, k in moves):.2f} 倍")
    else:
        if not args.duration:
            raise SystemExit(f"{MAX_ROUNDS} 轮以后还有动作被单独拉长，两台会不同步，没有导入")
    for a in ARMS:
        report(results[a], a)
    print(f"放慢倍数：{rate.min():.2f}–{rate.max():.2f}（按白模时间逐段不同，两台用同一条时间线）")
    shot = (t[:-1] >= ONE_TAKE[0]) & (t[:-1] < ONE_TAKE[1])
    print(f"一镜到底那段（白模 {ONE_TAKE[0]}–{ONE_TAKE[1]} s，{ONE_TAKE[1] - ONE_TAKE[0]:.1f} s）真机上 {np.sum(np.diff(t)[shot] * rate[shot]):.1f} s")
    ends = [(len(results[a].trajectory.q) - 1) * results[a].trajectory.dt for a in ARMS]
    print(f"真机上 A 轨 {ends[0]:.1f} s、B 轨 {ends[1]:.1f} s")
    clock = np.concatenate([[0.0], np.cumsum(np.diff(t) * rate)])
    zero = clock[min(i for a in ARMS for i in np.nonzero(~still_frames(t, qs[a]))[0])]
    real = lambda x: float(np.interp(x, t, clock) - zero)
    changing = np.diff(gear) != 0
    i = 0
    while i < len(changing):  # one line per run of frames where the gear keeps changing
        if changing[i]:
            j = i
            while j < len(changing) and changing[j]:
                j += 1
            print(f"  夹爪（{gripper.upper()} 臂）档位 {gear[i]:.1f} → {gear[j]:.1f}（闭合 {gear[i] / GEAR_CLOSED:.0%} → "
                  f"{gear[j] / GEAR_CLOSED:.0%}）：白模 {t[i]:.2f}–{t[j]:.2f} s，真机约 {real(t[i]):.1f}–{real(t[j]):.1f} s")
            i = j
        else:
            i += 1
    if meta:
        print("白模摆位（和 data/computer/scene.json 同一个世界坐标，导表时读的就是它）：")
        for a, (x, y, yaw) in sorted(meta["placement"].items()):
            print(f"  {a.upper()} 臂（{'相机' if a == args.camera_arm else '夹爪'}臂）：x {x:.3f} m，y {y:.3f} m，朝向 {yaw:.4f} rad")
    else:
        print("白模摆位（灯箱坐标；Mac 编排查两台之间的碰撞用的是 data/computer/scene.json 的摆位，和这里不一样时以那边为准）：")
        for a, (x, y, yaw) in PLACEMENT.items():
            slot = a if args.camera_arm == "a" else "ab"[ARMS.index(a) ^ 1]
            print(f"  {slot.upper()} 臂（白模{'相机' if a == 'a' else '夹爪'}臂）：x {x:.3f} m，y {y:.3f} m，朝向 {yaw:.4f} rad")
    for x, what in ONE_TAKE_MARKS:
        print(f"  {what}：白模 {x:.2f} s，真机 {real(x):.1f} s")

    if args.out:
        args.out.write_text(project.model_dump_json(by_alias=True, indent=1), encoding="utf-8")
        print(f"工程 JSON：{args.out}")
    if args.traj_out:
        out = {a: results[a].trajectory.model_dump(mode="json") for a in ARMS}
        out["marks"] = {what: real(x) for x, what in ONE_TAKE_MARKS}
        args.traj_out.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        print(f"轨迹 JSON：{args.traj_out}")
    if args.offline:
        return
    mac.call("PUT", f"/api/projects/{project.id}?arm=a", project.model_dump(mode="json", by_alias=True))
    for a in ARMS:
        r = mac.call("POST", f"/api/projects/sync?arm={a}")
        print(f"{a.upper()} 臂板子工程同步：{r}")
    print(f"已放进工程库：「{project.name}」（{project.id}）")


if __name__ == "__main__":
    main()
