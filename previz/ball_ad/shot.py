"""可乐片分镜动画：两只 P7、G2P 夹爪、简化相机、可乐瓶、48 cm 灯箱。
只算姿态不跑物理：每帧给两只臂的末端一个目标位置，反解出关节角，摆好后渲染。
用法：python shot.py <输出文件夹> [镜头号，如 1 3 5；不写就是全部]
左半幅是旁观视角，右半幅是 A 臂上那台相机看到的画面。
模型来源见 models/来源.txt（P7 和 G2P 都是求之官方 GitHub 上 MIT 许可的那份）。"""
import json
import subprocess
import sys
import warnings
from pathlib import Path

import mujoco
import numpy as np

HERE = Path(__file__).resolve().parent
W, H, FPS = 960, 540, 30

# ---------- 摆位（米）。灯箱中心在原点，开口朝 -Y ----------
BOX = 0.48
FLOOR = 0.006                            # 棚底上表面
A_BASE = np.array([0.0, -0.92, 0.0])     # 拿相机的臂，正对开口
B_BASES = [np.array([x, y, 0.0]) for x in (0.46, 0.52, 0.58, 0.64, 0.70) for y in (-0.30, -0.20, -0.10)]
CAM_Y = -0.42                            # 相机离瓶子 42 cm（最近对焦 37 cm）
NOMINAL = np.array([0, -0.65, 0, -1.2, 0, 0.2, 0.0])
COLA, ORANGE_SODA = [0.17, 0.07, 0.04, 1], [0.98, 0.55, 0.05, 1]
RED, ORANGE_LABEL = [0.85, 0.08, 0.1, 1], [0.95, 0.35, 0.0, 1]


def mat2quat(R):
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.asarray(R, float).flatten())
    return q


def cols(x, y, z):
    return np.array([x, y, z], float).T


def rot(axis, deg):
    a = np.radians(deg); c, s = np.cos(a), np.sin(a)
    return {"x": np.array([[1, 0, 0], [0, c, -s], [0, s, c]]),
            "z": np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])}[axis]


def lathe(profile, n=48):
    """把一条轮廓线绕 Z 轴转一圈，得到瓶子的外形。"""
    verts, faces = [], []
    for r, z in profile:
        for k in range(n):
            a = 2 * np.pi * k / n
            verts.append([r * np.cos(a), r * np.sin(a), z])
    for i in range(len(profile) - 1):
        for k in range(n):
            a, b = i * n + k, i * n + (k + 1) % n
            faces += [[a, b, b + n], [a, b + n, a + n]]
    return np.array(verts, float), np.array(faces, int)


def load_arm():
    s = mujoco.MjSpec.from_file(str(HERE / "models" / "p7_mit.xml"))
    s.meshdir = str(HERE / "models" / "p7_v3")
    return s


def add_bottle(parent, pos, R):
    """无牌子的可乐瓶：深色瓶身、红盖、红标签带，标签正面有一块白色空白（没有字）。瓶子坐标：z 朝上，+x 是标签正面。"""
    CY, BX = mujoco.mjtGeom.mjGEOM_CYLINDER, mujoco.mjtGeom.mjGEOM_BOX
    b = parent.add_body(name="bottle", pos=pos, quat=mat2quat(R))
    b.add_geom(name="bottle_body", type=mujoco.mjtGeom.mjGEOM_MESH, meshname="bottle", rgba=COLA)
    b.add_geom(name="bottle_label", type=CY, size=[0.0305, 0.021], pos=[0, 0, 0.098], rgba=RED)
    b.add_geom(name="bottle_cap", type=CY, size=[0.0148, 0.006], pos=[0, 0, 0.194], rgba=RED)
    for k, a in enumerate(np.radians([-24, -12, 0, 12, 24])):      # 白色空白贴在标签正面，几小块拼成弧面
        b.add_geom(name=f"bottle_patch{k}", type=BX, size=[0.0006, 0.0035, 0.012],
                   pos=[0.0306 * np.cos(a), 0.0306 * np.sin(a), 0.098], quat=mat2quat(rot("z", np.degrees(a))),
                   rgba=[0.97, 0.97, 0.97, 1])
    return b


def build(hold, b_base, add_prop=add_bottle):
    """hold：B 臂夹着什么——card_wide 横卡、card_tall 竖卡、bottle_top 从上面夹瓶颈、bottle_side 从侧面夹瓶颈、mirror 镜子。"""
    spec = mujoco.MjSpec()
    spec.visual.global_.offwidth, spec.visual.global_.offheight = W, H
    spec.visual.headlight.ambient = [0.45, 0.45, 0.45]
    spec.visual.headlight.diffuse = [0.5, 0.5, 0.5]
    spec.visual.quality.shadowsize = 4096
    spec.add_texture(name="sky", type=mujoco.mjtTexture.mjTEXTURE_SKYBOX, builtin=mujoco.mjtBuiltin.mjBUILTIN_FLAT,
                     rgb1=[0.86, 0.87, 0.89], rgb2=[0.86, 0.87, 0.89], width=64, height=384)
    spec.add_material(name="mirror", rgba=[0.9, 0.92, 0.95, 1], reflectance=0.92)
    wb = spec.worldbody
    BX, PL, CY = mujoco.mjtGeom.mjGEOM_BOX, mujoco.mjtGeom.mjGEOM_PLANE, mujoco.mjtGeom.mjGEOM_CYLINDER
    white, t, h = [0.96, 0.96, 0.97, 1], 0.003, BOX / 2
    wb.add_geom(type=PL, size=[3, 3, 0.1], rgba=[0.62, 0.6, 0.57, 1], pos=[0, 0, -0.001])
    wb.add_geom(type=BX, size=[h, h, t], pos=[0, 0, t], rgba=white)                      # 棚底
    wb.add_geom(name="wall_back", type=BX, size=[h, t, h], pos=[0, h, h], rgba=white)                      # 后墙
    wb.add_geom(type=BX, size=[t, h, h], pos=[-h, 0, h], rgba=white, group=1)            # 左墙（旁观时隐藏）
    wb.add_geom(type=BX, size=[h, h, t], pos=[0, 0, BOX], rgba=white, group=1)           # 顶（旁观时隐藏）
    wb.add_geom(type=BX, size=[t, 0.07, h], pos=[h, 0.17, h], rgba=white)                # 右墙只留靠后一条，前面剪开给 B 臂
    wb.add_light(pos=[0, -0.1, 0.46], dir=[0, 0.1, -1], castshadow=True, diffuse=[0.55, 0.55, 0.55])
    wb.add_light(pos=[-1.0, -1.6, 1.6], dir=[0.5, 0.7, -0.6], castshadow=False, diffuse=[0.35, 0.35, 0.35])

    prof = [(0.0, 0.0), (0.026, 0.0), (0.0295, 0.008), (0.030, 0.035), (0.0265, 0.062), (0.029, 0.088),
            (0.030, 0.112), (0.0245, 0.138), (0.0155, 0.162), (0.0125, 0.185), (0.0135, 0.19), (0.0, 0.19)]
    v, f = lathe(prof)
    spec.add_mesh(name="bottle", uservert=v.flatten(), userface=f.flatten())

    # A 臂 + 相机（Ace Pro 2 官方外形尺寸 71.9 × 52.2 × 38 mm，这里是简化的方块）
    wb.add_frame(pos=A_BASE, quat=mat2quat(rot("z", 90))).attach_body(load_arm().body("base_link"), "a_", "")
    # 相机坐标：-z 是镜头朝向（= 法兰朝外），y 是画面上方
    cam = spec.body("a_tool0").add_body(name="camera", pos=[0, 0, 0.034],
                                        quat=mat2quat(cols([0, 1, 0], [1, 0, 0], [0, 0, -1])))
    cam.add_geom(type=BX, size=[0.036, 0.026, 0.019], rgba=[0.08, 0.08, 0.09, 1])
    cam.add_geom(type=CY, size=[0.015, 0.004], pos=[0.014, 0.004, -0.021], rgba=[0.02, 0.02, 0.03, 1])
    cam.add_geom(type=CY, size=[0.0105, 0.0045], pos=[0.014, 0.004, -0.0215], rgba=[0.25, 0.3, 0.45, 1])
    cam.add_geom(type=CY, size=[0.012, 0.0075], pos=[0, 0, 0.0265], rgba=[0.3, 0.3, 0.32, 1])   # 转接件
    cam.add_site(name="a_cam", pos=[0.014, 0.004, -0.026], group=4)
    cam.add_camera(name="pov", pos=[0.014, 0.004, -0.027], fovy=30)   # 约等于只用原画面中间三分之一多一点

    # B 臂 + G2P 夹爪 + 夹着的东西
    wb.add_frame(pos=b_base, quat=mat2quat(rot("z", 180))).attach_body(load_arm().body("base_link"), "b_", "")
    g = mujoco.MjSpec.from_file(str(HERE / "models" / "g2p_visual.xml"))
    for geom in g.geoms:
        geom.rgba = [0.75, 0.75, 0.76, 1] if "tactile" in geom.meshname else [0.1, 0.1, 0.11, 1]
    # 夹爪自己的坐标：-x 是指尖方向，y 是两指开合方向。让 -x 对着法兰朝外
    gf = spec.body("b_tool0").add_frame(quat=mat2quat(cols([0, 0, -1], [0, 1, 0], [1, 0, 0])))
    gf.attach_body(g.body("umi_base_link"), "g_", "")
    hand = spec.body("g_umi_base_link")
    tip = -0.15                                    # 指尖夹持点在夹爪坐标里的位置
    hand.add_site(name="b_grip", pos=[tip, 0, 0], group=4)
    card = [0.95, 0.42, 0.05, 1]
    if hold == "card_wide":                        # 横卡，夹右缘
        hand.add_geom(type=BX, size=[0.17, 0.001, 0.085], pos=[tip - 0.155, 0, 0], rgba=card)
    elif hold == "card_tall":                      # 竖卡，夹上端的侧边，卡垂在下面
        hand.add_geom(type=BX, size=[0.025, 0.001, 0.13], pos=[tip - 0.01, 0, -0.115], rgba=card)
    elif hold == "mirror":                         # 镜子（板的背面），盒子的 +z 面会反光，让它朝着相机
        hand.add_geom(name="mirror", type=BX, size=[0.10, 0.10, 0.002], pos=[tip - 0.085, 0, 0], rgba=[0.8, 0.85, 0.9, 1],
                      quat=mat2quat(cols([1, 0, 0], [0, 0, 1], [0, -1, 0])))
        hand.add_geom(name="mirror_back", type=BX, size=[0.104, 0.001, 0.104], pos=[tip - 0.085, 0.003, 0], rgba=card)
    elif hold == "mirror_logo":                    # 小圆镜盖在标签中间：夹爪竖过来，上下两指捏住镜子边，镜面（+z）朝相机
        hand.add_geom(name="mirror", type=CY, size=[0.023, 0.0015], pos=[tip, 0, 0], rgba=[0.8, 0.85, 0.9, 1])
    elif hold == "bottle_top":                     # 夹爪朝下夹瓶颈；瓶子 z = 夹爪 +x，标签正面 = 夹爪 y
        add_prop(hand, [tip - 0.175, 0, 0], cols([0, 1, 0], [0, 0, 1], [1, 0, 0]))
    elif hold == "bottle_side":                    # 夹爪横着夹瓶颈；瓶子 z = 夹爪 z，标签正面 = 夹爪 -y
        add_prop(hand, [tip, 0, -0.16], cols([0, -1, 0], [1, 0, 0], [0, 0, 1]))
    if not hold.startswith("bottle"):              # 瓶子自己立在棚里，标签正面朝开口
        add_prop(wb, [-0.07 if hold == "mirror" else 0.0, 0, FLOOR], rot("z", -90))

    eye, look = np.array([-0.85, -1.55, 0.95]), np.array([0.22, -0.42, 0.16])
    fwd = (look - eye) / np.linalg.norm(look - eye)
    right = np.cross(fwd, [0, 0, 1]); right /= np.linalg.norm(right)
    wb.add_camera(name="overview", pos=eye, quat=mat2quat(cols(right, np.cross(right, fwd), -fwd)), fovy=31)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return spec.compile()


def look_frame(p, target):
    f = (target - p) / np.linalg.norm(target - p)
    r = np.cross(f, [0, 0, 1]); r /= np.linalg.norm(r)
    return cols(r, np.cross(r, f), -f)


class Arm:
    def __init__(self, m, d, prefix, site):
        self.m, self.d, self.sid = m, d, m.site(site).id
        j = [m.joint(f"{prefix}joint{i}") for i in range(1, 8)]
        self.qadr = np.array([x.qposadr[0] for x in j])
        self.dadr = np.array([x.dofadr[0] for x in j])
        self.lo, self.hi = np.array([x.range[0] for x in j]), np.array([x.range[1] for x in j])

    def err(self, pos, R):
        m, d = self.m, self.d
        mujoco.mj_kinematics(m, d); mujoco.mj_comPos(m, d)
        qc, qt, qn, qe, e = np.zeros(4), np.zeros(4), np.zeros(4), np.zeros(4), np.zeros(6)
        mujoco.mju_mat2Quat(qc, d.site_xmat[self.sid]); mujoco.mju_mat2Quat(qt, np.asarray(R, float).flatten())
        mujoco.mju_negQuat(qn, qc); mujoco.mju_mulQuat(qe, qt, qn)
        mujoco.mju_quat2Vel(e[3:], qe, 1.0)
        e[:3] = pos - d.site_xpos[self.sid]
        return e

    def solve(self, pos, R, q0, iters=300):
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
            dq += (np.eye(7) - np.linalg.pinv(J) @ J) @ (0.02 * (NOMINAL - q))   # 多出来的那个自由度往舒服的姿势靠
            q = np.clip(q + np.clip(dq, -0.2, 0.2), self.lo, self.hi)
        d.qpos[self.qadr] = q
        e = self.err(pos, R)
        return q, max(float(np.linalg.norm(e[:3])) * 1000, float(np.degrees(np.linalg.norm(e[3:]))))

    def solve_best(self, pos, R, rng, tries=30):
        best = None
        for k in range(tries):
            q, e = self.solve(pos, R, NOMINAL if k == 0 else rng.uniform(self.lo, self.hi))
            score = (e > 1.0, np.linalg.norm(q - NOMINAL) if e <= 1.0 else e)
            if best is None or score < best[0]:
                best = (score, q, e)
        return best[1], best[2]

    def track(self, targets, rng, tries=30):
        """沿一串目标走一遍，返回每帧关节角和最差误差（毫米或度，取大的）。"""
        q, out, worst = None, [], 0.0
        for pos, R in targets:
            q, e = self.solve_best(pos, R, rng, tries) if q is None else self.solve(pos, R, q)
            out.append(q.copy()); worst = max(worst, e)
        return np.array(out), worst

    def margin(self, qs):
        return float(np.degrees(np.minimum(qs - self.lo, self.hi - qs).min()))


def smooth(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


GRIP_FLAT = np.eye(3)        # 夹爪横着、指尖朝 -X（从右边伸进棚子）


def shot1(t):
    """揭幕：卡不动，镜头从卡后面升起来。"""
    s = smooth((t - 0.6) / 3.0)
    z = 0.06 + 0.22 * s
    return dict(cam=[0.0, CAM_Y, z], look=[0.0, 0.0, z - (z - 0.105) * s], grip=[0.17, -0.20, 0.092], gR=GRIP_FLAT)


def shot2(t):
    """标签转正：镜头边推近边往右绕，瓶子往反方向转，停住时标签正对镜头。夹爪从侧面夹着瓶颈，带着瓶子原地转。"""
    s = smooth((t - 0.5) / 3.2)
    phi = np.radians(-22 * (1 - s)); r = 0.54 - 0.12 * s
    return dict(cam=[r * np.sin(phi), -r * np.cos(phi), 0.115], look=[0, 0, 0.10],
                grip=[0, 0, FLOOR + 0.16], gR=rot("z", 30 * (1 - s)))


def shot3(t):
    """换口味：卡不动，镜头横着滑过去，卡挡住瓶子的那一下，可乐换成橙味汽水。"""
    s = smooth((t - 0.5) / 3.6)
    x = 0.13 - 0.26 * s
    return dict(cam=[x, CAM_Y, 0.10], look=[x, 0.0, 0.10], grip=[0.025, -0.20, 0.25], gR=GRIP_FLAT, swapped=x < 0.0)


def shot4(t):
    """干杯：镜头迎上去，瓶子碰过来，碰上那一下镜头轻轻一抖。"""
    s = smooth((t - 0.4) / 1.8)
    hit = t - 2.2
    shake = 0.006 * np.exp(-6 * hit) * np.sin(38 * hit) if hit > 0 else 0.0
    grip = np.array([0.0, 0.11 - 0.16 * s, 0.20 + 0.02 * s])
    return dict(cam=[0.0, -0.54 + 0.10 * s, 0.15 + shake], look=grip + [0, 0, -0.06 + 2 * shake],
                grip=grip, gR=rot("x", 16 * s))


def shot5(t):
    """镜子揭晓：镜头慢慢拉远，中途点一下头。镜子里是拿相机的那只臂。"""
    s = smooth((t - 0.4) / 4.0)
    nod = 0.035 * np.sin(np.pi * min(max((t - 2.6) / 1.0, 0.0), 1.0)) ** 2
    return dict(cam=[0.11, CAM_Y - 0.16 * s, 0.14], look=[0.07, 0.0, 0.13 - nod * 6],
                grip=[0.20, -0.04, 0.135], gR=GRIP_FLAT)


#        名字        路径   时长  B 臂夹着什么   夹爪开合档（11 = 合拢，8 ≈ 瓶颈粗细）
SHOTS = {"1": ("揭幕", shot1, 4.2, "card_wide", 11),
         "2": ("标签转正", shot2, 4.2, "bottle_side", 8),
         "3": ("换口味", shot3, 4.6, "card_tall", 11),
         "4": ("干杯", shot4, 3.4, "bottle_side", 8),
         "5": ("镜子揭晓", shot5, 5.0, "mirror", 11)}


def mirror_view(m, d, ren, opt, pov):
    """镜子里的画面：把相机搬到镜子后面的对称位置拍一张，左右翻转，再贴进镜面那一块。
    （MuJoCo 离屏渲染不画镜面反光，所以自己算。）"""
    import cv2
    gid, cid = m.geom("mirror").id, m.camera("pov").id
    c, R = d.geom_xpos[gid].copy(), d.geom_xmat[gid].reshape(3, 3)
    n = R[:, 2]                                     # 镜面法线（朝相机）
    p, C = d.cam_xpos[cid].copy(), d.cam_xmat[cid].reshape(3, 3)
    refl = lambda v: v - 2 * np.dot(v, n) * n
    p2, f2 = p - 2 * np.dot(p - c, n) * n, refl(-C[:, 2])
    hide = [m.geom(x).id for x in ("mirror", "mirror_back", "wall_back")] + \
           [i for i in range(m.ngeom) if m.geom(i).name.startswith("bottle")]
    keep = m.geom_rgba[hide].copy()
    m.geom_rgba[hide, 3] = 0
    free = mujoco.MjvCamera()
    free.type = mujoco.mjtCamera.mjCAMERA_FREE
    free.lookat[:] = p2 + f2; free.distance = 1.0
    free.azimuth = np.degrees(np.arctan2(f2[1], f2[0])); free.elevation = np.degrees(np.arcsin(f2[2]))
    old = m.vis.global_.fovy; m.vis.global_.fovy = m.cam_fovy[cid]
    ren.update_scene(d, camera=free, scene_option=opt); img = ren.render()[:, ::-1].copy()
    m.vis.global_.fovy = old; m.geom_rgba[hide] = keep
    f = (H / 2) / np.tan(np.radians(m.cam_fovy[cid]) / 2)
    quad = []
    for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        v = C.T @ (c + R[:, 0] * sx * 0.10 + R[:, 1] * sy * 0.10 - p)
        quad.append([W / 2 + v[0] / -v[2] * f, H / 2 - v[1] / -v[2] * f])
    mask = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(mask, np.array(quad, np.int32), 255)
    out = pov.copy(); out[mask > 0] = (0.92 * img[mask > 0] + 0.08 * 235).astype(np.uint8)
    return out


def targets(path, ts):
    cam, grip, extra = [], [], []
    for t in ts:
        k = path(t)
        p = np.array(k["cam"], float)
        cam.append((p, look_frame(p, np.array(k["look"], float))))
        grip.append((np.array(k["grip"], float), np.array(k["gR"], float)))
        extra.append(k)
    return cam, grip, extra


def set_gripper(m, d, poses, idx):
    for n, v in poses[idx]["q"].items():
        d.qpos[m.joint("g_" + n).qposadr[0]] = v


def main(OUTDIR, WANT):
    rng = np.random.default_rng(7)
    poses = json.loads((HERE / "models" / "g2p_poses.json").read_text())
    OUTDIR.mkdir(parents=True, exist_ok=True)

    # 先给 B 臂挑一个五格都够得着的底座位置（每格抽几帧试）
    score = {}
    for key in SHOTS:
        name, path, dur, hold, gi = SHOTS[key]
        m = build(hold, B_BASES[0]); d = mujoco.MjData(m)
        B, bid = Arm(m, d, "b_", "b_grip"), m.body("b_base_link").id
        _, grip, _ = targets(path, np.linspace(0, dur, 4))
        for i, base in enumerate(B_BASES):
            m.body_pos[bid] = base
            qs, worst = B.track(grip, rng, 10)
            score.setdefault(i, []).append((worst, B.margin(qs)))
    ok = [i for i, v in score.items() if max(w for w, _ in v) < 1.0]
    for i, v in score.items():
        print(f"B 底座 ({B_BASES[i][0]:.2f}, {B_BASES[i][1]:.2f})：各格最差误差", [round(w, 1) for w, _ in v],
              "离限位", [round(mg) for _, mg in v], flush=True)
    if not ok:
        print("没有一个底座位置五格都够得着，取误差最小的那个")
        ok = [min(score, key=lambda i: max(w for w, _ in score[i]))]
    best = max(ok, key=lambda i: min(mg for _, mg in score[i]))
    b_base = B_BASES[best]
    print(f"B 臂底座选 ({b_base[0]:.2f}, {b_base[1]:.2f})", flush=True)

    for key in WANT:
        name, path, dur, hold, gi = SHOTS[key]
        m = build(hold, b_base); d = mujoco.MjData(m)
        A, B = Arm(m, d, "a_", "a_cam"), Arm(m, d, "b_", "b_grip")
        set_gripper(m, d, poses, gi)
        ts = np.arange(0, dur, 1 / FPS)
        cam, grip, extra = targets(path, ts)
        qa, ea = A.track(cam, rng)
        qb, eb = B.track(grip, rng)
        print(f"第 {key} 格 {name}：A 臂最差误差 {ea:.2f}、离限位最近 {A.margin(qa):.0f}°；"
              f"B 臂最差误差 {eb:.2f}、离限位最近 {B.margin(qb):.0f}°（误差单位：毫米或度）")
        print("   A 臂各关节走了（度）", np.round(np.degrees(np.ptp(qa, axis=0))).astype(int),
              " B 臂", np.round(np.degrees(np.ptp(qb, axis=0))).astype(int), flush=True)
        ren = mujoco.Renderer(m, H, W)
        opt_over, opt_pov = mujoco.MjvOption(), mujoco.MjvOption()
        opt_over.geomgroup[1] = 0
        opt_over.sitegroup[:] = 0; opt_pov.sitegroup[:] = 0      # 不画模型里自带的标记点
        out = OUTDIR / f"第{key}格_{name}.mp4"
        ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                               "-s", f"{2*W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "20",
                               "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
        body_g, label_g = m.geom("bottle_body").id, m.geom("bottle_label").id
        stills = []
        for i in range(len(ts)):
            d.qpos[A.qadr], d.qpos[B.qadr] = qa[i], qb[i]
            swapped = extra[i].get("swapped", False)
            m.geom_rgba[body_g] = ORANGE_SODA if swapped else COLA
            m.geom_rgba[label_g] = ORANGE_LABEL if swapped else RED
            mujoco.mj_forward(m, d)
            ren.update_scene(d, camera="overview", scene_option=opt_over); left = ren.render().copy()
            ren.update_scene(d, camera="pov", scene_option=opt_pov); right = ren.render().copy()
            if hold == "mirror":
                right = mirror_view(m, d, ren, opt_pov, right)
            frame = np.hstack([left, right])
            frame[:, W - 2:W + 2] = 255
            ff.stdin.write(frame.tobytes())
            if i in (0, len(ts) // 2, len(ts) - 1):
                stills.append(frame[::2, ::2])
        ff.stdin.close(); ff.wait(); ren.close()
        from PIL import Image
        Image.fromarray(np.vstack(stills)).save(OUTDIR / f"第{key}格_{name}_三帧.png")
        print("   写好", out.name, f"{len(ts)} 帧", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:] or list(SHOTS))
