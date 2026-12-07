"""Measure where arm B really stands relative to arm A by touching the same points with both tips,
and compare with data/computer/scene.json.

    python scripts/measure_scene.py                    record with both boards, then solve
    python scripts/measure_scene.py --solve 文件.json  solve a saved recording again (e.g. with other --tip-a/--tip-b)
    python scripts/measure_scene.py --write            … and write B's measured placement into scene.json

How to measure: put both arms in hand-guiding (手推) on the console page. Mark 5–6 points on the table
(tape crosses), spread as far apart as both arms reach (≥ 20 cm apart: 1 mm over 30 cm is 0.2°).
For each point, press arm A's tip on the mark and press Enter, then arm B's tip and Enter. Keep both
tools pointing straight down: an error in the tip length then only moves the point up or down, not
sideways, so the placement on the table stays right.

Tips (tool0 frame, +Z out of the flange): A, the prop arm with the G2P gripper, fully closed, the
middle of the fingertips, 150 mm (G2P model in previz/ball_cine/models: 150.0 mm closed, 127–137 mm
open); B, the camera arm, the centre of the 18.3 mm printed disc on the flange.

Solve: each touch gives the tip in its arm's base frame (forward kinematics of the measured joints).
A shift in the table plane is fitted between the two point sets, with the two bases kept square
to each other as scene.json has them (--free-yaw fits the turn too), plus a mean height difference. With A kept where scene.json puts it, that gives B's measured placement, the
error against scene.json, and how to move B's base to match it.

Read only: it listens to the status the boards push and never takes control or sends a command.
Recordings are saved after every touch to data/computer/scene_measure/ (joints, so they can be
solved again). Metres and radians in files; millimetres and degrees only in what it prints.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import threading
import time
import urllib.request
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from computer.service.local import load_settings  # noqa: E402
from shared.contracts import RobotConfig, Scene  # noqa: E402
from shared.validation import ArmModel  # noqa: E402

TIP = {"a": 0.150, "b": 0.0183}  # m along tool0 +Z
ROLE = {"a": "A 道具臂（夹爪合拢的指尖）", "b": "B 摄影臂（加厚圆面中心）"}
HOLD_S = 0.5  # s of status averaged for one touch
SHAKY = 0.001  # m: the tip moved more than this while recording
TILT_WARN = np.radians(10)  # tool more than this away from straight down
SPREAD_WARN = 0.15  # m: points closer together than this give a poor yaw
OUT = ROOT / "data" / "computer" / "scene_measure"
SCENE = ROOT / "data" / "computer" / "scene.json"


# ---------- boards ----------

def http_json(url: str):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # local network: never via a proxy
    with opener.open(url, timeout=5) as r:
        return json.loads(r.read())


class Listener(threading.Thread):
    """Keeps the last few seconds of measured joints from one board's status push."""

    def __init__(self, arm: str, host: str, port: int):
        super().__init__(daemon=True)
        self.arm, self.url = arm, f"ws://{host}:{port}/ws/control?client_id=measure-scene-{uuid.uuid4()}"
        self.samples: deque = deque(maxlen=400)  # (time, q, state)
        self.error: str | None = None

    def run(self) -> None:
        import websockets

        async def listen():
            while True:
                try:
                    async with websockets.connect(self.url, open_timeout=3, proxy=None) as ws:
                        self.error = None
                        async for raw in ws:
                            msg = json.loads(raw)
                            if "state" in msg:
                                self.samples.append((time.time(), np.array(msg["q"], float), msg["state"]))
                except Exception as e:  # keep trying: a dropped link should not end a measurement
                    self.error = str(e) or type(e).__name__
                    await asyncio.sleep(1)
        asyncio.run(listen())

    def latest(self, seconds: float) -> tuple[list[np.ndarray], str | None]:
        now = time.time()
        recent = [(q, s) for t, q, s in list(self.samples) if now - t <= seconds]
        return [q for q, _ in recent], (recent[-1][1] if recent else None)


# ---------- geometry ----------

class Tip:
    def __init__(self, config: RobotConfig, length: float):
        self.model, self.length = ArmModel(config), length

    def point(self, q) -> tuple[np.ndarray, float]:
        """Tip in the base frame, and the tool's angle from straight down."""
        m = self.model.tool0_se3(q)
        axis = m.rotation[:, 2]
        return m.translation + self.length * axis, float(np.arccos(np.clip(-axis[2], -1, 1)))

    def axis(self, q) -> np.ndarray:
        """Tool direction (tool0 +Z, out of the flange) in the base frame."""
        return self.model.tool0_se3(q).rotation[:, 2]

    def longer(self, d: float) -> "Tip":
        t = object.__new__(Tip)
        t.model, t.length = self.model, self.length + d
        return t


def rot2(yaw: float) -> np.ndarray:
    c, s = np.cos(yaw), np.sin(yaw)
    return np.array([[c, -s], [s, c]])


def fit_plane(pa: np.ndarray, pb: np.ndarray) -> tuple[float, np.ndarray, float]:
    """yaw, t (xy) and dz with pa ≈ R(yaw)·pb + t in the table plane (2D Kabsch), pa_z ≈ pb_z + dz."""
    a, b = pa[:, :2], pb[:, :2]
    ca, cb = a.mean(0), b.mean(0)
    h = (b - cb).T @ (a - ca)
    yaw = np.arctan2(h[0, 1] - h[1, 0], h[0, 0] + h[1, 1])
    return float(yaw), ca - rot2(yaw) @ cb, float((pa[:, 2] - pb[:, 2]).mean())


def se2(xy, yaw: float) -> np.ndarray:
    m = np.eye(3)
    m[:2, :2], m[:2, 2] = rot2(yaw), xy
    return m


def wrap(x: float) -> float:
    return float((x + np.pi) % (2 * np.pi) - np.pi)


# ---------- solve and report ----------

def mm(v) -> str:
    return " ".join(f"{x * 1000:+7.1f}" for x in np.atleast_1d(v))


def rotz(yaw: float) -> np.ndarray:
    m = np.eye(3)
    m[:2, :2] = rot2(yaw)
    return m


def fit_tips(pts: list, tips: dict[str, Tip], yaw: float) -> tuple[float, float] | None:
    """Tip to tip in the air: the two flat faces touch centre to centre, so the tools point at each
    other and only the sum of the two tip length errors shows. Fitted with the shift (3D, turn kept):
    pa + δ·axis_a = Rz(yaw)·pb + t. Needs the tools to point in different directions from point to
    point, else δ cannot be told from t. Returns (δ, its spread) or None when the directions vary too little."""
    if len(pts) < 4:
        return None
    r = rotz(yaw)
    rows, rhs = [], []
    for p in pts:
        pa, _ = tips["a"].point(p["a"]["q"])
        pb, _ = tips["b"].point(p["b"]["q"])
        rows.append(np.column_stack([-np.eye(3), tips["a"].axis(p["a"]["q"])]))
        rhs.append(r @ pb - pa)
    m, y = np.vstack(rows), np.concatenate(rhs)
    if np.linalg.svd(m, compute_uv=False).min() / np.sqrt(len(pts)) < 0.3:
        return None
    x, *_ = np.linalg.lstsq(m, y, rcond=None)
    res = y - m @ x
    sigma2 = float(res @ res) / max(len(y) - 4, 1)
    sd = float(np.sqrt(sigma2 * np.linalg.inv(m.T @ m)[3, 3]))
    return float(x[3]), sd


def solve(rec: dict, tips: dict[str, Tip], write: bool, free_yaw: bool = False) -> None:
    pts = [p for p in rec["points"] if "a" in p and "b" in p]
    if len(pts) < 2:
        print(f"\n只有 {len(pts)} 个两台都摸过的点，至少要 2 个（建议 5–6 个）。")
        return
    scene = Scene.model_validate_json(SCENE.read_text(encoding="utf-8"))
    place = {p.arm: p for p in scene.arms}
    placed = "a" in place and "b" in place
    together = all(p["a"].get("together") for p in pts)
    if together and placed and not free_yaw:
        fit = fit_tips(pts, tips, wrap(place["b"].yaw - place["a"].yaw))
        if fit is None:
            print("\n尖点对尖点：各点的工具方向变化太小（或点少于 4 个），尖点长度没法一起拟合，按给定长度算。"
                  "\n  每个点换个方向碰（从左、从右、从上斜着），尖点长度的误差才不会变成位置误差")
        else:
            d, sd = fit
            print(f"\n尖点对尖点：两个尖点合计比给定的长 {d * 1000:+.1f} mm（±{sd * 1000:.1f}），已按它修正后再算"
                  f"（只看得出合计，算在 A 上：A {(tips['a'].length + d) * 1000:.1f} mm + B {tips['b'].length * 1000:.1f} mm）")
            tips = {**tips, "a": tips["a"].longer(d)}
    pa = np.array([tips["a"].point(p["a"]["q"])[0] for p in pts])
    pb = np.array([tips["b"].point(p["b"]["q"])[0] for p in pts])
    yaw_f, t_f, dz = fit_plane(pa, pb)
    keep = placed and not free_yaw
    if keep:  # the bases stand square to each other as designed: only a shift is fitted
        yaw = wrap(place["b"].yaw - place["a"].yaw)
        t = (pa[:, :2] - (rot2(yaw) @ pb[:, :2].T).T).mean(0)
    else:
        yaw, t = yaw_f, t_f
    fitted = (rot2(yaw) @ pb[:, :2].T).T + t
    res = pa[:, :2] - fitted
    rms = float(np.sqrt((res ** 2).sum(1).mean()))
    spread = float(np.sqrt(((pa[:, :2] - pa[:, :2].mean(0)) ** 2).sum(1).mean()))
    res_f = pa[:, :2] - ((rot2(yaw_f) @ pb[:, :2].T).T + t_f)
    rms_f = float(np.sqrt((res_f ** 2).sum(1).mean()))
    yaw_sd = np.degrees(rms_f / spread / np.sqrt(len(pts))) if spread > 0 else float("inf")

    print(f"\n===== {len(pts)} 个点（{'转角按 scene.json 不变，只拟合平移' if keep else '平移和转角一起拟合'}）=====")
    print("点   A 臂坐标里 (x y z, mm)        B 臂坐标里 (x y z, mm)        平面残差 mm  高度差 mm")
    for i, p in enumerate(pts):
        print(f"{p['i']:>2}  {mm(pa[i])}   {mm(pb[i])}   {np.linalg.norm(res[i]) * 1000:7.1f}   "
              f"{(pa[i, 2] - pb[i, 2] - dz) * 1000:+7.1f}")
    print(f"平面残差 RMS {rms * 1000:.1f} mm；点的散布半径 {spread * 1000:.0f} mm")
    if placed:
        d = np.degrees(wrap(yaw_f - wrap(place["b"].yaw - place["a"].yaw)))
        print(f"参考：转角放开拟合时比设计差 {d:+.2f}°（估计误差约 ±{yaw_sd:.2f}°），残差 RMS {rms_f * 1000:.1f} mm"
              + ("；差得比误差大很多，底座可能真的转了，可以加 --free-yaw 看看" if keep and abs(d) > max(3 * yaw_sd, 1.0) else ""))
    if spread < SPREAD_WARN:
        print(f"  注意：点太集中（散布半径 < {SPREAD_WARN * 1000:.0f} mm），把点打得更开，结果更稳")
    if rms > 0.004:
        print("  注意：残差偏大，可能有点没按准、尖点长度不对，或工具没朝正下方；看上表哪个点最大，重摸它")
    if not together:
        print(f"桌面高度（尖点 z 的平均）：A 臂坐标 {pa[:, 2].mean() * 1000:+.1f} mm，B 臂坐标 {pb[:, 2].mean() * 1000:+.1f} mm"
              "（两台底座都在桌面上、尖点长度对时应接近 0；偏多少大约就是尖点长度差多少）")

    if not placed:
        print("scene.json 里没有两台臂的摆放，只给出相对位置：")
        print(f"  B 底座在 A 臂坐标里：x {t[0] * 1000:+.1f} mm、y {t[1] * 1000:+.1f} mm、转角 {np.degrees(yaw):+.2f}°")
        return
    A, B = place["a"], place["b"]
    # measured B in the world, with A where scene.json puts it
    b_xy = np.array(A.pos[:2]) + rot2(A.yaw) @ t
    b_yaw = wrap(A.yaw + yaw)
    e_w = b_xy - np.array(B.pos[:2])
    err = rot2(B.yaw).T @ e_w  # in B's own frame: x forward, y left
    derr = wrap(b_yaw - B.yaw)
    print("\n----- 和 scene.json 比（A 臂按 scene.json 不动）-----")
    print(f"B 设计：({B.pos[0] * 1000:+.1f}, {B.pos[1] * 1000:+.1f}) mm，朝向 {np.degrees(B.yaw):+.2f}°")
    print(f"B 实测：({b_xy[0] * 1000:+.1f}, {b_xy[1] * 1000:+.1f}) mm，朝向 {np.degrees(b_yaw):+.2f}°；"
          f"底座高度比 A {dz * 1000:+.1f} mm")
    print(f"偏差（B 自己的方向）：前后 {err[0] * 1000:+.1f} mm，左右 {err[1] * 1000:+.1f} mm"
          + ("" if keep else f"，转角 {np.degrees(derr):+.2f}°"))

    def say(dx, dy, dyaw=0.0) -> str:
        parts = [f"往{'前' if dx > 0 else '后'} {abs(dx) * 1000:.0f} mm", f"往{'左' if dy > 0 else '右'} {abs(dy) * 1000:.0f} mm"]
        if abs(dyaw) > np.radians(0.05):
            parts.append(f"绕底座中心{'逆' if dyaw > 0 else '顺'}时针转 {abs(np.degrees(dyaw)):.1f}°（从上往下看）")
        return "，".join(parts)

    def side(s) -> str:
        return f"往{'左' if s > 0 else '右'} {abs(s) * 1000:.0f} mm"
    print("\n要让实物对上 scene.json，任选一种（前 = 这台臂正面朝的方向，左 = 站在这台臂后面看的左手边）：")
    print(f"  只挪 B 底座：{say(-err[0], -err[1], -derr)}")
    # or move A: B stays where it really is, A goes where it has scene.json's relation to that B
    #   T_WA' = T_WB_measured · T_WB_design⁻¹ · T_WA_design
    need = se2(b_xy, b_yaw) @ np.linalg.inv(se2(B.pos[:2], B.yaw)) @ se2(A.pos[:2], A.yaw)
    a_yaw_need = float(np.arctan2(need[1, 0], need[0, 0]))
    amove = rot2(A.yaw).T @ (need[:2, 2] - np.array(A.pos[:2]))
    print(f"  只挪 A 底座：{say(amove[0], amove[1], wrap(a_yaw_need - A.yaw))}")
    # B slides sideways and A slides sideways: B moves m_b, A moves m_a, with m_b - m_a = -e_w
    yb, ya = rot2(B.yaw)[:, 1], rot2(A.yaw)[:, 1]
    m = np.column_stack([yb, -ya])
    if keep and abs(np.linalg.det(m)) > 0.5:
        s_b, s_a = np.linalg.solve(m, -e_w)
        print(f"  两台都只左右挪：B {side(s_b)}，A {side(s_a)}（A 离转盘的位置随之差 {abs(s_a) * 1000:.0f} mm）")
    print("  或者不挪：加 --write 把 B 的实测摆放写进 scene.json（只改 B 的 x、y" + ("" if keep else "、朝向") + "，高度不变）")

    if write:
        backup = SCENE.with_name(f"scene.json.bak-{datetime.now():%Y%m%d-%H%M%S}")
        shutil.copy2(SCENE, backup)
        new_b = B.model_copy(update={"pos": (float(b_xy[0]), float(b_xy[1]), B.pos[2]), "yaw": b_yaw})
        scene = scene.model_copy(update={"arms": [new_b if p.arm == "b" else p for p in scene.arms]})
        SCENE.write_text(scene.model_dump_json(indent=2) + "\n", encoding="utf-8")
        print(f"\n已写入 {SCENE.relative_to(ROOT)}（原文件备份为 {backup.name}）")


# ---------- recording ----------

def record_touch(arm: str, listener: Listener, tip: Tip, together: bool = False, wait: bool = True) -> dict | None:
    if listener.error:
        print(f"  {arm.upper()} 臂连不上：{listener.error}")
        return None
    if wait:
        time.sleep(HOLD_S)
    qs, state = listener.latest(HOLD_S)
    if len(qs) < 3:
        print(f"  {arm.upper()} 臂没收到状态，没记下")
        return None
    q = np.mean(qs, axis=0)
    p, tilt = tip.point(q)
    spread = max(np.linalg.norm(tip.point(x)[0] - p) for x in qs)
    print(f"  {arm.upper()}：尖点 ({mm(p)}) mm，工具偏离竖直 {np.degrees(tilt):.1f}°，{state}"
          + (f"\n  注意：录的时候尖点动了 {spread * 1000:.1f} mm，按稳了再录（u 撤销）" if spread > SHAKY else "")
          + (f"\n  注意：工具没朝正下方，尖点长度的误差会变成水平误差" if tilt > TILT_WARN and not together else ""))
    return {"q": q.tolist(), "state": state, "spread": float(spread), "tilt": tilt, "together": together}


def measure(tips: dict[str, Tip], listeners: dict[str, Listener], path: Path, rec: dict, write: bool,
            free_yaw: bool) -> None:
    def save():
        path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    history: list[tuple[int, str]] = []  # (point index, arm) of each touch, for undo
    print("\n两台都切到手推。每个点：A 的尖点按到记号上回车，再 B 的尖点按上去回车。")
    print("尖点对尖点（空中两个末端面中心顶在一起）：两台都按稳后输 ab 回车；每个点换个方向和高度碰。")
    print("命令：回车 记录　ab 两台同时记录（尖点对尖点）　u 撤销上一次　s 现在算一下　q 算完退出\n")
    while True:
        pts = rec["points"]
        if not pts or ("a" in pts[-1] and "b" in pts[-1]):
            pts.append({"i": len(pts) + 1})
        cur = pts[-1]
        nxt = "a" if "a" not in cur else "b"
        cmd = input(f"第 {cur['i']} 点，{ROLE[nxt]} 按好后回车 > ").strip().lower()
        if cmd == "q":
            break
        if cmd == "s":
            solve(rec, tips, False, free_yaw)
            continue
        if cmd == "u":
            if not history:
                print("  没有可撤销的")
                continue
            if len(pts[-1]) == 1:  # the empty point waiting for its first touch
                pts.pop()
            i, a = history.pop()  # touches go in order: this is always the last point
            del pts[i][a]
            if len(pts[i]) == 1:
                pts.pop()
            save()
            print(f"  撤销了第 {i + 1} 点的 {a.upper()}")
            continue
        which = ["a", "b"] if cmd == "ab" else [nxt] if cmd == "" else None
        if which is None:
            print("  没看懂，命令是：回车 / ab / u / s / q")
            continue
        if cmd == "ab" and "a" in cur:
            print("  这个点 A 已经记了，先把 B 记完（回车）")
            continue
        for k, a in enumerate(which):  # "ab": both from the same 0.5 s
            touch = record_touch(a, listeners[a], tips[a], cmd == "ab", wait=k == 0)
            if touch:
                cur[a] = touch
                history.append((len(pts) - 1, a))
        save()
    rec["points"] = [p for p in rec["points"] if "a" in p and "b" in p]
    save()
    print(f"\n记录存在 {path.relative_to(ROOT)}")
    solve(rec, tips, write, free_yaw)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--solve", type=Path, help="不连板子，重算一份存下的记录")
    ap.add_argument("--tip-a", type=float, help=f"A 尖点离法兰多少米（默认 {TIP['a']}）")
    ap.add_argument("--tip-b", type=float, help=f"B 尖点离法兰多少米（默认 {TIP['b']}）")
    ap.add_argument("--free-yaw", action="store_true", help="转角也拟合（默认按 scene.json 的朝向不变，只拟合平移）")
    ap.add_argument("--write", action="store_true", help="把 B 的实测摆放写进 scene.json（先备份）")
    args = ap.parse_args()

    if args.solve:
        rec = json.loads(args.solve.read_text(encoding="utf-8"))
    else:
        settings = load_settings()
        if settings.pi_host != "127.0.0.1" or not settings.sim_secondary_port:
            raise SystemExit("这个本机版本需要两台已配置的本地仿真；现场测量请使用主分支的同名脚本")
        hosts = {"a": {"host": settings.pi_host, "port": settings.pi_port},
                 "b": {"host": settings.pi_host, "port": settings.sim_secondary_port}}
        if set(hosts) != {"a", "b"}:
            raise SystemExit("臂清单里要有 A、B 两台（启动器里添加 B 臂）")
        configs = {}
        for a, h in hosts.items():
            try:
                configs[a] = http_json(f"http://{h['host']}:{h['port']}/api/robot_config")
            except Exception as e:
                raise SystemExit(f"{a.upper()} 臂（{h['host']}）连不上：{e}")
        rec = {"time": datetime.now().isoformat(timespec="seconds"), "configs": configs,
               "tips": {"a": TIP["a"], "b": TIP["b"]}, "points": []}
    lengths = {"a": args.tip_a or rec["tips"]["a"], "b": args.tip_b or rec["tips"]["b"]}
    rec["tips"] = lengths
    tips = {a: Tip(RobotConfig.model_validate(rec["configs"][a]), lengths[a]) for a in ("a", "b")}
    print(f"尖点长度：A {lengths['a'] * 1000:.1f} mm，B {lengths['b'] * 1000:.1f} mm")

    if args.solve:
        solve(rec, tips, args.write, args.free_yaw)
        return
    listeners = {a: Listener(a, h["host"], h["port"]) for a, h in hosts.items()}
    for x in listeners.values():
        x.start()
    time.sleep(1.5)
    for a, x in listeners.items():
        qs, state = x.latest(1.0)
        print(f"{a.upper()} 臂 {hosts[a]['host']}：" + (f"{state}" if qs else f"还没收到状态（{x.error or '等待中'}）"))
    OUT.mkdir(parents=True, exist_ok=True)
    measure(tips, listeners, OUT / f"{datetime.now():%Y%m%d-%H%M%S}.json", rec, args.write, args.free_yaw)


if __name__ == "__main__":
    main()
