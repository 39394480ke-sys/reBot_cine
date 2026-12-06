"""全片白模 第 5 版。鹿鹿看完第 4 版问：「为啥碰镜子的时候，会碾几下？？」
那几下是曦宝在第 2 版加的：碰上后弹一下又贴回去，再瓶盖顶着镜面把瓶子拧过去、拧回来，贴着磨了一秒半。
这一版只改干杯那一下，别的和第 4 版一样（结尾先凑近相机镜头，再拉远露出整只相机臂，没有点头）：
  - 瓶盖碰一下镜子就弹开 1.5 cm（两个瓶盖之间看着隔 3 cm），轻轻停住，不再贴回去。
  - 不拧了。
  - 少了拧的那 0.8 秒，镜头早半秒甩向镜子；全片 18.4 秒。
镜子约 97 cm 宽，朝开口那头伸出灯箱约 35 cm；灯箱左墙最前面 5 cm 要让开（或者把左墙拆掉，它在镜子背后）。
两只 P7 只算姿态不跑物理；查了夹爪臂有没有戳进镜面、两只臂互相离多远，别的碰撞没查。镜子里的画面是自己算的。
用法：python film_v5.py <输出文件夹> [check|stills|film|clean]
  clean：只出相机画面、不打任何字（给 Seedance 当参考视频用）。"""
import json, subprocess, sys, warnings
from pathlib import Path
import numpy as np, mujoco

import orbit as O
from render_support import stamp
S = O.S
W, H, FPS = S.W, S.H, S.FPS
lerp = O.lerp
B_BASES = [(0.64, 0.12)]                             # B 臂底座（灯箱右边）；第 3 版四个候选里挑中的那个
def swoop(x): return 1 - (1 - S.smooth(x)) ** 2                        # 起步快、落点轻，头尾速度都是 0

def rotz(deg): return S.rot("z", deg)
def roty(deg):
    a = np.radians(deg); c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
def az(deg):                                         # 从 -Y 起、朝 +X 为正的方位角 → 水平方向
    a = np.radians(deg); return np.array([np.sin(a), -np.cos(a), 0.0])

# ---------- 镜子（只在第 ③ 段出现）：竖着立，镜面过灯箱正中，两头顶到左墙和右墙 ----------
MG = 5                                               # 镜子单独一个显示分组（2 是机械臂外壳，不能占）
WG, TG = 4, 3                                        # 第 ③ 段挡右墙的白板一组；灯箱的顶另分一组（镜子里要照得到顶，照不到左墙）
def set_mirror(psi):
    global PSI, U, N, M_NEAR, M_FAR
    PSI = psi
    U, N = az(psi), np.array([np.cos(np.radians(psi)), np.sin(np.radians(psi)), 0.0])   # U 沿镜面朝开口那头，N 是镜面朝向
    h = S.BOX / 2 - 0.003
    lim = [sorted((-h / U[k], h / U[k])) for k in (0, 1) if abs(U[k]) > 1e-9]
    M_NEAR, M_FAR = min(l[1] for l in lim), -max(l[0] for l in lim)
set_mirror(-50.0)
M_NEAR = 0.66                                        # 第 4 版：镜子朝开口那头加长（原来 0.31，顶到左墙），拉远时整只相机臂才装得下
LW_Y0 = -0.19                                        # 左墙最前面 5 cm 让开，加长的镜子从这儿伸出去
M_TOP = 0.44

_add = O.add_bottle                                  # orbit.py 的版本（瓶盖上带白色 T 记号）
def add_bottle(parent, pos, R):
    b = _add(parent, pos, R)                         # 这次瓶子不挂在夹爪上，放在世界里，每帧自己摆
    BX = mujoco.mjtGeom.mjGEOM_BOX
    q = S.mat2quat(S.cols(-U, [0, 0, 1], N))
    hw, hh = (M_NEAR + M_FAR) / 2, (M_TOP - S.FLOOR) / 2
    c = U * (M_NEAR - M_FAR) / 2 + [0, 0, S.FLOOR + hh]
    parent.add_geom(name="mirror", type=BX, size=[hw, hh, 0.002], pos=c - N * 0.002, quat=q, rgba=[0.8, 0.85, 0.9, 1], group=MG)
    parent.add_geom(name="mirror_back", type=BX, size=[hw + 0.004, hh + 0.004, 0.0015], pos=c + U * 0.004 + [0, 0, 0.004] - N * 0.0055,
                    quat=q, rgba=[0.95, 0.42, 0.05, 1], group=MG)  # 橙色背板，只在靠开口那条边和上边露出一圈
    h, white = S.BOX / 2, [0.96, 0.96, 0.97, 1]      # 第 ③ 段把右墙的口子挡上一段；留给小臂过的那个缝，外面再立一块白板、地上铺白纸，挡住从缝里看出去的视线
    parent.add_geom(name="wall_right3", type=BX, size=[0.003, (WALL3[1] - WALL3[0]) / 2, h], pos=[h, (WALL3[0] + WALL3[1]) / 2, h], rgba=white, group=WG)
    bx, (y0, y1) = BACK3
    parent.add_geom(name="wall_back3", type=BX, size=[0.003, (y1 - y0) / 2, h], pos=[bx, (y0 + y1) / 2, h], rgba=white, group=WG)
    parent.add_geom(name="floor_back3", type=BX, size=[(bx - h) / 2, (y1 - y0) / 2, 0.003], pos=[(bx + h) / 2, (y0 + y1) / 2, 0.003], rgba=white, group=WG)
    CY = mujoco.mjtGeom.mjGEOM_CYLINDER                  # 瓶盖记号：一串由大到小的圆片拼成水滴，尖朝 -x（转正以后尖朝上）
    for k, (r, x) in enumerate([(0.0050, 0.0020), (0.0040, -0.0012), (0.0029, -0.0040), (0.0018, -0.0062), (0.0009, -0.0080)]):
        b.add_geom(name=f"cap_drop{k}", type=CY, size=[r, 0.0004], pos=[x, 0, 0.2003], rgba=[1, 1, 1, 1])
    eye, look = np.array(OVER3[0]), np.array(OVER3[1])
    parent.add_camera(name="overview3", pos=eye, quat=S.mat2quat(S.look_frame(eye, look)), fovy=31)
    return b
WALL3 = (-0.03, 0.10)                                # 白板挡住右墙 y 从 -3 到 10 cm；再往前 21 cm 是留给小臂过的缝
BACK3 = (0.50, (-0.27, 0.0))                         # 缝外面 26 cm 处再立一块白板（x，y 的范围），它和灯箱之间的桌面铺白纸
OVER3 = ([0.62, -1.55, 1.20], [0.06, -0.26, 0.14])   # 第 ③ 段的旁观机位：换到右前上方，才看得到镜面

# ---------- ①② 点头 + 环绕（一个长镜头） ----------
T1 = 4.4                                             # 点头这段多长，之后接 orbit.py 的 8 秒
Z_NOD, DFACE, FOV1, NOD = 0.16, 0.38, 22.0, 22.0     # 相机高度；夹爪离镜头 38 cm（最近对焦 37）；画面收到 22°（后期放大）；点头 22°
def set_nod(phi, lookdir, face):
    """phi：点头时相机在哪（方位角）；lookdir：相机朝哪看；face：夹爪偏航。lookdir 和 face 一样就是正脸，差几度就是侧几度。"""
    global PHI_NOD, CAM0, FACE, AIM, TIP, G_IN
    PHI_NOD, FACE = phi, face
    CAM0 = O.R_CAM * az(phi) + [0, 0, Z_NOD]
    AIM = rotz(face) @ [1.0, 0, 0]                   # 夹爪背后的方向，它从这个方向探过来
    TIP = CAM0 + DFACE * (rotz(lookdir) @ [1.0, 0, 0]) + [0, 0, 0.01]        # 点头时夹爪尖在哪
    G_IN = TIP + 0.12 * AIM + [0, 0, 0.03]           # 从后面 12 cm 探过来（再远离底座太近，够不着）
set_nod(0.0, 55.0, 50.0)                             # 相机在正前方，朝右 35° 看夹爪；夹爪只差 5° 就是正脸
GRASP = np.array([0.0, 0.0, S.FLOOR + 0.16])         # 夹瓶颈的位置
PRE = GRASP - 0.10 * (rotz(O.YAW0) @ [-1.0, 0, 0])   # 先退后 10 cm 对准，再直着送进去

def seg1(t):
    come = swoop((t - 0.2) / 0.8)                    # 夹爪探过来，先快后慢
    see = S.smooth((t - 0.3) / 0.45)                 # 镜头从瓶子甩到夹爪，同时收紧画面
    nod = NOD * np.sin(2 * np.pi * np.clip((t - 1.05) / 0.9, 0, 1)) ** 2     # 夹爪点两下
    back = np.sin(np.pi * np.clip((t - 2.0) / 0.5, 0, 1)) ** 2               # 画面回点一下
    turn = S.smooth((t - 2.55) / 1.2)                # 夹爪转向瓶子
    grab = S.smooth((t - 3.65) / 0.4)                # 送进去夹住
    go = S.smooth((t - 2.6) / 1.5)                   # 镜头跟着滑到环绕镜的起点（右下）
    yaw = lerp(FACE, O.YAW0, turn)
    gR = rotz(yaw) @ roty(-nod)
    wrist = lerp(G_IN, TIP, come) + rotz(yaw) @ [0.15, 0, 0]                 # 以手腕为支点点头
    grip = lerp(lerp(wrist + gR @ [-0.15, 0, 0], PRE, turn), GRASP, grab)
    cam = O.R_CAM * az(lerp(PHI_NOD, O.PHI0, go)) + [0, 0, lerp(Z_NOD, 0.09, go)]
    look = lerp(lerp(np.array([0, 0, 0.11]), TIP + [0, 0, -0.005 - 0.028 * back], see), GRASP + [0, 0, -0.06], go)
    gap = lerp(lerp(10.0, 3.0, S.smooth((t - 0.6) / 0.35)), 8.0, S.smooth((t - 4.05) / 0.25))   # 到跟前张开 → 最后夹住瓶颈
    return dict(cam=cam, look=look, grip=grip, gR=gR, gap=gap, held=False, fovy=lerp(lerp(30.0, FOV1, see), 30.0, go))

def seg12(t):
    if t < T1: return seg1(t)
    k = O.path(t - T1); k.update(gap=8.0, held=True, fovy=30.0); return k

# ---------- ③ 干杯 + 镜子 ----------
T3 = 6.0
G3, RC = 30.0, 0.45                                  # 干杯时镜头和镜面的夹角；离碰杯点 45 cm
S_P = -0.08                                          # 碰杯点在镜面上的位置（沿 U，负的是往里）
S_F, D1 = 0.27, 0.20                                 # 凑近时正对镜面上哪一点；离镜面多近（倒影在 2 倍远处，40 cm）
S_B, D_B = 0.40, 0.42                                # 拉远以后相机在哪（沿镜面、离镜面）
AIM_B, PITCH_B = 6.5, 1.5                            # 拉远以后镜头往左偏、往上抬多少度：整只臂摆在画面中间，夹爪臂留在画外
T_BACK, D_BACK = 3.45, 1.8                           # 第几秒开始往后拉；拉多久
TILT, ZG, GAP = 18.0, 0.20, 0.0015                   # 瓶子朝镜子歪 18°；夹持点高 20 cm；碰上时留 1.5 mm
PART, T_PAN = 0.015, 2.0                             # 碰完弹开多远（镜子里看是两倍，约 3 cm）；第几秒镜头甩向镜子
YAW3 = PSI                                           # 夹爪正对着镜面伸进来（和镜面垂直）
B3_L = [0.62]                                        # 第 ③ 段 B 臂底座：从碰杯点沿镜面法线退出来多远（第 3 版挑中的）
T_HIT, FOVC, FOV_NEAR, FOV_FAR = 1.0, 26.0, 14.0, 27.0   # 第几秒碰上；干杯时画面 26°；凑近时收到 14°；拉远放宽到 27°（都靠后期裁切）
PROFILE = [(0.030, 0.035), (0.0265, 0.062), (0.029, 0.088), (0.030, 0.112), (0.0245, 0.138), (0.0155, 0.162), (0.0125, 0.185),
           (0.0148, 0.188), (0.0148, 0.200), (0.0305, 0.077), (0.0305, 0.119)]   # 瓶子外形（半径，高度）

def contact(tilt):
    """瓶子歪 tilt 度时，夹持点离镜面多远瓶子刚好碰上。"""
    s, c = np.sin(np.radians(tilt)), np.cos(np.radians(tilt))
    return max((z - 0.16) * s + r * c for r, z in PROFILE)

def seg3(t):
    P0, F = U * S_P, U * S_F                         # 碰杯点、凑近时镜头正对的那一点（都在镜面上）
    wind = S.smooth((t - 0.35) / 0.25)               # 先往后收一下
    a = float(np.clip((t - 0.6) / (T_HIT - 0.6), 0, 1)) ** 2      # 再越来越快地撞过去
    tau = t - T_HIT
    bounce = PART * swoop((tau - 0.05) / 0.4) if tau > 0 else 0.0             # 碰一下（贴住两帧）就弹开，轻轻停住，不再贴回去
    shake = 0.006 * np.exp(-9 * tau) * np.sin(55 * tau) if tau > 0 else 0.0   # 镜头被震一下
    tilt = TILT * a
    grip = P0 + N * (lerp(0.085 + 0.03 * wind, contact(tilt) + GAP, a) + bounce) + [0, 0, ZG]   # 起步离镜面近一点，刚切过来两瓶都在画面里
    b = np.cos(np.radians(tilt)) * np.array([0, 0, 1.0]) - np.sin(np.radians(tilt)) * N
    xg = rotz(YAW3) @ [1.0, 0, 0]; xg = xg - np.dot(xg, b) * b; xg /= np.linalg.norm(xg)
    gR = S.cols(xg, np.cross(b, xg), b)
    pan = S.smooth((t - T_PAN) / 0.9)                 # 镜头甩向镜子，直接落在贴得很近的位置
    back = S.smooth((t - T_BACK) / D_BACK)           # 停一拍，再往后拉
    g = np.radians(G3)
    c1 = P0 + RC * (U * np.cos(g) + N * np.sin(g)) + [0, 0, 0.17]
    ca = F + N * D1 + [0, 0, 0.19]                   # 凑近：正对着镜子里的自己
    cb = U * S_B + N * D_B + [0, 0, 0.19]            # 拉远
    cam = lerp(lerp(c1, ca, pan), cb, back) + [0, 0, shake]
    lb = U * (S_B + D_B * np.tan(np.radians(AIM_B))) + [0, 0, 0.19 + D_B * np.tan(np.radians(PITCH_B))]
    look = lerp(lerp(P0 + [0, 0, 0.16], F + [0, 0, 0.19], pan), lb, back) + [0, 0, 2 * shake]
    return dict(cam=cam, look=look, grip=grip, gR=gR, gap=8.0, held=True, fovy=lerp(lerp(FOVC, FOV_NEAR, pan), FOV_FAR, back))


def track_best(arm, tg, seed):
    """顺着走会卡在关节限位上，所以换着从几帧起步，往前、往后各走一遍，挑没有够不着、离限位最远的。"""
    rng, n, best = np.random.default_rng(seed), len(tg), None
    for a in (0, n // 4, n // 2, 3 * n // 4, n - 1):
        for k in range(10):
            q0, e0 = arm.solve(tg[a][0], tg[a][1], S.NOMINAL if k == 0 else rng.uniform(arm.lo, arm.hi))
            if e0 > 1.0: continue
            qs, errs, bad = np.zeros((n, 7)), np.full(n, 99.0), 0; qs[a], errs[a] = q0, e0
            cap = n if best is None else best[0][0]              # 已经有更好的了，就不用把这条走完
            for idx in (range(a + 1, n), range(a - 1, -1, -1)):
                q = q0
                for i in idx:
                    q, errs[i] = arm.solve(tg[i][0], tg[i][1], q, iters=150); qs[i] = q
                    bad += errs[i] > 1.0
                    if bad > cap: break
                if bad > cap: break
            if bad > cap: continue
            key = (0, -arm.margin(qs)) if bad == 0 else (bad, float(errs.max()))
            if best is None or key < best[0]: best = (key, qs, errs)
    if best is None: return np.tile(S.NOMINAL, (n, 1)), np.full(n, 99.0)
    return best[1], best[2]

def report(name, arm, qs, errs, ts):
    bad = ts[errs > 1.0]
    v = np.degrees(np.abs(np.diff(qs, axis=0)).max(axis=0)) * FPS
    print(f"   {name}：最差误差 {errs.max():.2f}，离限位最近 {arm.margin(qs):.0f}°，关节最快 {v.max():.0f} 度/秒"
          + (f"，够不着的时段 {bad.min():.1f}–{bad.max():.1f} 秒（共 {len(bad)} 帧）" if len(bad) else ""), flush=True)
    return errs.max() <= 1.0

def set_gap(m, d, poses, x):                         # 夹爪开合档位，可以是小数（0 最开，11 合拢，8 ≈ 瓶颈粗细）
    i = int(np.clip(np.floor(x), 0, len(poses) - 2)); f = x - i
    for n in poses[i]["q"]:
        d.qpos[m.joint("g_" + n).qposadr[0]] = (1 - f) * poses[i]["q"][n] + f * poses[i + 1]["q"][n]

K_HOLD = S.cols([0, -1, 0], [1, 0, 0], [0, 0, 1])    # 夹住时瓶子相对夹爪怎么放（和 shot.py 的 bottle_side 一样）
def place_bottle(m, d, B, held):
    bid = m.body("bottle").id
    if held:
        mujoco.mj_kinematics(m, d)
        p, R = d.site_xpos[B.sid].copy(), d.site_xmat[B.sid].reshape(3, 3)
        m.body_pos[bid] = p + R @ [0, 0, -0.16]; m.body_quat[bid] = S.mat2quat(R @ K_HOLD)
    else:
        m.body_pos[bid] = [0, 0, S.FLOOR]; m.body_quat[bid] = S.mat2quat(rotz(O.YAW0 - 90))

def into_mirror(m, d, root):
    """夹爪臂（含夹爪）离镜面最近多少米；负数就是戳进去了。"""
    best = 9.0
    for g in range(m.ngeom):
        if m.body_rootid[m.geom_bodyid[g]] != root or m.geom_type[g] != mujoco.mjtGeom.mjGEOM_MESH: continue
        mid = m.geom_dataid[g]; v = m.mesh_vert[m.mesh_vertadr[mid]: m.mesh_vertadr[mid] + m.mesh_vertnum[mid]]
        w = d.geom_xpos[g] + v @ d.geom_xmat[g].reshape(3, 3).T
        best = min(best, float((w @ N).min()))
    return best

def reflect(m, d, ren, opt, cam, img, ids=False):
    """把镜子里该看到的东西贴进镜面：相机搬到镜子后面的对称位置拍一张，左右翻转，只贴在画面里露出镜面的那些像素上。
    ids=True 时不出图，返回每个像素是哪个零件（镜面上的像素换成镜子里照到的零件）和镜面遮罩。"""
    cid = m.camera(cam).id
    ren.enable_segmentation_rendering(); ren.update_scene(d, camera=cam, scene_option=opt); seg = ren.render().copy()
    mask = (seg[..., 0] == m.geom("mirror").id) & (seg[..., 1] == int(mujoco.mjtObj.mjOBJ_GEOM))
    if not ids: ren.disable_segmentation_rendering()
    if not mask.any():
        ren.disable_segmentation_rendering(); return (seg[..., 0].copy(), mask) if ids else img
    p, C = d.cam_xpos[cid].copy(), d.cam_xmat[cid].reshape(3, 3)
    p2, f = p - 2 * np.dot(p, N) * N, -C[:, 2]; f2 = f - 2 * np.dot(f, N) * N
    free = mujoco.MjvCamera(); free.type = mujoco.mjtCamera.mjCAMERA_FREE
    free.lookat[:] = p2 + f2; free.distance = 1.0
    free.azimuth = np.degrees(np.arctan2(f2[1], f2[0])); free.elevation = np.degrees(np.arcsin(np.clip(f2[2], -1, 1)))
    o = mujoco.MjvOption(); o.geomgroup[:] = opt.geomgroup; o.sitegroup[:] = 0
    o.geomgroup[1] = 0; o.geomgroup[MG] = 0              # 镜子自己、镜子背后的左墙不画；别的跟这台相机看到的一样
    old = m.vis.global_.fovy; m.vis.global_.fovy = m.cam_fovy[cid]
    ren.update_scene(d, camera=free, scene_option=o); v = ren.render()[:, ::-1]
    m.vis.global_.fovy = old
    if ids:
        ren.disable_segmentation_rendering(); out = seg[..., 0].copy(); out[mask] = v[..., 0][mask]; return out, mask
    out = img.copy(); out[mask] = (0.9 * v[mask] + 0.1 * 225).astype(np.uint8)
    return out

def arms_gap(m, d, AG, BG):
    """两只臂（含相机、夹爪）最近离多远，按零件的外凸包算，偏保守。"""
    best, ft = 9.0, np.zeros(6)
    for a in AG:
        for b in BG: best = min(best, mujoco.mj_geomDistance(m, d, a, b, 0.5, ft))
    return best

def main(OUT, MODE):
    OUT.mkdir(parents=True, exist_ok=True)
    poses = json.loads((S.HERE / "models" / "g2p_poses.json").read_text())
    m = S.build("free", np.array([*B_BASES[0], 0.0]), add_prop=add_bottle); d = mujoco.MjData(m)
    A, B = S.Arm(m, d, "a_", "a_cam"), S.Arm(m, d, "b_", "b_grip")
    CAT, AG, BG = {}, [], []                             # 每个零件算哪一类（看镜子里照到了什么用）
    for i in range(m.ngeom):
        if m.geom(i).name.startswith(("a_vis", "b_vis")):    # 真机 P7 是哑光黑
            m.geom_matid[i] = -1; m.geom_rgba[i] = [0.13, 0.13, 0.14, 1]
        if m.geom_group[i] == 1 and m.geom_pos[i][2] > S.BOX - 0.01: m.geom_group[i] = TG
        elif m.geom_group[i] == 1: LW = i                # 左墙
        bn = m.body(m.geom_bodyid[i]).name
        if bn in ("b_base_link", "b_link1", "b_link2", "b_link3", "b_link4"): CAT[i] = "身"
        elif bn in ("b_link5", "b_link6", "b_link7", "b_tool"): CAT[i] = "腕"
        elif bn.startswith("g_"): CAT[i] = "爪"
        elif m.geom_type[i] == mujoco.mjtGeom.mjGEOM_PLANE: CAT[i] = "外"
        elif bn == "a_base_link": CAT[i] = "座"
        elif bn.startswith(("a_", "camera")): CAT[i] = "相"
        if bn.startswith(("a_", "camera")): AG.append(i)
        if bn.startswith(("b_", "g_")): BG.append(i)
    for n in ("cap_mark1", "cap_mark2"):                 # orbit.py 加的白色 T 藏起来，换成水滴
        g = m.geom(n).id; m.geom_rgba[g, 3] = 0; m.geom_pos[g, 2] = 0.19
    bid, pov = m.body("b_base_link").id, m.camera("pov").id
    WALLS = [m.geom("wall_right3").id, m.geom("wall_back3").id]
    ts1, ts3 = np.arange(0, T1 + O.T_END, 1 / FPS), np.arange(0, T3, 1 / FPS)
    cam1, grip1, ex1 = S.targets(seg12, ts1); cam3, grip3, ex3 = S.targets(seg3, ts3)
    print(f"镜子朝向 {PSI:.0f}°，宽 {(M_NEAR + M_FAR)*100:.0f} cm；干杯时夹持点离镜面 {contact(TILT)*100:.1f} cm；凑近时倒影离镜头 {2*D1*100:.0f} cm，拉远后 {2*D_B*100:.0f} cm", flush=True)

    print("A 臂（相机）")
    qa1, e = track_best(A, cam1, 1); ok = report("①② 点头+环绕", A, qa1, e, ts1)
    qa3, e = track_best(A, cam3, 3); ok &= report("③ 干杯+镜子", A, qa3, e, ts3)
    print("B 臂（夹爪）①②：底座在灯箱右边，几个位置各试一遍")
    best = None
    for base in B_BASES:
        m.body_pos[bid] = [base[0], base[1], 0.0]
        q1, e1 = track_best(B, grip1, 2)
        print(f"  底座 {base}"); g1 = report("①②", B, q1, e1, ts1)
        key = (not g1, -B.margin(q1) if g1 else float(e1.max()))
        if best is None or key < best[0]: best = (key, base, q1)
    key, base1, qb1 = best; ok &= not key[0]
    print(f"①② 底座选 {base1}", flush=True)
    print("B 臂（夹爪）③：底座挪到右前方，正对着镜面伸进来")
    P0, best = U * S_P, None
    for L in B3_L:
        base = tuple(float(x) for x in np.round((P0 + L * N)[:2], 3))
        m.body_pos[bid] = [base[0], base[1], 0.0]
        q3, e3 = track_best(B, grip3, 4)
        print(f"  底座 {base}（离碰杯点 {L*100:.0f} cm）"); g3 = report("③", B, q3, e3, ts3)
        gapm, ab, wl = 9.0, 9.0, 9.0
        for i in range(0, len(ts3), 2):                  # 全程查：夹爪臂有没有戳进镜面、两只臂离多远
            d.qpos[A.qadr], d.qpos[B.qadr] = qa3[i], q3[i]; mujoco.mj_forward(m, d)
            gapm = min(gapm, into_mirror(m, d, bid)); ab = min(ab, arms_gap(m, d, AG, BG)); wl = min(wl, arms_gap(m, d, WALLS, BG))
        print(f"   夹爪臂离镜面最近 {gapm*1000:.0f} mm，两只臂最近 {ab*100:.0f} cm，夹爪臂离挡右墙的白板最近 {wl*100:.0f} cm", flush=True)
        okb = g3 and gapm > 0 and ab > 0.03 and wl > 0.01
        key = (not okb, -B.margin(q3) if okb else float(e3.max()))
        if best is None or key < best[0]: best = (key, base, q3)
    key, base3, qb3 = best; ok &= not key[0]
    print(f"③ 底座选 {base3}，比 ①② 的位置挪了 {np.hypot(base3[0] - base1[0], base3[1] - base1[1])*100:.0f} cm", flush=True)
    if not ok:
        print("!! 有够不着的地方，先不出片"); return

    from PIL import Image
    ren = mujoco.Renderer(m, H, W)
    def opts(seg):
        o1, o2 = mujoco.MjvOption(), mujoco.MjvOption()
        o1.sitegroup[:] = 0; o2.sitegroup[:] = 0
        o1.geomgroup[1] = 0; o2.geomgroup[TG] = 1            # 旁观不画左墙和顶；相机画面两样都画
        for o in (o1, o2): o.geomgroup[MG] = o.geomgroup[WG] = int(seg == 3)      # 镜子和挡右墙的白板只在第 ③ 段出现
        return o1, o2
    def pose(seg, i):
        ex, qa, qb, base = (ex1, qa1, qb1, base1) if seg == 1 else (ex3, qa3, qb3, base3)
        m.body_pos[bid] = [base[0], base[1], 0.0]
        y0 = LW_Y0 if seg == 3 else -S.BOX / 2           # 第 ③ 段左墙最前面让开，给加长的镜子
        m.geom_size[LW][1], m.geom_pos[LW][1] = (S.BOX / 2 - y0) / 2, (S.BOX / 2 + y0) / 2
        d.qpos[A.qadr], d.qpos[B.qadr] = qa[i], qb[i]
        set_gap(m, d, poses, ex[i]["gap"]); place_bottle(m, d, B, ex[i]["held"]); m.cam_fovy[pov] = ex[i]["fovy"]
        mujoco.mj_forward(m, d)
    def shot(seg, i):
        pose(seg, i); o1, o2 = opts(seg)
        over = "overview3" if seg == 3 else "overview"
        ren.update_scene(d, camera=over, scene_option=o1); left = ren.render().copy()
        ren.update_scene(d, camera="pov", scene_option=o2); right = ren.render().copy()
        if seg == 3:
            left, right = reflect(m, d, ren, o1, over, left), reflect(m, d, ren, o2, "pov", right)
        t = (ts1 if seg == 1 else ts3)[i]
        cap = "③ 干杯（碰一下就分开）→ 镜头转向镜子：先凑近，再拉远" if seg == 3 else ("① 夹爪凑过来点点头" if t < T1 else "② 举起来环绕，落到瓶盖")
        if MODE != "clean":
            stamp(right, "相机拍到的画面（白模，不是实拍）", 14, 12); stamp(right, cap, 14, H - 58)
            stamp(left, "旁观", 14, 12)
        return left, right
    def seen(t):
        """第 ③ 段第 t 秒，相机画面里各样东西占百分之几（镜子里照到的、直接看到的分开算）。"""
        pose(3, int(round(t * FPS))); ids, mask = reflect(m, d, ren, opts(3)[1], "pov", None, ids=True); out = {}
        out["镜面"] = float(mask.mean())
        for nm, reg in (("镜", mask), ("直", ~mask)):
            x = ids[reg]
            for c in ("身", "腕", "爪", "座", "相"): out[nm + c] = 100 * np.isin(x, [g for g, k in CAT.items() if k == c]).sum() / ids.size
            out[nm + "外"] = 100 * (np.isin(x, [g for g, k in CAT.items() if k == "外"]) | (x < 0)).sum() / ids.size
        return out
    print("第 ③ 段相机画面里看得到什么（占画面百分之几）")
    for t, nm in ((0.2, "刚切过来"), (T_HIT + 0.02, "碰上"), (T_HIT + 0.5, "分开以后"), (T_PAN - 0.05, "甩镜头前")):
        s = seen(t)
        print(f"   {nm}：镜子里 臂身和底座 {s['镜身']:.1f}，小臂手腕 {s['镜腕']:.1f}，夹爪 {s['镜爪']:.1f}，棚外 {s['镜外']:.1f}｜"
              f"直接看到 臂身 {s['直身']:.1f}，小臂手腕 {s['直腕']:.1f}，夹爪 {s['直爪']:.1f}，棚外 {s['直外']:.1f}", flush=True)
    for t, nm in ((T_PAN + 1.15, "凑近停住"), (T_BACK + 0.5 * D_BACK, "拉到一半"), (T3 - 0.05, "最后一帧")):
        s = seen(t)
        print(f"   {nm}：镜子里 相机臂底座 {s['镜座']:.2f}，相机臂其余 {s['镜相']:.1f}，夹爪臂 {s['镜身'] + s['镜腕'] + s['镜爪']:.2f}，镜子外面（没照进镜子的画面）{100 - 100 * s['镜面']:.1f}｜直接看到夹爪臂 {s['直身'] + s['直腕'] + s['直爪']:.2f}", flush=True)
    if MODE == "check":
        ren.close(); return

    def sheet(picks, name, cols=2):
        rows = []
        for seg, t in picks:
            l, r = shot(seg, int(round(t * FPS)))
            f = np.hstack([l, r]); f[:, W - 2:W + 2] = 255
            rows.append(f[::2, ::2])
        while len(rows) % cols: rows.append(np.full_like(rows[0], 255))
        grid = np.vstack([np.hstack(rows[k:k + cols]) for k in range(0, len(rows), cols)])
        Image.fromarray(grid).save(OUT / name); print("写好", name, flush=True)

    KEYS = [(1, 0.1), (1, 1.27), (1, 3.3), (1, T1 + 2.4), (1, T1 + 5.4), (1, T1 + 7.8),
            (3, 0.2), (3, T_HIT + 0.02), (3, T_HIT + 0.5), (3, T_PAN + 0.45), (3, T_PAN + 1.15), (3, T_BACK + 0.45 * D_BACK), (3, T_BACK + 0.7 * D_BACK), (3, T3 - 0.1)]
    try:
        if MODE == "stills":
            sheet([k for k in KEYS if k[0] == 3], "试看v5_第三段八帧.png")
            for t, nm in ((T_HIT + 0.02, "试看v5_碰上.png"), (T_HIT + 0.5, "试看v5_分开.png"), (T_PAN + 0.45, "试看v5_甩镜头.png"), (T_PAN + 1.15, "试看v5_凑近.png"), (T_BACK + 0.5 * D_BACK, "试看v5_拉到一半.png"), (T3 - 0.1, "试看v5_拉远露出整只臂.png")):
                l, r = shot(3, int(round(t * FPS))); Image.fromarray(np.hstack([l, r])).save(OUT / nm)
            return
        enc = lambda size, name: subprocess.Popen(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", size, "-r", str(FPS),
             "-i", "-", "-c:v", "libx264", "-crf", "19", "-pix_fmt", "yuv420p", str(OUT / name)], stdin=subprocess.PIPE)
        if MODE == "clean":
            f1 = enc(f"{W}x{H}", "全片v5_相机画面_无字.mp4")
            try:
                for seg, n in ((1, len(ts1)), (3, len(ts3))):
                    for i in range(n): f1.stdin.write(shot(seg, i)[1].tobytes())
            finally:
                f1.stdin.close(); f1.wait(timeout=120)
            print("写好 全片v5_相机画面_无字.mp4", flush=True); return
        f1, f2 = enc(f"{2*W}x{H}", "全片v5_旁观加相机画面.mp4"), enc(f"{W}x{H}", "全片v5_只看相机画面.mp4")
        try:
            for seg, n in ((1, len(ts1)), (3, len(ts3))):
                for i in range(n):
                    l, r = shot(seg, i)
                    f = np.hstack([l, r]); f[:, W - 2:W + 2] = 255
                    f1.stdin.write(f.tobytes()); f2.stdin.write(r.tobytes())
        finally:
            for f in (f1, f2): f.stdin.close(); f.wait(timeout=120)
        sheet(KEYS, "全片v5_十四帧.png")
        print(f"写好 全片：{(len(ts1) + len(ts3)) / FPS:.1f} 秒，{len(ts1) + len(ts3)} 帧", flush=True)
    finally:
        ren.close()

if __name__ == "__main__":
    with warnings.catch_warnings():
        warnings.simplefilter("ignore"); main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "film")
