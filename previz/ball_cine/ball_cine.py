"""小球广告 · cine 白模：复刻 PR #24（previz/ball_ad，小球广告 v5）的第 3–6 镜，换成我们现场的摆位和模型。

和 v5 的不同：
- 摆位读 data/computer/scene.json（原点在转盘中心）：A 是道具臂（G2P 夹爪），B 是摄影臂（相机）。
- 两台都用我们自己的 P7 模型（shared/robot/p7/mjcf/p7_cine.xml），逆解按各臂 data/computer/arms/<臂>/robot_config.json
  的限位再往里收 LIMIT_MARGIN，算出来的姿态编排器都认。
- 球不滚进来：一开始就摆在转盘中心，脸朝下。转盘这一版不转。
- 相机机身是法兰上的圆柱（50 mm 长、直径 32 mm，P7 模型里，参与碰撞检查），光心在圆柱前端面中心（CAM_FRONT）；
  视场角先照旧按 iPhone 17 Pro Max 1x 估（HFOV_DEG）。
- 夹爪：张开按真机全开；夹球按用户实测，开度 65% 也就是闭合比例 GRIP_HOLD = 0.35。

只算姿态、不跑物理：每帧给相机和夹爪一个目标，逐帧逆解出关节角，摆好后渲染。

用法（项目根目录，cine 环境）：
    python previz/ball_cine/ball_cine.py check            两台够不够得着、离限位多远、关节多快、会不会碰
    python previz/ball_cine/ball_cine.py stills [秒 …]    关键帧拼图，或指定时刻的单帧
    python previz/ball_cine/ball_cine.py film             白模时间线的视频（旁观＋成片画面、只看成片画面）
    python previz/ball_cine/ball_cine.py export           关节角表（scripts/import_previz.py 能读）
    python previz/ball_cine/ball_cine.py real 轨迹.json   按编排器放慢后的真机时间线渲染（import_previz.py --traj-out 出的）
输出都在 previz/ball_cine/out/（不进仓库）。
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import warnings
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path

import mujoco
import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from shared.contracts import RobotConfig, Scene  # noqa: E402

OUT = HERE / "out"
P7_XML = ROOT / "shared" / "robot" / "p7" / "mjcf" / "p7_cine.xml"
P7_MESH = ROOT / "shared" / "robot" / "p7" / "meshes"
FACTORY = ROOT / "shared" / "robot" / "p7" / "defaults" / "robot_config.json"
W, H, FPS = 960, 540, 30
BX, CY, SP, PL = mujoco.mjtGeom.mjGEOM_BOX, mujoco.mjtGeom.mjGEOM_CYLINDER, mujoco.mjtGeom.mjGEOM_SPHERE, mujoco.mjtGeom.mjGEOM_PLANE
Z = np.array([0.0, 0, 1])

GRIP_ARM, CAM_ARM = "a", "b"  # scene.json：A 道具臂（夹爪），B 摄影臂
LIMIT_MARGIN = 0.03  # rad，逆解只用到各臂限位往里收这么多
NOMINAL = np.array([0, -0.65, 0, -1.2, 0, 0.2, 0.0])  # 多出来的那个自由度往这个姿势靠
CAM_FRONT = 0.05  # m，光心离法兰：相机圆柱的前端面（2026-12-07 用户给的）
HFOV_DEG = 69.0  # iPhone 17 Pro Max 1x（24 mm 等效）16:9 视频的水平视场角，估计值
VFOV_DEG = float(np.degrees(2 * np.arctan(np.tan(np.radians(HFOV_DEG / 2)) * H / W)))
GRIP_OPEN, GRIP_HOLD = 0.0, 0.35  # 真机夹爪闭合比例：全开；夹住 6.7 cm 的球（用户实测开度 65%）
GEAR_CLOSED = 11.0  # 关节角表的 gripper_gear：0 最开 … 11 合拢；import_previz.py 按 gear / 11 当闭合比例


# ---------------------------------------------------------------- 摆位和配置

def load_scene() -> Scene:
    p = ROOT / "data" / "computer" / "scene.json"
    if p.exists():
        return Scene.model_validate_json(p.read_text(encoding="utf-8"))
    return Scene.model_validate({"arms": [{"arm": "a", "pos": [0.4308, 0, 0], "yaw": np.pi},
                                          {"arm": "b", "pos": [0, -0.4308, 0], "yaw": np.pi / 2}],
                                 "turntable_diameter": 0.12, "target": [0, 0, 0.07]})


def load_config(a: str) -> RobotConfig:
    cache = ROOT / "data" / "computer"
    p = (cache if a == "a" else cache / "sim_arm_2") / "robot_config.json"
    return RobotConfig.model_validate_json((p if p.exists() else FACTORY).read_text(encoding="utf-8"))


SCENE = load_scene()
PLACE = {p.arm: p for p in SCENE.arms}
R_BALL = 0.0335  # 主办方的球，直径 6.7 cm
TT_R = SCENE.turntable_diameter / 2
TT_TOP = SCENE.target[2] - R_BALL  # 转盘面高度：按拍摄对象点（球心）反推，待实测
NEST = np.array([0.0, 0.0, TT_TOP + R_BALL])  # 球摆在转盘中心


def cols(x, y, z):
    return np.array([x, y, z], float).T


def mat2quat(R):
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.asarray(R, float).flatten())
    return q


def rotz(rad):
    c, s = np.cos(rad), np.sin(rad)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]])


def look_frame(p, target):
    """相机朝向（MuJoCo 相机坐标：x 画面右、y 画面上、-z 朝前），地平线水平。"""
    f = (target - p) / np.linalg.norm(target - p)
    r = np.cross(f, Z)
    r /= np.linalg.norm(r)
    return cols(r, np.cross(r, f), -f)


def smooth(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


def swoop(x):  # 起步快、落点轻，头尾速度都是 0
    return 1 - (1 - smooth(x)) ** 2


def lerp(a, b, u):
    return (1 - u) * np.asarray(a, float) + u * np.asarray(b, float)


def rotvec(R):
    ang = np.arccos(np.clip((np.trace(R) - 1) / 2, -1, 1))
    if ang < 1e-9:
        return np.zeros(3)
    return np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]) / (2 * np.sin(ang)) * ang


def rodrigues(v):
    ang = np.linalg.norm(v)
    if ang < 1e-9:
        return np.eye(3)
    k = v / ang
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(ang) * K + (1 - np.cos(ang)) * K @ K


def slerp(Ra, Rb, u):
    return rodrigues(u * rotvec(Rb @ Ra.T)) @ Ra


# ---------------------------------------------------------------- 场景

def build() -> mujoco.MjModel:
    spec = mujoco.MjSpec()
    spec.visual.global_.offwidth, spec.visual.global_.offheight = W, H
    spec.visual.headlight.ambient = [0.42, 0.42, 0.42]
    spec.visual.headlight.diffuse = [0.45, 0.45, 0.45]
    spec.visual.quality.shadowsize = 4096
    spec.add_texture(name="sky", type=mujoco.mjtTexture.mjTEXTURE_SKYBOX, builtin=mujoco.mjtBuiltin.mjBUILTIN_FLAT,
                     rgb1=[0.86, 0.87, 0.89], rgb2=[0.86, 0.87, 0.89], width=64, height=384)
    wb = spec.worldbody
    white = [0.96, 0.96, 0.97, 1]
    wb.add_geom(name="table", type=PL, size=[2, 2, 0.1], rgba=[0.72, 0.70, 0.67, 1])
    wb.add_geom(name="sheet", type=BX, size=[0.30, 0.42, 0.0005], pos=[0, 0.12, 0.0005], rgba=white)  # 白纸（示意）
    bc = BACK_C
    wb.add_geom(name="backdrop", type=BX, size=[BACK_HW, 0.003, 0.25], pos=[bc[0], bc[1], 0.25], rgba=white,  # 白背景板（示意）
                quat=mat2quat(cols([DIR[1], -DIR[0], 0], DIR, Z)))
    wb.add_geom(name="turntable", type=CY, size=[TT_R, TT_TOP / 2], pos=[0, 0, TT_TOP / 2], rgba=[0.80, 0.80, 0.82, 1])
    wb.add_light(pos=[0, -0.2, 1.2], dir=[0, 0.15, -1], castshadow=True, diffuse=[0.5, 0.5, 0.5])
    wb.add_light(pos=[-0.9, -1.2, 1.4], dir=[0.5, 0.7, -0.6], castshadow=False, diffuse=[0.3, 0.3, 0.3])

    for a in (GRIP_ARM, CAM_ARM):
        child = mujoco.MjSpec.from_file(str(P7_XML))
        child.meshdir = str(P7_MESH)
        pl = PLACE[a]
        wb.add_frame(pos=list(pl.pos), quat=mat2quat(rotz(pl.yaw))).attach_body(child.body("base_link"), f"{a}_", "")

    # 摄影臂：相机机身是 P7 模型里法兰上的圆柱（50 mm 长、直径 32 mm，已在碰撞凸块里），
    # 光心在圆柱前端面中心，镜头沿法兰朝外，画面上方 = tool0 +X
    phone = spec.body(f"{CAM_ARM}_tool0").add_body(name="phone", pos=[0, 0, CAM_FRONT],
                                                   quat=mat2quat(cols([0, 1, 0], [1, 0, 0], [0, 0, -1])))
    phone.add_site(name="cam", group=4)
    phone.add_camera(name="pov", fovy=VFOV_DEG)

    # 道具臂：G2P 夹爪，夹爪坐标 -x 是指尖方向、y 是两指开合方向，-x 对着法兰朝外
    g = mujoco.MjSpec.from_file(str(HERE / "models" / "g2p_visual.xml"))
    g.meshdir = str(HERE / "models" / "g2p")
    for geom in g.geoms:
        geom.rgba = [0.70, 0.70, 0.72, 1] if "tactile" in geom.meshname else [0.1, 0.1, 0.11, 1]
    gf = spec.body(f"{GRIP_ARM}_tool0").add_frame(quat=mat2quat(cols([0, 0, -1], [0, 1, 0], [1, 0, 0])))
    gf.attach_body(g.body("umi_base_link"), "g_", "")
    spec.body("g_umi_base_link").add_site(name="grip", pos=[-0.15, 0, 0], group=4)

    ball = wb.add_body(name="ball", pos=list(NEST))
    ball.add_geom(name="ball", type=SP, size=[R_BALL], rgba=[0.95, 0.36, 0.05, 1])

    def cam(name, eye, look, fovy):
        eye, look = np.array(eye, float), np.array(look, float)
        wb.add_camera(name=name, pos=eye, quat=mat2quat(look_frame(eye, look)), fovy=fovy)
    cam("over", [-0.95, 0.35, 0.75], [0.12, -0.12, 0.12], 42)  # 旁观：左后上方，两台都看得到
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        m = spec.compile()
    for i in range(m.ngeom):  # 真机 P7 是哑光黑；碰撞凸块、包围盒不画
        nm = m.geom(i).name
        if nm.startswith(("a_vis", "b_vis")):
            m.geom_matid[i] = -1
            m.geom_rgba[i] = [0.13, 0.13, 0.14, 1]
    return m


class Arm:
    def __init__(self, m, d, a, site):
        self.m, self.d, self.sid = m, d, m.site(site).id
        j = [m.joint(f"{a}_joint{i}") for i in range(1, 8)]
        self.qadr = np.array([x.qposadr[0] for x in j])
        self.dadr = np.array([x.dofadr[0] for x in j])
        cfg = load_config(a)
        self.cfg = cfg
        self.lo = np.array(cfg.q_min) + LIMIT_MARGIN
        self.hi = np.array(cfg.q_max) - LIMIT_MARGIN

    def err(self, pos, R):
        m, d = self.m, self.d
        mujoco.mj_kinematics(m, d)
        mujoco.mj_comPos(m, d)
        qc, qt, qn, qe, e = np.zeros(4), np.zeros(4), np.zeros(4), np.zeros(4), np.zeros(6)
        mujoco.mju_mat2Quat(qc, d.site_xmat[self.sid])
        mujoco.mju_mat2Quat(qt, np.asarray(R, float).flatten())
        mujoco.mju_negQuat(qn, qc)
        mujoco.mju_mulQuat(qe, qt, qn)
        mujoco.mju_quat2Vel(e[3:], qe, 1.0)
        e[:3] = pos - d.site_xpos[self.sid]
        return e

    def solve(self, pos, R, q0, iters=300):
        """阻尼最小二乘逆解，多出来的自由度往 NOMINAL 靠。返回关节角和误差（毫米或度，取大的）。"""
        m, d = self.m, self.d
        q = np.clip(q0.copy(), self.lo, self.hi)
        jp, jr = np.zeros((3, m.nv)), np.zeros((3, m.nv))
        for _ in range(iters):
            d.qpos[self.qadr] = q
            e = self.err(pos, R)
            if np.linalg.norm(e[:3]) < 2e-4 and np.linalg.norm(e[3:]) < 2e-3:
                break
            mujoco.mj_jacSite(m, d, jp, jr, self.sid)
            J = np.vstack([jp[:, self.dadr], jr[:, self.dadr]])
            dq = J.T @ np.linalg.solve(J @ J.T + 1e-4 * np.eye(6), e)
            dq += (np.eye(7) - np.linalg.pinv(J) @ J) @ (0.02 * (NOMINAL - q))
            q = np.clip(q + np.clip(dq, -0.2, 0.2), self.lo, self.hi)
        d.qpos[self.qadr] = q
        e = self.err(pos, R)
        return q, max(float(np.linalg.norm(e[:3])) * 1000, float(np.degrees(np.linalg.norm(e[3:]))))

    def margin(self, qs):
        """离各臂标定限位（不是逆解用的收紧限位）最近多少度。"""
        lo, hi = np.array(self.cfg.q_min), np.array(self.cfg.q_max)
        return float(np.degrees(np.minimum(qs - lo, hi - qs).min()))


def track_best(arm, tg, seed):
    """从几帧起步，往前、往后各走一遍，挑没有够不着、离限位最远的（照 PR #24 film_v5.py）。"""
    rng, n, best = np.random.default_rng(seed), len(tg), None
    for a in (0, n // 4, n // 2, 3 * n // 4, n - 1):
        for k in range(10):
            q0, e0 = arm.solve(tg[a][0], tg[a][1], NOMINAL if k == 0 else rng.uniform(arm.lo, arm.hi))
            if e0 > 1.0:
                continue
            qs, errs, bad = np.zeros((n, 7)), np.full(n, 99.0), 0
            qs[a], errs[a] = q0, e0
            cap = n if best is None else best[0][0]
            for idx in (range(a + 1, n), range(a - 1, -1, -1)):
                q = q0
                for i in idx:
                    q, errs[i] = arm.solve(tg[i][0], tg[i][1], q, iters=150)
                    qs[i] = q
                    bad += errs[i] > 1.0
                    if bad > cap:
                        break
                if bad > cap:
                    break
            if bad > cap:
                continue
            key = (0, -arm.margin(qs)) if bad == 0 else (bad, float(errs.max()))
            if best is None or key < best[0]:
                best = (key, qs, errs)
    if best is None:
        return np.tile(NOMINAL, (n, 1)), np.full(n, 99.0)
    return best[1], best[2]


# ---------------------------------------------------------------- 夹爪

POSES = json.loads((HERE / "models" / "g2p_poses.json").read_text())
GEAR_OPEN = 1.0  # 模型的第 1 档 ≈ 95 mm，和真机全开一样


def set_gap(m, d, x):
    """夹爪模型的开合档位，可以是小数（0 最开 … 11 合拢）。"""
    i = int(np.clip(np.floor(x), 0, len(POSES) - 2))
    f = x - i
    for n in POSES[i]["q"]:
        d.qpos[m.joint("g_" + n).qposadr[0]] = (1 - f) * POSES[i]["q"][n] + f * POSES[i + 1]["q"][n]


def measure_grip(m, d, sid):
    """模型里夹这颗球是几档、指垫正中在夹持点坐标里的哪儿（照 PR #24 ball_v5.py）。"""
    def pads(g):
        set_gap(m, d, g)
        mujoco.mj_kinematics(m, d)
        R, p0 = d.site_xmat[sid].reshape(3, 3), d.site_xpos[sid]
        w = []
        for i in range(m.ngeom):
            if m.geom_type[i] == mujoco.mjtGeom.mjGEOM_MESH and "tactile" in m.mesh(m.geom_dataid[i]).name:
                mid = m.geom_dataid[i]
                v = m.mesh_vert[m.mesh_vertadr[mid]: m.mesh_vertadr[mid] + m.mesh_vertnum[mid]]
                w.append((d.geom_xpos[i] + v @ d.geom_xmat[i].reshape(3, 3).T - p0) @ R)
        w = np.vstack(w)
        return float(np.abs(w[:, 1]).min()), float((w[:, 0].min() + w[:, 0].max()) / 2)
    lo, hi = 0.0, 8.0
    for _ in range(30):
        mid = (lo + hi) / 2
        if pads(mid)[0] > R_BALL:
            lo = mid
        else:
            hi = mid
    gear = (lo + hi) / 2
    return gear, np.array([pads(gear)[1], 0, 0])


# ---------------------------------------------------------------- 分镜（白模时间，秒）
# ③ 停住：球在转盘上，脸朝下；镜头贴着台面，夹爪从右上方探进来。
# ④ 举起来翻面：夹住两侧，举到半空像手腕一样翻过来，笑脸升上来；镜头跟着升起来，到正面。
# ⑤ 正脸：笑脸端端正正对着镜头，停一拍。
# ⑥ 碰一碰：小球迎着镜头凑过来，占满画面；镜头往前迎一点。碰上那一下切白。

T_COME, T_HOVER = 0.5, 2.2  # 夹爪从画面外探进来，到球上方
T_DOWN = 2.3  # 沿自己的轴落下去（0.5 s）
T_CLOSE = 2.8  # 合拢（0.3 s）
T_HELD = 3.1
T_LIFT = 3.2  # 举起来（2.6 s），同时翻面（从 3.6 起 2.2 s）
T_CAM = 3.3  # 镜头升起来、到正面（2.9 s）
T5 = 6.2  # 正脸，停一拍
T_PUSH = 7.2  # 往镜头送
T_HIT = 8.6  # 碰上，切白
TEND = 9.2
CAPS = [(0.0, "③ 停住，夹爪探进来"), (T_DOWN, "④ 夹住，举起来翻个面"), (T5, "⑤ 正脸"), (T_PUSH, "⑥ 碰一碰"), (T_HIT, "切白")]
KEYS = [0.4, 1.5, T_HOVER, T_DOWN + 0.5, T_HELD + 0.6, T_LIFT + 1.3, T_LIFT + 2.1, T5 + 0.5, T_PUSH + 0.7, T_HIT - 0.05]

TAU = 25.0  # 夹的时候夹爪从竖直往道具臂底座那边歪多少度
PSI = 60.0  # 镜头朝哪（从 +X 起算，度）：60 = 镜头在转盘左前方、朝右后方拍。正前方（90）摄影臂够不着（离底座太近），
#             正脸时道具臂也够不着。原来是 45°；2026-12-07 相机机身改成 5 cm 长的圆柱（光心在前端面）、B 按实测
#             摆放后，45° 摄影臂手腕弯不过来，扫过 30–60°：只有 55°、60° 两台都够得着，60° 摄影臂离限位 7°
P_F = np.array([0.0, 0.0, 0.20])  # 正脸时球心
D5 = 0.20  # 正脸时镜头离球心
PUSH, CAM_IN = 0.09, 0.03  # 碰一碰：小球往镜头送，镜头迎上来；碰上时镜头离球心 D5 - PUSH - CAM_IN
D3, Z3 = 0.21, 0.10  # 第 ③ 镜机位：和正脸同一个方位，离球心 21 cm、高 10 cm，贴着台面
C3_IN = 0.015  # 第 ③ 镜慢慢推近这么多
LOOK3_UP = 0.035  # 第 ③ 镜看向球心上方这么高：镜头放平，球在画面中下方，上面留给夹爪
PARK_UP, PARK_FRONT = 0.11, 0.14  # 夹爪上场前停在哪：球上方（沿夹爪自己的轴 11 cm）再往 -Y 挪 14 cm，第 ③ 镜看是画面外右上方。
#                                    这一路关节 5 已贴着限位，往别的方向（往上、往 +X、往画面右）退都够不着


def setup(sigma: int, sy: int = 1):
    """sigma：球停住时头顶朝 +X（1）还是 -X（-1）；sy：夹爪手腕正着还是反着。"""
    global R_REST, R_G, K_REL, DIR, R_F, C5, C3, BACK_C, PARK
    R_REST = cols([0, 0, -1], [0, sigma, 0], [sigma, 0, 0])  # 球坐标：x 是脸朝哪、z 是头顶。脸朝下
    xs = np.array([np.sin(np.radians(TAU)), 0, np.cos(np.radians(TAU))])
    ys = np.array([0, float(sy), 0])
    R_G = cols(xs, ys, np.cross(xs, ys))  # 夹爪坐标：x 指向夹爪身后，y 是两指开合方向
    K_REL = R_G.T @ R_REST  # 夹住以后球相对夹爪怎么放
    DIR = np.array([np.cos(np.radians(PSI)), np.sin(np.radians(PSI)), 0])
    R_F = cols(-DIR, np.cross(Z, -DIR), Z) @ K_REL.T  # 正脸：脸正对镜头、头顶朝上，反推夹爪怎么摆
    C5 = P_F - D5 * DIR
    C3 = np.array([*(NEST[:2] - D3 * DIR[:2]), Z3])
    BACK_C = BACK_AT
    PARK = NEST + PARK_UP * R_G[:, 0] - PARK_FRONT * np.array([0, 1.0, 0])


BACK_AT = np.array([0.08, 0.46])  # 白背景板中心：在球后面、往左挪一点，让开道具臂
BACK_HW = 0.25  # 白背景板半宽
setup(-1, -1)
GEAR_HOLD, OFF = 3.6, np.array([0.034, 0, 0])  # main() 里按模型重新量


def closure_at(t):
    """真机夹爪闭合比例（导表用）。"""
    return lerp(GRIP_OPEN, GRIP_HOLD, smooth((t - T_CLOSE) / (T_HELD - T_CLOSE))).item()


def path(t):
    # ----- 道具臂：球心该在哪（ctr）、夹爪怎么摆（gR）-----
    hover = NEST + 0.11 * R_G[:, 0]  # 先停在小球上方 11 cm（沿夹爪自己的轴退出来）
    ctr = lerp(lerp(PARK, hover, swoop((t - T_COME) / (T_HOVER - T_COME))), NEST, smooth((t - T_DOWN) / 0.5))
    lift = smooth((t - T_LIFT) / 2.6)
    flip = smooth((t - (T_LIFT + 0.4)) / 2.2)
    push = smooth((t - T_PUSH) / (T_HIT - T_PUSH)) ** 1.6  # 越来越快，到碰上时停稳
    ctr = lerp(ctr, P_F, lift) + Z * 0.03 * np.sin(np.pi * lift) - DIR * PUSH * push
    gR = slerp(R_G, R_F, flip)
    held = t >= T_HELD
    gear = lerp(GEAR_OPEN, GEAR_HOLD, smooth((t - T_CLOSE) / (T_HELD - T_CLOSE))).item()
    # ----- 摄影臂 -----
    cam = C3 + DIR * C3_IN * smooth(t / T_DOWN)
    face = smooth((t - T_CAM) / 2.9)
    ball_now = ctr if held else NEST
    cam = lerp(cam, C5, face) + Z * 0.04 * np.sin(np.pi * face) + DIR * CAM_IN * smooth((t - (T_PUSH + 0.2)) / (T_HIT - T_PUSH - 0.2))
    look = lerp(NEST + Z * LOOK3_UP, ball_now, smooth((t - T_LIFT) / 0.8))  # 举起来以后一直盯着球
    white = float(np.clip((t - (T_HIT - 0.07)) / 0.07, 0, 1))
    return dict(cam=cam, look=look, grip=ctr - gR @ OFF, gR=gR, gear=gear, held=held, white=white, ctr=ctr)


def targets(ts):
    cam, grip, ex = [], [], []
    for t in ts:
        k = path(t)
        cam.append((k["cam"], look_frame(k["cam"], k["look"])))
        grip.append((k["grip"], k["gR"]))
        ex.append(k)
    return cam, grip, ex


# ---------------------------------------------------------------- 碰撞粗查

def groups(m):
    """各组零件：道具臂（P7 碰撞凸块 + 夹爪外形）、摄影臂（P7 碰撞凸块，含相机圆柱）、球、桌面上的东西。"""
    G = {"A": [], "B": [], "ball": [], "转盘": [], "白背景板": [], "桌面": []}
    for i in range(m.ngeom):
        nm, bn = m.geom(i).name, m.body(m.geom_bodyid[i]).name
        if nm.startswith(f"{GRIP_ARM}_col_") or bn.startswith("g_"):
            G["A"].append(i)
        elif nm.startswith(f"{CAM_ARM}_col_"):
            G["B"].append(i)
        elif nm == "ball":
            G["ball"].append(i)
        elif nm == "turntable":
            G["转盘"].append(i)
        elif nm == "backdrop":
            G["白背景板"].append(i)
        elif nm == "table":
            G["桌面"].append(i)
    return G


def gap(m, d, ga, gb, limit=0.3):
    """两组零件最近多远（米），按外凸包算；先按包围球筛掉离得远的。"""
    ga, gb = np.array(ga), np.array(gb)
    pa, pb = d.geom_xpos[ga], d.geom_xpos[gb]
    ra, rb = m.geom_rbound[ga], m.geom_rbound[gb]
    dist = np.linalg.norm(pa[:, None] - pb[None], axis=2) - ra[:, None] - rb[None]
    best, ft = limit, np.zeros(6)
    for i, j in zip(*np.nonzero(dist < limit)):
        if m.geom_type[gb[j]] == PL:
            continue
        best = min(best, mujoco.mj_geomDistance(m, d, int(ga[i]), int(gb[j]), limit, ft))
    return best


def low_point(m, d, g):
    """一组零件最低点的高度（米），用来查有没有碰桌面。"""
    z = 9.0
    for i in g:
        if m.geom_type[i] == mujoco.mjtGeom.mjGEOM_MESH:
            mid = m.geom_dataid[i]
            v = m.mesh_vert[m.mesh_vertadr[mid]: m.mesh_vertadr[mid] + m.mesh_vertnum[mid]]
            z = min(z, float((d.geom_xpos[i] + v @ d.geom_xmat[i].reshape(3, 3).T)[:, 2].min()))
    return z


# ---------------------------------------------------------------- 画面

FACE_HW = 0.095  # 球上的脸：笔画半宽（以球半径为 1），照 PR #24
FACE = [((-0.36, -0.30), (-0.36, 0.30)), ((0.44, 0.30), (0.14, 0.0)), ((0.14, 0.0), (0.44, -0.30))]


def paint_face(m, d, ren, cam, opt, img):
    """把脸贴到球面上：画面里属于小球的像素算出是球面哪一点，落在笔画里就染成浅色（照 PR #24 ball_v5.py）。"""
    gid, cid = m.geom("ball").id, m.camera(cam).id
    ren.enable_segmentation_rendering()
    ren.update_scene(d, camera=cam, scene_option=opt)
    seg = ren.render().copy()
    ren.disable_segmentation_rendering()
    vs, us = np.nonzero((seg[..., 0] == gid) & (seg[..., 1] == int(mujoco.mjtObj.mjOBJ_GEOM)))
    if not len(vs):
        return img
    p, C = d.cam_xpos[cid], d.cam_xmat[cid].reshape(3, 3)
    f = (H / 2) / np.tan(np.radians(m.cam_fovy[cid]) / 2)
    dw = np.stack([(us + 0.5 - W / 2) / f, -(vs + 0.5 - H / 2) / f, -np.ones(len(us))], 1) @ C.T
    dw /= np.linalg.norm(dw, axis=1, keepdims=True)
    c, Rb = d.geom_xpos[gid], d.geom_xmat[gid].reshape(3, 3)
    oc = p - c
    b = dw @ oc
    disc = b * b - (oc @ oc - R_BALL ** 2)
    tt = -b - np.sqrt(np.maximum(disc, 0))
    n = (p + tt[:, None] * dw - c) @ Rb / R_BALL
    y, z = n[:, 1], n[:, 2]
    dist = np.full(len(y), 9.0)
    for (ay, az_), (by, bz) in FACE:
        vy, vz = by - ay, bz - az_
        s = np.clip(((y - ay) * vy + (z - az_) * vz) / (vy * vy + vz * vz), 0, 1)
        dist = np.minimum(dist, np.hypot(y - ay - s * vy, z - az_ - s * vz))
    soft = np.maximum(0.012, 0.8 * tt / f / R_BALL)
    a = (np.clip((FACE_HW - dist) / soft + 0.5, 0, 1) * (n[:, 0] > 0.3) * (disc > 0))[:, None]
    out = img.copy()
    px = out[vs, us].astype(float)
    out[vs, us] = (px * (1 - a) + (0.22 * px + 0.78 * np.array([255.0, 236, 222])) * a).astype(np.uint8)
    return out


@lru_cache(maxsize=None)
def font(size):
    from PIL import ImageFont
    for p in ("/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Medium.ttc"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def stamp(img, text, x, y, size=24):
    from PIL import Image, ImageDraw
    im = Image.fromarray(img)
    dr = ImageDraw.Draw(im)
    l, t, r, b = dr.textbbox((x, y), text, font=font(size))
    dr.rectangle([l - 6, t - 4, r + 6, b + 4], fill=(30, 30, 32))
    dr.text((x, y), text, fill=(255, 255, 255), font=font(size))
    return np.asarray(im).copy()


# ---------------------------------------------------------------- 主流程

class Rig:
    """模型、两台臂、夹爪测量，以及按一帧的状态摆好整个场景。"""

    def __init__(self):
        self.m = m = build()
        self.d = d = mujoco.MjData(m)
        self.A = Arm(m, d, GRIP_ARM, "grip")
        self.B = Arm(m, d, CAM_ARM, "cam")
        global GEAR_HOLD, OFF
        GEAR_HOLD, OFF = measure_grip(m, d, self.A.sid)
        self.ball = m.body("ball").id
        self.G = groups(m)

    def pose(self, qa, qb, gear, held, white=0.0):
        m, d = self.m, self.d
        d.qpos[self.A.qadr], d.qpos[self.B.qadr] = qa, qb
        set_gap(m, d, gear)
        mujoco.mj_kinematics(m, d)
        if held:  # 夹住以后跟着夹爪走
            p, R = d.site_xpos[self.A.sid].copy(), d.site_xmat[self.A.sid].reshape(3, 3).copy()
            m.body_pos[self.ball] = p + R @ OFF
            m.body_quat[self.ball] = mat2quat(R @ K_REL)
        else:
            m.body_pos[self.ball] = NEST
            m.body_quat[self.ball] = mat2quat(R_REST)
        mujoco.mj_forward(m, d)


def solve_all(rig, ts):
    cam, grip, ex = targets(ts)
    qa, ea = track_best(rig.A, grip, 2)
    qb, eb = track_best(rig.B, cam, 1)
    return qa, ea, qb, eb, ex


def report(name, arm, qs, errs, ts):
    bad = ts[errs > 1.0]
    v = np.abs(np.diff(qs, axis=0)) * FPS
    print(f"   {name}：最差误差 {errs.max():.2f}（毫米或度），离限位最近 {arm.margin(qs):.0f}°，"
          f"关节最快 {np.degrees(v.max()):.0f}°/s（各关节 {np.round(np.degrees(v.max(axis=0))).astype(int).tolist()}）"
          + (f"，够不着 {bad.min():.2f}–{bad.max():.2f} s（{len(bad)} 帧）" if len(bad) else ""), flush=True)
    return errs.max() <= 1.0


def check(rig, states):
    """两台之间、臂和桌面上的东西之间，全程最近多远。states：一串 (时刻, A 关节, B 关节, 夹爪档位, 夹住没有)。"""
    m, d, G = rig.m, rig.d, rig.G
    near = {k: (9.0, 0.0) for k in ("A–B", "A–转盘", "A–白背景板", "B–转盘", "B–白背景板", "球–B", "A 最低", "B 最低")}

    def put(k, v, t):
        if v < near[k][0]:
            near[k] = (v, t)
    for t, qa, qb, gear, held in states:
        rig.pose(qa, qb, gear, held)
        t = float(t)
        put("A–B", gap(m, d, G["A"] + (G["ball"] if held else []), G["B"]), t)
        put("A–转盘", gap(m, d, G["A"], G["转盘"]), t)
        put("A–白背景板", gap(m, d, G["A"], G["白背景板"]), t)
        put("B–转盘", gap(m, d, G["B"], G["转盘"]), t)
        put("B–白背景板", gap(m, d, G["B"], G["白背景板"]), t)
        put("球–B", gap(m, d, G["ball"], G["B"]), t)
        put("A 最低", low_point(m, d, [g for g in G["A"] if not m.body(m.geom_bodyid[g]).name.endswith("base_link")]), t)
        put("B 最低", low_point(m, d, [g for g in G["B"] if not m.body(m.geom_bodyid[g]).name.endswith("base_link")]), t)
    print("   最近距离（外凸包，偏保守）：" + "，".join(f"{k} {v * 100:.1f} cm（{t:.1f} s）" for k, (v, t) in near.items()), flush=True)
    return near


def hit_distance(rig, qa, qb, gear):
    rig.pose(qa, qb, gear, True)
    cid = rig.m.camera("pov").id
    return float(np.linalg.norm(rig.d.cam_xpos[cid] - rig.d.xpos[rig.ball]))


class Film:
    def __init__(self, rig):
        self.rig = rig
        self.ren = mujoco.Renderer(rig.m, H, W)
        self.o_pov, self.o_over = mujoco.MjvOption(), mujoco.MjvOption()
        for o in (self.o_pov, self.o_over):
            o.sitegroup[:] = 0
            o.geomgroup[3] = 0  # 碰撞凸块不画
        self.o_over.geomgroup[1] = 1

    def view(self, cam, opt):
        self.ren.update_scene(self.rig.d, camera=cam, scene_option=opt)
        img = self.ren.render().copy()
        return paint_face(self.rig.m, self.rig.d, self.ren, cam, opt, img)

    def frame(self, white, cap_right, cap_left):
        right = self.view("pov", self.o_pov)
        if white > 0:
            right = (right * (1 - white) + 255 * white).astype(np.uint8)
        left = self.view("over", self.o_over)
        right = stamp(right, cap_right, 14, H - 44)
        right = stamp(right, "成片画面（白模，不是实拍）", 14, 12)
        left = stamp(left, cap_left, 14, 12)
        return left, right

    def close(self):
        self.ren.close()


def encode(path, size):
    return subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size,
                             "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "19", "-pix_fmt", "yuv420p", str(path)],
                            stdin=subprocess.PIPE)


def write_video(frames, n, stem):
    """frames(i) → (left, right)；写 旁观＋成片 和 只看成片 两条。"""
    if shutil.which("ffmpeg") is None:
        raise SystemExit("找不到 ffmpeg")
    with ExitStack() as st:
        both = st.enter_context(encode(OUT / f"{stem}_旁观加成片画面.mp4", f"{2 * W}x{H}"))
        pov = st.enter_context(encode(OUT / f"{stem}_只看成片画面.mp4", f"{W}x{H}"))
        for i in range(n):
            left, right = frames(i)
            f = np.hstack([left, right])
            f[:, W - 2:W + 2] = 255
            both.stdin.write(f.tobytes())
            pov.stdin.write(right.tobytes())
        for e in (both, pov):
            e.stdin.close()
            if e.wait(timeout=300):
                raise SystemExit("FFmpeg 编码失败")
    print(f"写好 {stem}_旁观加成片画面.mp4、{stem}_只看成片画面.mp4（{n / FPS:.1f} s）", flush=True)


def sheet(frames, idx, labels, name, ncol=2):
    from PIL import Image
    rows = []
    for i, lab in zip(idx, labels):
        left, right = frames(i)
        f = np.hstack([left, right])
        f[:, W - 2:W + 2] = 255
        rows.append(stamp(f[::2, ::2].copy(), lab, 8, H // 2 - 34, 18))
    while len(rows) % ncol:
        rows.append(np.full_like(rows[0], 255))
    Image.fromarray(np.vstack([np.hstack(rows[k:k + ncol]) for k in range(0, len(rows), ncol)])).save(OUT / name)
    print("写好", name, flush=True)


def export(ts, qa, qb, ex):
    """关节角表，格式照 PR #24：表里的 a_joint… 是**相机臂**、b_joint… 是**夹爪臂**（不是臂位 A、B！），
    再加 gripper_gear（真机闭合比例 × 11）和 ball_held。相机臂在哪个臂位写在 关节角.meta.json，
    import_previz.py 读到后按 --camera-arm b 放：表的 a_ 列进 B 轨（摄影臂），b_ 列进 A 轨（道具臂）。"""
    with (OUT / "关节角.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", "time_s", *(f"a_joint{i}_rad" for i in range(1, 8)), *(f"b_joint{i}_rad" for i in range(1, 8)),
                    "gripper_gear", "ball_held"])
        for i, (t, a, b, k) in enumerate(zip(ts, qa, qb, ex)):
            w.writerow([i, round(float(t), 6), *map(float, b), *map(float, a), round(closure_at(t) * GEAR_CLOSED, 4), int(k["held"])])  # 相机臂在前
    meta = {"camera_arm": CAM_ARM, "marks": [[T_HELD, "夹住"], [T5, "正脸"], [T_HIT, "碰上"]],
            "one_take": [0.0, T_HIT], "placement": {a: [*PLACE[a].pos[:2], PLACE[a].yaw] for a in PLACE}}
    (OUT / "关节角.meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"写好 关节角.csv（{len(ts)} 帧）和 关节角.meta.json", flush=True)


def main():
    ap = argparse.ArgumentParser(description="小球广告 cine 白模")
    ap.add_argument("mode", choices=("check", "stills", "film", "export", "real"))
    ap.add_argument("args", nargs="*", help="stills：时刻（秒）；real：轨迹 JSON")
    args = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    rig = Rig()
    print(f"夹这颗球：模型 {GEAR_HOLD:.2f} 档，真机闭合比例 {GRIP_HOLD:.2f}；指垫正中在夹持点前 {OFF[0] * 100:.1f} cm")
    print(f"相机：水平视场角 {HFOV_DEG:.0f}°（估计），竖直 {VFOV_DEG:.1f}°；转盘面高 {TT_TOP * 100:.1f} cm（按 scene.json 拍摄对象点反推）")
    if args.mode == "real":
        return real(rig, Path(args.args[0]))
    ts = np.arange(0, TEND, 1 / FPS)
    qa, ea, qb, eb, ex = solve_all(rig, ts)
    print(f"翻面一共转 {np.degrees(np.linalg.norm(rotvec(R_F @ R_G.T))):.0f}°；正脸时球心 {P_F.round(3).tolist()}，镜头 {C5.round(3).tolist()}")
    ok = report("A 道具臂", rig.A, qa, ea, ts) & report("B 摄影臂", rig.B, qb, eb, ts)
    if args.mode == "check":
        check(rig, ((ts[i], qa[i], qb[i], ex[i]["gear"], ex[i]["held"]) for i in range(0, len(ts), 2)))
        i = int(T_HIT * FPS)
        print(f"   碰上那一下：镜头离球心 {hit_distance(rig, qa[i], qb[i], ex[i]['gear']) * 100:.1f} cm", flush=True)
        return
    if args.mode == "export":
        if not ok:
            raise SystemExit("有够不着的地方，没有导表")
        export(ts, qa, qb, ex)
        return
    film = Film(rig)

    def frames(i):
        k = ex[i]
        rig.pose(qa[i], qb[i], k["gear"], k["held"])
        cap = [c for t0, c in CAPS if ts[i] >= t0][-1]
        return film.frame(k["white"], cap, f"旁观 · 白模时间 {ts[i]:.2f} s")
    try:
        if args.mode == "stills":
            if args.args:
                from PIL import Image
                for t in map(float, args.args):
                    left, right = frames(int(round(t * FPS)))
                    Image.fromarray(np.hstack([left, right])).save(OUT / f"试看_{t:05.2f}秒.png")
                    print("写好", f"试看_{t:05.2f}秒.png")
            else:
                sheet(frames, [int(round(t * FPS)) for t in KEYS], [f"{t:.2f} s" for t in KEYS], "关键帧.png")
            return
        write_video(frames, len(ts), "白模")
        sheet(frames, [int(round(t * FPS)) for t in KEYS], [f"{t:.2f} s" for t in KEYS], "关键帧.png")
    finally:
        film.close()


def real(rig, path):
    """按编排器放慢后的真机时间线渲染：两条轨迹从同一时刻开始，夹爪按轨迹里的夹爪键开合，
    夹爪合到 GRIP_HOLD 时算夹住了球。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    tr = {a: data[a] for a in ("a", "b")}
    q = {a: np.array(tr[a]["q"]) for a in tr}
    dt = {a: tr[a]["dt"] for a in tr}
    keys = tr[GRIP_ARM].get("gripper") or []
    end = max((len(q[a]) - 1) * dt[a] for a in tr)
    ts = np.arange(0, end + 1e-9, 1 / FPS)
    kt = np.array([k["time"] for k in keys]) if keys else np.array([0.0])
    kc = np.array([k["closure"] for k in keys]) if keys else np.array([0.0])
    t_hit = data.get("marks", {}).get("碰上")

    def at(a, t):
        x = t / dt[a]
        i = int(np.clip(np.floor(x), 0, len(q[a]) - 2))
        f = np.clip(x - i, 0, 1)
        return (1 - f) * q[a][i] + f * q[a][i + 1]
    def state(t):
        c = float(np.interp(t, kt, kc))
        held = c >= GRIP_HOLD - 1e-3
        gear = GEAR_OPEN + (GEAR_HOLD - GEAR_OPEN) * min(c / GRIP_HOLD, 1.0)
        return t, at(GRIP_ARM, t), at(CAM_ARM, t), gear, held

    print(f"真机时间线 {end:.1f} s：按编排出的轨迹每 1/15 s 查一次")
    check(rig, (state(t) for t in np.arange(0, end + 1e-9, 1 / 15)))
    if t_hit:
        _, qa, qb, gear, _ = state(t_hit)
        print(f"   碰上那一下（真机 {t_hit:.1f} s）：镜头离球心 {hit_distance(rig, qa, qb, gear) * 100:.1f} cm", flush=True)
    film = Film(rig)

    def frames(i):
        t, qa, qb, gear, held = state(ts[i])
        c = float(np.interp(t, kt, kc))
        rig.pose(qa, qb, gear, held)
        white = float(np.clip((t - (t_hit - 0.07)) / 0.07, 0, 1)) if t_hit else 0.0
        return film.frame(white, f"真机时间线 {t:.1f} s（按我们的限制放慢）", f"旁观 · 真机时间 {t:.1f} / {end:.1f} s · 夹爪闭合 {c:.2f}")
    try:
        write_video(frames, len(ts), "真机时间线")
        picks = np.linspace(0, len(ts) - 1, 8).astype(int)
        sheet(frames, picks, [f"{ts[i]:.1f} s" for i in picks], "真机时间线_八帧.png")
    finally:
        film.close()


if __name__ == "__main__":
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        main()
