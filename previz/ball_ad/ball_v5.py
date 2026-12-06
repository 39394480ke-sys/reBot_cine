"""小球广告白模 · 第 5 版。RullerZhou 12-06 看完第 4 版说：
「第一个镜头推太远了，我希望近一点，第一个镜头是固定镜头。拍到眨眼，然后滚出来就行了。整体给我感觉还是太拖沓」。
这一版从 21.2 秒收到 15.3 秒，音乐用 14.8 秒的剪短版（../配乐/碰一碰_剪短版_14.8秒.wav，怎么剪的见 ../配乐/剪短.py）：
1. 第一镜拉近：屏幕占画面一大半，机位固定。只拍眨眼、滚出屏幕，球一出画面就切。4 秒收到 2 秒。
2. 球进棚更快（每秒 38 cm，1.9 秒停住）；夹爪跟着球一起到，球一停就夹，夹住就起。
3. 举起来翻面从 3.6 秒收到 2.6 秒；正脸停 1 秒；碰一碰还是 1.5 秒，碰在那一下重音上。
4. 字和旁观全景同第 4 版。
其余同前：开头那一段单独录；主办方 6.7 cm 的光球；台面上没有看得见的机关；正脸留在棚子里。

只算姿态不跑物理：球怎么滚是画的，不是仿真。碰撞只按零件外凸包粗查。
沿用同目录 film_v5.py、orbit.py、shot.py 的场景和工具。

用法：python ball_v5.py <输出文件夹> [film|export|check|stills|clean|scan]
"""
import argparse
import csv
import json
import shutil
import subprocess
import warnings
from contextlib import ExitStack
from pathlib import Path

import mujoco
import numpy as np

import film_v5 as F
from render_support import font_for, stamp, watermark

HERE = Path(__file__).resolve().parent
S = F.S
W, H, FPS = S.W, S.H, S.FPS
lerp, smooth, swoop, rotz, roty, az = F.lerp, S.smooth, F.swoop, F.rotz, F.roty, F.az
BX, CY, SP = mujoco.mjtGeom.mjGEOM_BOX, mujoco.mjtGeom.mjGEOM_CYLINDER, mujoco.mjtGeom.mjGEOM_SPHERE
Z = np.array([0.0, 0, 1])
VER = "v5"

# ---------- 剪短版音乐，和各镜头从第几秒开始 ----------
MUSIC = HERE / "配乐" / "碰一碰_剪短版_14.8秒.wav"
BAR0, BAR = 0.122, 1.9651                             # 原曲：第 1 小节从第几秒开始；一小节多长（每分钟 122.1 拍，4 拍一小节）
SEGS = [(0.0, 5.96, 5.9476), (5.9476, 19.7680, 5.8953), (11.8429, 27.6284, 0.7216), (12.5645, 30.315, 2.205)]   # 剪短版每一段：(片子里从第几秒, 原曲从第几秒, 多长)
MUSIC_END = 14.77
def orig(t):                                          # 片子里的第 t 秒是原曲的第几秒
    f0, o0, _ = [g for g in SEGS if t >= g[0]][-1]; return o0 + t - f0
def film(to):                                         # 原曲的第 to 秒在片子里是第几秒
    f0, o0, _ = [g for g in SEGS if to >= g[1] - 1e-6][-1]; return f0 + to - o0
def bar(k, beat=0): return film(BAR0 + (k - 1) * BAR + beat * BAR / 4)      # 原曲第 k 小节在片子里是第几秒
T_BLINK, T_GO, T_EDGE = 0.10, 0.50, 1.27              # 开头：屏幕里的球眨一下眼；开始滚；滚到屏幕右边缘（低音刚垫进来）
T1 = bar(5)                                           # 2.02  鼓点进来：切到棚子里
T3 = T1 + 1.7                                         # 3.72  球停住
T4 = T1 + 1.83                                        # 3.85  夹爪落下去夹
T_LIFT = T4 + 0.85                                    # 4.70  夹住就起
T5 = T_LIFT + 2.65                                    # 7.35  正脸
T6 = bar(12); T_PUSH = T6 + 0.47                      # 7.92  碰一碰这一小节；8.39 开始往镜头送
T_HIT = bar(13)                                       # 9.88  碰上（那一下重音），切白
T7 = bar(13, 1)                                       # 10.37 白一拍以后出字
T8 = bar(15)                                          # 11.85 音乐收下来：旁观全景
T_CAP1, T_CAP2 = film(30.33), bar(17)                 # 12.58「这条片子，」；13.81 最后一记「没有摄影师」
TEND = 15.3                                           # 音乐完了以后字再停半秒
CAPS = [(0, "① 屏幕里的球眨眼、滚出来（固定镜头，单独录）"), (T1, "② 滚进棚子，停住（镜头跟着球，夹爪跟着到）"),
        (T4, "③ 夹住，举起来翻个面"), (T5, "④ 正脸"), (T_PUSH, "⑤ 碰一碰"), (T_HIT, "⑥ 字"), (T8, "⑦ 旁观全景（另一台手机拍的）")]
FILM = (1, 5)                                         # CAPS 里第 2–5 个是相机臂那条不切的长镜头

# ---------- 道具摆位（米）。灯箱中心在原点，开口朝 -Y ----------
R_BALL = 0.0335                                       # 主办方的球，直径 6.7 cm
YT, XN = 0.0, 0.12                                    # 球沿 +X 滚，在灯箱正中那条线上；停在 x = 12 cm
ZC = S.FLOOR + R_BALL
NEST = np.array([XN, YT, ZC])
h_ = S.BOX / 2
X_TOP, X_RE, RAMP_H = -0.40, -h_, 0.02                # 小斜坡在左墙外面，坡脚正好接到棚底边上；左墙底下留一个口子让球滚进来
X0 = -0.37                                            # 球从这儿松手
GATE_Y, GATE_Z = 0.06, 0.10                           # 左墙那个口子：宽 12 cm、高 10 cm

# ---------- 球怎么滚（画出来的，不是仿真）：坡上加速，进棚以后匀匀地减速，正好停在 XN ----------
ROLL_T = 1.9                                          # 从进棚到停住用几秒
V_IN = 2 * (XN - X_RE) / ROLL_T; MU = V_IN ** 2 / (2 * (XN - X_RE)); A_RAMP = V_IN ** 2 / (2 * (X_RE - X0))
LEAD = 2 * (X_RE - X0) / V_IN + 0.20                  # 切到棚子里之前这么久松手：切过来的时候球刚进棚 0.25 秒，正在画面左边
DT = 1 / 600
def _roll():
    n = int((TEND + LEAD) / DT) + 2; xs = np.empty(n); x, v = X0, 0.0
    for i in range(n):
        if x < X_RE: v += A_RAMP * DT
        else: v = max(0.0, v - MU * DT)
        x = min(x + v * DT, XN) if v > 0 else x
        xs[i] = x
    return xs
BALL_X = _roll()
_cs = np.concatenate([[0.0], np.cumsum(BALL_X)])
def ball_x(t): return float(np.interp(t - T1 + LEAD, np.arange(len(BALL_X)) * DT, BALL_X))
def ball_xs(t, half=0.3):                             # 前后各 0.3 秒的平均：镜头跟的是这个，起停都柔一点
    a, b = int(np.clip((t - T1 + LEAD - half) / DT, 0, len(BALL_X) - 2)), int(np.clip((t - T1 + LEAD + half) / DT, 1, len(BALL_X)))
    return float((_cs[b] - _cs[a]) / (b - a))
SIGMA = -1                                            # 停住时头顶朝哪：-1 朝 -X（来的方向），+1 朝 +X。朝 -X 翻面转得少
def rest(sigma): return S.cols([0, 0, -1], [0, sigma, 0], [sigma, 0, 0])   # 球坐标：x 是脸朝哪、z 是头顶。停住时脸朝下
R_REST = rest(SIGMA)
def ball_free(t):
    if t < T1: return open_ball(t)
    x = ball_x(t)
    z = ZC + max(0.0, X_RE - x) * RAMP_H / (X_RE - X_TOP)
    return np.array([x, YT, z]), roty(np.degrees((x - XN) / R_BALL)) @ R_REST     # 不打滑地滚

# ---------- 开头那一段：单独摆在别处（离灯箱 2.4 m，两边互相看不见）。一块立着的屏幕，球从屏幕后面的小斜坡滚出来 ----------
O = np.array([0.0, -2.4, 0.0])
TAB_W, TAB_H, TAB_T, LEAN = 0.25, 0.175, 0.007, 12.0  # 屏幕（约 11 寸，底边贴着桌面立着），往后仰 12°
TX = -0.17
_s, _c = np.sin(np.radians(LEAN)), np.cos(np.radians(LEAN))
R_TAB = S.cols([1, 0, 0], [0, _s, _c], [0, -_c, _s])  # 屏幕坐标：x 朝右、y 沿屏幕朝上、z 是屏幕朝向
TAB_C = O + [TX, -R_BALL - 0.012 - TAB_H / 2 * _s - TAB_T / 2 * _c, S.FLOOR + TAB_H / 2 * _c + TAB_T / 2 * _s]
SCR_W, SCR_H = TAB_W / 2 - 0.009, TAB_H / 2 - 0.009   # 屏幕发光那一块的半宽、半高
SCR_C = TAB_C + R_TAB @ [0, 0, TAB_T / 2 + 0.0006]
SCR_CORNERS = [SCR_C + R_TAB @ [sx * SCR_W, sy * SCR_H, 0] for sx, sy in ((-1, 1), (1, 1), (1, -1), (-1, -1))]   # 左上、右上、右下、左下
SW_PX, SH_PX = 740, 500
XS0, X_EDGE = TX - 0.035, TX + TAB_W / 2               # 屏幕里的球一开始在哪；屏幕右边缘
V_OPEN, DEC_OPEN = 0.27, 0.012                        # 滚出屏幕时每秒 27 cm；球一出画面就切
X_FOOT = X_EDGE - 0.07                                # 小斜坡的坡脚（还藏在屏幕后面）
R_FRONT = S.cols([0, -1, 0], [1, 0, 0], [0, 0, 1])    # 开头这一段球的脸朝镜头，像轮子一样转着滚
def open_x(t):
    ta = 2 * ((T_EDGE - T_GO) - (X_EDGE - XS0) / V_OPEN); acc = V_OPEN / ta; u = t - T_GO
    if u <= 0: return XS0
    x = XS0 + (0.5 * acc * u * u if u < ta else 0.5 * acc * ta * ta + V_OPEN * (u - ta))
    return x - 0.5 * DEC_OPEN * max(0.0, t - T_EDGE) ** 2
def open_ball(t):                                     # 真球一直躲在屏幕里那颗球的正后面，到右边缘两颗正好接上
    x = open_x(t)
    z = ZC + max(0.0, X_FOOT - x) * 0.015 / (X_FOOT - (XS0 - 0.03))
    return O + [x, 0, z], roty(np.degrees((x - XS0) / R_BALL)) @ R_FRONT

# ---------- 夹爪怎么夹、翻到哪 ----------
OFF = np.array([0.034, 0, 0])                         # 指垫正中在夹持点坐标里的位置；main() 里按这颗球重新量
GEAR_OPEN, GEAR_HOLD = 0.3, 2.9                       # 张开；夹 6.7 cm 的球是几档（main() 里重新量）
B_BASES = [(0.58, 0.02), (0.61, 0.0)]                  # 夹爪臂底座的候选位置（灯箱右边），挑全程够得着、离限位最远的
def setup(tau, sy, psi, pf, d5=0.38, sigma=None):
    """tau：夹的时候夹爪从竖直往 B 臂底座那边歪多少度；sy：手腕正着还是反着；psi：正脸那一镜相机朝哪（从 +X 起算）；pf：正脸时球心在哪。"""
    global TAU, R_G, K_REL, DIR, P_F, R_F, C5, D5, R_REST, SIGMA, PSI
    TAU, D5, PSI = tau, d5, psi
    if sigma is not None: SIGMA = sigma; R_REST = rest(sigma)
    xs = np.array([np.sin(np.radians(tau)), 0, np.cos(np.radians(tau))]); ys = np.array([0, float(sy), 0])
    R_G = S.cols(xs, ys, np.cross(xs, ys))            # 夹爪坐标：x 指向夹爪身后，y 是两指开合方向
    K_REL = R_G.T @ R_REST                            # 夹住以后球相对夹爪怎么放，之后不变
    DIR = np.array([np.cos(np.radians(psi)), np.sin(np.radians(psi)), 0])
    P_F = np.array(pf, float)
    R_F = S.cols(-DIR, np.cross(Z, -DIR), Z) @ K_REL.T   # 正脸：脸正对相机、头顶朝上，反推夹爪该怎么摆
    C5 = P_F - d5 * DIR + [0, 0, -0.01]               # 正脸时相机在哪：离球 38 cm（最近对焦 37）
setup(25.0, 1, 60.0, (0.12, -0.03, 0.20))             # 正脸时球在棚子里：离右边棚口 12 cm、离前面棚口 21 cm（几组里挑的：两只臂离限位都最远）
PUSH, CAM_IN = 0.20, 0.05                             # 碰一碰：小球往镜头送 20 cm，相机迎 5 cm
PARK = np.array([0.30, 0.0, 0.30])                    # 夹爪上场前停在哪（画面外，右上方）
X_WAIT = -0.03                                        # 球还没进画面时，镜头对着这儿等
PHI3, R3 = -24.0, float(np.hypot(0.03, 0.42))         # 第 2 镜绕到左前方 24°；绕的半径

def rotvec(R):
    ang = np.arccos(np.clip((np.trace(R) - 1) / 2, -1, 1))
    if ang < 1e-9: return np.zeros(3)
    return np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]]) / (2 * np.sin(ang)) * ang
def rodrigues(v):
    ang = np.linalg.norm(v)
    if ang < 1e-9: return np.eye(3)
    k = v / ang; K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(ang) * K + (1 - np.cos(ang)) * K @ K
def slerp(Ra, Rb, u): return rodrigues(u * rotvec(Rb @ Ra.T)) @ Ra

def path(t):
    t_ball = t; t = max(t, T1)                        # 开头那一段两只臂在棚子这边等着不动
    # ----- 夹爪臂：球心该在哪（ctr）、夹爪怎么摆（gR）-----
    hover = NEST + 0.11 * R_G[:, 0]                   # 先停在小球上方 11 cm（沿夹爪自己的轴退出来）
    come = swoop((t - (T1 + 0.1)) / 1.7)              # 球还在滚，夹爪就从右上方探进来，球停稳时它正好到上方
    down = smooth((t - T4) / 0.5)                     # 第 3 镜：沿自己的轴落下去
    close = smooth((t - (T4 + 0.5)) / 0.3)            # 合拢夹住
    held = t >= T4 + 0.8
    lift = smooth((t - T_LIFT) / 2.6)                  # 举起来，同时挪到正脸的位置（音乐第 9 小节）
    flip = smooth((t - (T_LIFT + 0.4)) / 2.2)             # 像手腕一样翻过来
    push = smooth((t - T_PUSH) / (T_HIT - T_PUSH)) ** 1.6      # 第 5 镜：往镜头送，越来越快
    back = smooth((t - (T_HIT + 0.35)) / 1.2)         # 切白以后收回正脸的位置（成片里看不到，旁观看得到）
    ctr = lerp(lerp(PARK, hover, come), NEST, down)
    ctr = lerp(ctr, P_F, lift) + Z * 0.03 * np.sin(np.pi * lift) - DIR * PUSH * push * (1 - back)
    gR = slerp(R_G, R_F, flip)
    gap = lerp(GEAR_OPEN, GEAR_HOLD, close)
    # ----- 相机臂 -----
    bx = max(ball_xs(t), X_WAIT)                      # 第 1 镜：球进了画面、滚过这一点，镜头才跟上去，贴着台面跟到它停
    cam = np.array([bx - 0.03, YT - 0.42, 0.09])
    look = np.array([bx, YT, ZC + 0.012])
    orb = smooth((t - (T3 - 0.3)) / 1.8)              # 第 2 镜：绕到左前方
    if orb > 0:
        phi = lerp(np.degrees(np.arctan2(-0.03, 0.42)), PHI3, orb)
        cam = np.array([XN, YT, 0]) + R3 * az(phi) + [0, 0, lerp(0.09, 0.11, orb)]
    face = smooth((t - (T4 + 0.4)) / 3.1)             # 第 3 镜：跟着小球升起来，往它的正面绕
    ball_now = ctr if held else NEST
    shake = 0.005 * np.exp(-14 * (t - T_HIT)) * np.sin(70 * (t - T_HIT)) if t > T_HIT else 0.0
    cam = lerp(cam, C5, face) + DIR * CAM_IN * smooth((t - (T_PUSH + 0.2)) / (T_HIT - T_PUSH - 0.2)) * (1 - back) + Z * shake
    look = lerp(look, ball_now, face) + Z * 2 * shake
    fovy = lerp(26.0, 22.0, face)
    white = float(np.clip((t - (T_HIT - 0.07)) / 0.07, 0, 1)) if t < T7 else 0.0   # 正好在那一下重音上白透
    bp, bR = ball_free(t_ball)
    return dict(cam=cam, look=look, grip=ctr - gR @ OFF, gR=gR, gap=gap, held=held, fovy=fovy, white=white, ball=bp, ballR=bR, ctr=ctr)

# ---------- 场景：把 shot.py 里放可乐瓶的那一步换成放这些道具 ----------
def add_cam(wb, name, eye, look, fovy):
    eye, look = np.array(eye, float), np.array(look, float)
    wb.add_camera(name=name, pos=eye, quat=S.mat2quat(S.look_frame(eye, look)), fovy=fovy)

def props(wb, pos, R):
    grey, white, t = [0.8, 0.8, 0.82, 1], [0.96, 0.96, 0.97, 1], 0.003
    # 左墙重做一遍：底下正中留一个口子（原来那面整墙在 main() 里藏掉）
    wb.add_geom(name="lw_top", type=BX, size=[t, h_, (S.BOX - GATE_Z) / 2], pos=[-h_, 0, (S.BOX + GATE_Z) / 2], rgba=white, group=1)
    for sgn in (-1, 1):
        wb.add_geom(name=f"lw_{sgn}", type=BX, size=[t, (h_ - GATE_Y) / 2, GATE_Z / 2], pos=[-h_, sgn * (h_ + GATE_Y) / 2, GATE_Z / 2], rgba=white, group=1)
    ang = np.arctan2(RAMP_H, X_RE - X_TOP); L = np.hypot(RAMP_H, X_RE - X_TOP)
    wb.add_geom(name="ramp", type=BX, size=[L / 2, 0.03, 0.0015], pos=[(X_TOP + X_RE) / 2, YT, S.FLOOR + RAMP_H / 2 - 0.0015],
                quat=S.mat2quat(roty(np.degrees(ang))), rgba=grey)
    wb.add_geom(name="ramp_leg", type=BX, size=[0.003, 0.03, (S.FLOOR + RAMP_H) / 2], pos=[X_TOP, YT, (S.FLOOR + RAMP_H) / 2], rgba=grey)
    bc = C5 + 0.95 * DIR                              # 右后方的白板：正对着正脸那一镜的相机，立在棚子右后角外面
    wb.add_geom(name="board", type=BX, size=[0.33, 0.003, 0.25], pos=[bc[0], bc[1], 0.25], rgba=white,
                quat=S.mat2quat(S.cols([DIR[1], -DIR[0], 0], DIR, Z)))
    wb.add_geom(name="paper", type=BX, size=[0.27, 0.46, 0.0008], pos=[h_ + 0.27, 0.24, 0.0008], rgba=white)   # 右边桌面铺白纸
    wb.add_light(pos=[0.55, 0.25, 1.4], dir=[0, 0, -1], castshadow=False, diffuse=[0.22, 0.22, 0.22])   # 右边白纸、白板补一点光
    ball = wb.add_body(name="ball", pos=[X0, YT, ZC])
    ball.add_geom(name="ball", type=SP, size=[R_BALL], rgba=[0.95, 0.36, 0.05, 1])        # 光球；脸在 paint_face() 里贴
    # 开头那一段的桌面、白背景、屏幕、藏在屏幕后面的小斜坡
    dark = [0.09, 0.09, 0.1, 1]
    wb.add_geom(name="o_desk", type=BX, size=[1.0, 0.6, 0.01], pos=O + [0.1, 0, S.FLOOR - 0.01], rgba=white)
    wb.add_geom(name="o_back", type=BX, size=[1.3, 0.003, 0.5], pos=O + [0.1, 0.45, 0.5], rgba=white)
    wb.add_light(pos=O + [-0.3, -0.7, 1.5], dir=[0.25, 0.55, -1], castshadow=True, diffuse=[0.4, 0.4, 0.4])
    tab = wb.add_body(name="tablet", pos=TAB_C, quat=S.mat2quat(R_TAB))
    tab.add_geom(name="tab_body", type=BX, size=[TAB_W / 2, TAB_H / 2, TAB_T / 2], rgba=dark)
    tab.add_geom(name="screen", type=BX, size=[SCR_W, SCR_H, 0.0003], pos=[0, 0, TAB_T / 2 + 0.0003], rgba=[0.05, 0.07, 0.13, 1])
    foot = TAB_C + R_TAB @ [0, -TAB_H / 2, 0]
    wb.add_geom(name="tab_stand", type=BX, size=[0.05, 0.02, 0.004], pos=[foot[0], foot[1] + 0.01, S.FLOOR + 0.004], rgba=grey)
    x_top = XS0 - 0.03; a2 = np.arctan2(0.015, X_FOOT - x_top); L2 = np.hypot(0.015, X_FOOT - x_top)
    wb.add_geom(name="o_ramp", type=BX, size=[L2 / 2, 0.022, 0.0015], pos=O + [(x_top + X_FOOT) / 2, 0, S.FLOOR + 0.0075 - 0.0015],
                quat=S.mat2quat(roty(np.degrees(a2))), rgba=grey)
    wb.add_geom(name="o_ramp_leg", type=BX, size=[0.003, 0.022, 0.0075], pos=O + [x_top, 0, S.FLOOR + 0.0075], rgba=grey)
    add_cam(wb, "desk", O + [-0.105, -0.62, 0.14], O + [-0.105, -0.06, 0.082], 25)   # 开头那一段的固定机位：拉近，屏幕占画面一大半，右边留出球滚出来的地方
    add_cam(wb, "desk_over", O + [0.80, -0.45, 1.05], O + [-0.05, -0.02, 0.03], 30)  # 开头那一段的旁观：从右上方看，看得到屏幕后面的斜坡
    add_cam(wb, "over", [-0.95, -1.60, 0.98], [0.08, -0.36, 0.15], 33)     # 旁观（不画左墙和顶）
    add_cam(wb, "phone", [-0.80, -1.46, 0.66], [0.06, -0.40, 0.21], 37)    # 第 7 镜：手机固定机位
    return ball

def place_ball(m, d, B, k):
    bid = m.body("ball").id
    if k["held"]:                                     # 夹住以后跟着夹爪走
        mujoco.mj_kinematics(m, d)
        p, R = d.site_xpos[B.sid].copy(), d.site_xmat[B.sid].reshape(3, 3).copy()
        m.body_pos[bid] = p + R @ OFF; m.body_quat[bid] = S.mat2quat(R @ K_REL)
    else:
        m.body_pos[bid] = k["ball"]; m.body_quat[bid] = S.mat2quat(k["ballR"])

# ---------- 球上的脸：印上去的平面图案（照实物照片：左眼一竖，右眼一个直角的「<」，圆头，浅色）----------
FACE_HW = 0.095                                       # 笔画半宽（以球半径为 1）
FACE = [((-0.36, -0.30), (-0.36, 0.30)), ((0.44, 0.30), (0.14, 0.0)), ((0.14, 0.0), (0.44, -0.30))]   # 正对着脸看：横坐标朝右、纵坐标朝上
def paint_face(m, d, ren, cam, opt, img):
    """渲染完以后把脸贴到球面上：对画面里每个属于小球的像素，算出它是球面上的哪一点，落在笔画里就染成浅色。被挡住的地方不贴。"""
    gid, cid = m.geom("ball").id, m.camera(cam).id
    ren.enable_segmentation_rendering(); ren.update_scene(d, camera=cam, scene_option=opt); seg = ren.render().copy()
    ren.disable_segmentation_rendering()
    vs, us = np.nonzero((seg[..., 0] == gid) & (seg[..., 1] == int(mujoco.mjtObj.mjOBJ_GEOM)))
    if not len(vs): return img
    p, C = d.cam_xpos[cid], d.cam_xmat[cid].reshape(3, 3); f = (H / 2) / np.tan(np.radians(m.cam_fovy[cid]) / 2)
    dw = np.stack([(us + 0.5 - W / 2) / f, -(vs + 0.5 - H / 2) / f, -np.ones(len(us))], 1) @ C.T
    dw /= np.linalg.norm(dw, axis=1, keepdims=True)
    c, Rb = d.geom_xpos[gid], d.geom_xmat[gid].reshape(3, 3)
    oc = p - c; b = dw @ oc; disc = b * b - (oc @ oc - R_BALL ** 2); tt = -b - np.sqrt(np.maximum(disc, 0))
    n = (p + tt[:, None] * dw - c) @ Rb / R_BALL      # 球面上的点，换到球自己的坐标里
    y, z = n[:, 1], n[:, 2]; dist = np.full(len(y), 9.0)
    for (ay, az_), (by, bz) in FACE:
        vy, vz = by - ay, bz - az_; s = np.clip(((y - ay) * vy + (z - az_) * vz) / (vy * vy + vz * vz), 0, 1)
        dist = np.minimum(dist, np.hypot(y - ay - s * vy, z - az_ - s * vz))
    soft = np.maximum(0.012, 0.8 * tt / f / R_BALL)   # 边缘柔一个像素
    a = (np.clip((FACE_HW - dist) / soft + 0.5, 0, 1) * (n[:, 0] > 0.3) * (disc > 0))[:, None]
    out = img.copy(); px = out[vs, us].astype(float)
    out[vs, us] = (px * (1 - a) + (0.22 * px + 0.78 * np.array([255.0, 236, 222])) * a).astype(np.uint8)
    return out

# ---------- 屏幕上的小动画：橙球眨一下眼，往右滚出屏幕。球的大小、位置和后面那颗真球一样 ----------
_scr = {}
def screen_img(t):
    from PIL import Image, ImageDraw
    key = int(round(t * FPS))
    if key in _scr: return _scr[key]
    _scr.clear()
    t = key / FPS; w, h = SW_PX * 2, SH_PX * 2; ppm = w / (2 * SCR_W)
    im = Image.new("RGB", (w, h), (13, 17, 32)); dr = ImageDraw.Draw(im)
    dr.text((int(0.045 * w), int(0.07 * h)), "BEYOND THE SCREEN", fill=(150, 160, 190),
            font=font_for(int(0.07 * h))[0])
    x = open_x(t); r = R_BALL * ppm; cx, cy, ang = (x - (TX - SCR_W)) * ppm, h - r - 0.004 * ppm, (x - XS0) / R_BALL
    if cx - r < w:
        dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(243, 84, 22))
        dr.ellipse([cx - 0.62 * r, cy - 0.74 * r, cx - 0.12 * r, cy - 0.36 * r], fill=(255, 140, 84))
        c, s_ = np.cos(ang), np.sin(ang)
        P = lambda px, py: (cx + (px * c - py * s_) * r, cy + (px * s_ + py * c) * r)
        blink = 1 - 0.85 * np.sin(np.pi * np.clip((t - T_BLINK) / 0.35, 0, 1)) ** 2      # 眨一下眼
        lw = int(2 * FACE_HW * r)
        def line(pts):
            dr.line(pts, fill=(255, 236, 222), width=lw, joint="curve")
            for q in pts: dr.ellipse([q[0] - lw / 2, q[1] - lw / 2, q[0] + lw / 2, q[1] + lw / 2], fill=(255, 236, 222))
        for (ax, ay), (bx, by) in FACE: line([P(ax, -ay * (blink if ax < 0 else 1)), P(bx, -by * (blink if ax < 0 else 1))])
    _scr[key] = np.asarray(im.resize((SW_PX, SH_PX), Image.LANCZOS)).copy()
    return _scr[key]

def paint_screen(m, d, ren, cam, opt, img, scr):
    """把屏幕画面贴到这台相机看到的屏幕上：只贴在没被挡住的那些像素上。"""
    import cv2
    gid, cid = m.geom("screen").id, m.camera(cam).id
    ren.enable_segmentation_rendering(); ren.update_scene(d, camera=cam, scene_option=opt); seg = ren.render().copy()
    ren.disable_segmentation_rendering()
    mask = (seg[..., 0] == gid) & (seg[..., 1] == int(mujoco.mjtObj.mjOBJ_GEOM))
    if not mask.any(): return img
    p, C = d.cam_xpos[cid], d.cam_xmat[cid].reshape(3, 3); f = (H / 2) / np.tan(np.radians(m.cam_fovy[cid]) / 2); quad = []
    for q in SCR_CORNERS:
        v = C.T @ (q - p)
        if v[2] > -1e-3: return img
        quad.append([W / 2 + v[0] / -v[2] * f, H / 2 - v[1] / -v[2] * f])
    M = cv2.getPerspectiveTransform(np.float32([[0, 0], [SW_PX, 0], [SW_PX, SH_PX], [0, SH_PX]]), np.float32(quad))
    warped = cv2.warpPerspective(scr, M, (W, H), flags=cv2.INTER_AREA)
    out = img.copy(); out[mask] = warped[mask]; return out

def film_text(frame, text, y, size, color=(40, 40, 44), shadow=None, full=None):
    """full：整句话。给了的话按整句居中，只写前面这一截（一句话分两下出来时位置不跳）。"""
    from PIL import Image, ImageDraw
    font, has_cjk = font_for(size)
    if not has_cjk:
        translations = {
            "48H，和真实世界碰一碰": "48H  |  BEYOND THE SCREEN",
            "这条片子，": "This film",
            "这条片子，没有摄影师": "This film had no camera operator",
        }
        text = translations[text]
        full = translations[full] if full else None
    im = Image.fromarray(frame); dr = ImageDraw.Draw(im); l, t, r, b = font.getbbox(full or text); x = (frame.shape[1] - (r - l)) // 2 - l
    if shadow: dr.text((x + 2, y + 2), text, fill=shadow, font=font)
    dr.text((x, y), text, fill=color, font=font)
    return np.asarray(im).copy()

def prep(m):
    """真机 P7 是哑光黑；原来那面整的左墙藏掉（换成带口子的）；返回两只臂各有哪些零件、灯箱里会碍事的几样。"""
    AG, BG, FIX = [], [], {}
    for i in range(m.ngeom):
        nm, p = m.geom(i).name, m.geom_pos[i]
        if nm.startswith(("a_vis", "b_vis")): m.geom_matid[i] = -1; m.geom_rgba[i] = [0.13, 0.13, 0.14, 1]
        bn = m.body(m.geom_bodyid[i]).name
        if bn.startswith(("a_", "camera")): AG.append(i)
        if bn.startswith(("b_", "g_")): BG.append(i)
        if m.geom_bodyid[i] == 0 and m.geom_type[i] == BX:
            if nm == "" and abs(p[0]) > 0.2: m.geom_group[i] = 3          # 原来的左墙（换成带口子的）和右墙留的那一条（整面拿掉）
            elif nm == "": FIX["顶" if p[2] > S.BOX - 0.01 else "棚底"] = i
            elif nm == "board": FIX["白板"] = i
            elif nm == "wall_back": FIX["后墙"] = i
            elif nm == "lw_top": FIX["左墙"] = i
    return AG, BG, FIX

def measure_grip(m, d, B, poses):
    """夹这颗球要几档、指垫正中在夹持点坐标里的哪儿（按模型里的指垫量）。"""
    global GEAR_HOLD, OFF
    def pads(g):
        F.set_gap(m, d, poses, g); mujoco.mj_forward(m, d)
        R, p0 = d.site_xmat[B.sid].reshape(3, 3), d.site_xpos[B.sid]; w = []
        for i in range(m.ngeom):
            if m.geom_type[i] == mujoco.mjtGeom.mjGEOM_MESH and "tactile" in m.mesh(m.geom_dataid[i]).name:
                mid = m.geom_dataid[i]; v = m.mesh_vert[m.mesh_vertadr[mid]: m.mesh_vertadr[mid] + m.mesh_vertnum[mid]]
                w.append((d.geom_xpos[i] + v @ d.geom_xmat[i].reshape(3, 3).T - p0) @ R)
        w = np.vstack(w); return float(np.abs(w[:, 1]).min()), float((w[:, 0].min() + w[:, 0].max()) / 2)
    lo, hi = 0.0, 8.0
    for _ in range(30):
        mid = (lo + hi) / 2
        if pads(mid)[0] > R_BALL: lo = mid
        else: hi = mid
    GEAR_HOLD = (lo + hi) / 2; OFF = np.array([pads(GEAR_HOLD)[1], 0, 0])
    return 2 * pads(0.0)[0]

def scan():
    poses = json.loads((S.HERE / "models" / "g2p_poses.json").read_text())
    rng = np.random.default_rng(5)
    m = S.build("free", np.array([0.64, 0.0, 0.0]), add_prop=props); d = mujoco.MjData(m)
    A, B, bid = S.Arm(m, d, "a_", "a_cam"), S.Arm(m, d, "b_", "b_grip"), m.body("b_base_link").id
    AG, BG, FIX = prep(m); wide = measure_grip(m, d, B, poses)
    print(f"夹这颗球：{GEAR_HOLD:.2f} 档，指垫正中在夹持点前 {OFF[0] * 100:.1f} cm；夹爪最开 {wide * 100:.1f} cm", flush=True)
    tt = np.arange(T3 - 0.5, T7, 4 / FPS)
    print("夹爪臂把第 2–5 镜走一遍（每 4 帧取一帧）；相机臂只试正脸和碰一碰两个位置")
    for base in BASES:
        m.body_pos[bid] = [base[0], base[1], 0.0]
        for tau in TAUS:
            for psi in PSIS:
                for pf in PFS:
                    setup(tau, 1, psi, pf)
                    ea = max(A.solve_best(np.array(k["cam"]), S.look_frame(np.array(k["cam"]), np.array(k["look"])), rng, 6)[1] for k in (path(T5 + 1), path(T_HIT)))
                    _, grip, ex = S.targets(path, tt); q, e = F.track_best(B, grip, 3)
                    v = np.degrees(np.abs(np.diff(q, axis=0)).max()) * FPS / 4; bad = tt[e > 1.0]; near = {k: 9.0 for k in ("白板", "后墙", "顶")}
                    if not len(bad):
                        for i in range(0, len(tt), 2):
                            d.qpos[B.qadr] = q[i]; F.set_gap(m, d, poses, ex[i]["gap"]); mujoco.mj_forward(m, d)
                            for k in near: near[k] = min(near[k], F.arms_gap(m, d, [FIX[k]], BG))
                    print(f"   底座 {base} 歪 {tau:.0f}° 相机朝 {psi:.0f}° 正脸 {pf}: 相机臂误差 {ea:.1f}；夹爪臂误差 {e.max():.1f}，离限位 {B.margin(q):.0f}°，最快 {v:.0f}°/s"
                          + (f"，够不着 {bad.min():.1f}–{bad.max():.1f} 秒 {len(bad)} 帧" if len(bad) else
                             "，离 " + "、".join(f"{k} {x * 100:.0f} cm" for k, x in near.items()) + ("  ← 行" if ea <= 1 and min(near.values()) > 0.01 else "")), flush=True)

BASES, TAUS, PSIS = ((0.64, 0.0), (0.58, 0.02)), (25.0,), (55.0, 70.0, 85.0)
PFS = ((0.06, 0.0, 0.20), (0.10, -0.02, 0.20), (0.12, 0.02, 0.21), (0.14, -0.06, 0.20))

def export_tables(out, m, ts, qa, qb, extras):
    """从和渲染相同的计算结果导表。用带 BOM 的 UTF-8，方便直接用 Excel 打开。"""
    with (out / "关节角_v5.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow([
            "frame", "time_s",
            *(f"a_joint{i}_rad" for i in range(1, 8)),
            *(f"b_joint{i}_rad" for i in range(1, 8)),
            "gripper_gear", "ball_held",
        ])
        for i, (t, a, b, extra) in enumerate(zip(ts, qa, qb, extras, strict=True)):
            writer.writerow([i, float(t), *map(float, a), *map(float, b),
                             float(extra["gap"]), int(extra["held"])])

    board = m.geom("board")
    fixtures = [
        ("相机臂底座", m.body("a_base_link").pos, np.pi / 2, ("", "", ""), "模型底座原点"),
        ("夹爪臂底座", m.body("b_base_link").pos, np.pi, ("", "", ""), "模型底座原点"),
        ("灯箱", (0, 0, 0), 0, (S.BOX, S.BOX, S.BOX), "灯箱底面中心投影；开口朝 −Y，右墙拆掉，左墙有进球口"),
        ("球停点", NEST, "", (2 * R_BALL,) * 3, "球停住时的球心；棚底上表面 z = 0.006 m"),
        ("白板", board.pos, np.arctan2(-DIR[0], DIR[1]), 2 * board.size,
         "白板中心；yaw 是板宽方向绕 +Z 的转角，白面朝相机"),
    ]
    with (out / "摆位_v5.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["物件", "x_m", "y_m", "z_m", "yaw_rad", "宽_m", "深或厚_m", "高_m", "备注"])
        for name, position, yaw, size, note in fixtures:
            values = [*position, yaw, *size]
            writer.writerow([name, *[round(float(v), 9) if v != "" else "" for v in values], note])
    print(f"写好 关节角_v5.csv（{len(ts)} 帧）和摆位_v5.csv", flush=True)


def main(out, mode, still_times):
    if mode == "scan":
        scan()
        return
    if mode in ("film", "clean") and shutil.which("ffmpeg") is None:
        raise SystemExit("找不到 ffmpeg。请先安装 FFmpeg，确认 ffmpeg -version 能运行。")
    out.mkdir(parents=True, exist_ok=True)
    poses = json.loads((S.HERE / "models" / "g2p_poses.json").read_text())
    m = S.build("free", np.array([*B_BASES[0], 0.0]), add_prop=props); d = mujoco.MjData(m)
    A, B = S.Arm(m, d, "a_", "a_cam"), S.Arm(m, d, "b_", "b_grip")
    AG, BG, FIX = prep(m); wide = measure_grip(m, d, B, poses)
    bid, pov, ballb = m.body("b_base_link").id, m.camera("pov").id, m.body("ball").id
    ts = np.arange(0, TEND, 1 / FPS)
    cam, grip, ex = S.targets(path, ts)
    bx = np.array([k["ball"][0] if t >= T1 else -9 for k, t in zip(ex, ts)]); t_in, t_stop = ts[np.argmax(bx > X_RE)], ts[np.argmax(bx >= XN - 1e-3)]
    print(f"开头：第 {T_GO:.1f} 秒开始滚，第 {T_EDGE:.2f} 秒到屏幕右边缘（每秒 {V_OPEN * 100:.0f} cm），切走时在屏幕右边 {(open_x(T1) - X_EDGE) * 100:.0f} cm、每秒 {(V_OPEN - DEC_OPEN * (T1 - T_EDGE)) * 100:.0f} cm")
    print(f"球：进棚时每秒 {V_IN * 100:.0f} cm，第 {t_in:.2f} 秒进棚（第 {T1:.2f} 秒切过来），第 {t_stop:.2f} 秒停住，棚里滚了 {(XN - X_RE) * 100:.0f} cm（{(XN - X_RE) / (2 * np.pi * R_BALL):.1f} 圈）", flush=True)
    print(f"夹这颗球：{GEAR_HOLD:.2f} 档，指垫正中在夹持点前 {OFF[0] * 100:.1f} cm；夹爪最开 {wide * 100:.1f} cm")
    print(f"夹的时候夹爪歪 {TAU:.0f}°；翻面一共转 {np.degrees(np.linalg.norm(rotvec(R_F @ R_G.T))):.0f}°；正脸时球心 {np.round(P_F, 3)}，相机 {np.round(C5, 3)}，相机朝 {PSI:.0f}°", flush=True)

    qa, ea = F.track_best(A, cam, 1)
    best = None
    for bs in B_BASES:
        m.body_pos[bid] = [bs[0], bs[1], 0.0]
        q, e = F.track_best(B, grip, 2)
        k2 = (float(e.max()) > 1.0, -B.margin(q) if e.max() <= 1.0 else float(e.max()))
        if best is None or k2 < best[0]: best = (k2, bs, q, e)
    _, base, qb, eb = best
    m.body_pos[bid] = [base[0], base[1], 0.0]
    print("A 臂（相机）"); ok = F.report("②–⑤ 一镜到底", A, qa, ea, ts)
    print(f"B 臂（夹爪），底座 {base}"); ok &= F.report("全程", B, qb, eb, ts)
    edges = [c[0] for c in CAPS[FILM[0]:FILM[1] + 1]]
    for nm, arm, qs in (("A", A, qa), ("B", B, qb)):     # 每一镜里关节最快多少、离限位最近多少
        v = np.degrees(np.abs(np.diff(qs, axis=0)).max(axis=1)) * FPS; s1, s2 = f"   {nm} 臂各镜关节最快（度/秒）：", f"   {nm} 臂各镜离限位最近（度）："
        for (t0, cap), t1 in zip(CAPS[FILM[0]:FILM[1]], edges[1:]):
            s1 += f"{cap[0]} {v[int(t0 * FPS): int(t1 * FPS) - 1].max():.0f}  "; s2 += f"{cap[0]} {arm.margin(qs[int(t0 * FPS): int(t1 * FPS)]):.0f}  "
        print(s1); print(s2, flush=True)

    def pose(i):
        d.qpos[A.qadr], d.qpos[B.qadr] = qa[i], qb[i]
        F.set_gap(m, d, poses, ex[i]["gap"]); place_ball(m, d, B, ex[i]); m.cam_fovy[pov] = ex[i]["fovy"]
        mujoco.mj_forward(m, d)
    cidA = m.site("a_cam").id
    if mode in ("check", "stills"):
        ab, near, dist = 9.0, {k: 9.0 for k in FIX}, 9.0; neara = {k: 9.0 for k in ("棚底", "左墙")}
        for i in range(0, len(ts), 2):
            pose(i)
            ab = min(ab, F.arms_gap(m, d, AG, BG))
            for k, g in FIX.items(): near[k] = min(near[k], F.arms_gap(m, d, [g], BG))
            for k in neara: neara[k] = min(neara[k], F.arms_gap(m, d, [FIX[k]], AG))
            if T1 + 1.0 < ts[i] < T_PUSH: dist = min(dist, float(np.linalg.norm(d.site_xpos[cidA] - d.xpos[ballb])))
        print(f"   两只臂最近 {ab * 100:.0f} cm；镜头离小球最近 {dist * 100:.0f} cm（第 2–4 镜，最近对焦 37）", flush=True)
        print("   夹爪臂离：" + "，".join(f"{k} {v * 100:.1f} cm" for k, v in near.items()))
        print("   相机臂离：" + "，".join(f"{k} {v * 100:.1f} cm" for k, v in neara.items()), flush=True)
    pose(int(T_HIT * FPS)); print(f"   碰一碰那一下：镜头离球心 {np.linalg.norm(d.site_xpos[cidA] - d.xpos[ballb]) * 100:.0f} cm")
    pose(int((T5 + 0.5) * FPS)); print(f"   正脸时：球心离右边棚口 {(h_ - d.xpos[ballb][0]) * 100:.0f} cm、离前面棚口 {(d.xpos[ballb][1] + h_) * 100:.0f} cm（正数是在棚子里面）")
    if not ok:
        print("!! 有够不着的地方")
    if mode == "check":
        return
    if not ok and mode != "stills":
        raise SystemExit("有姿态超出白模的求解误差阈值，未导出。")

    if mode == "export":
        export_tables(out, m, ts, qa, qb, ex)
        return

    from PIL import Image
    ren = mujoco.Renderer(m, H, W)
    o_over, o_all = mujoco.MjvOption(), mujoco.MjvOption()
    o_over.sitegroup[:] = 0; o_all.sitegroup[:] = 0; o_over.geomgroup[1] = 0      # 旁观不画左墙和顶
    def view(cam, opt, scr=None):
        ren.update_scene(d, camera=cam, scene_option=opt); img = ren.render().copy()
        if scr is not None: img = paint_screen(m, d, ren, cam, opt, img, scr)
        return paint_face(m, d, ren, cam, opt, img)
    card = None
    def shot(i):
        nonlocal card
        pose(i); t = ts[i]
        if t < T1:
            scr = screen_img(t); left, right = view("desk_over", o_all, scr), view("desk", o_all, scr)
        else: left = view("over", o_over)
        if t < T1: pass
        elif t < T7:
            right = view("pov", o_all); wh = ex[i]["white"]
            if wh > 0: right = (right * (1 - wh) + 255 * wh).astype(np.uint8)
        elif t < T8:
            if card is None:
                card = np.full((H, W, 3), 255, np.uint8)
                if mode != "clean": card = film_text(card, "48H，和真实世界碰一碰", H // 2 - 40, 58)
            right = card.copy()
        else:
            right = view("phone", o_all)
            if mode != "clean" and t >= T_CAP1:
                right = film_text(right, "这条片子，没有摄影师" if t >= T_CAP2 else "这条片子，", H - 96, 44, color=(255, 255, 255), shadow=(30, 30, 30), full="这条片子，没有摄影师")
        if mode != "clean":
            cap = [c for t0, c in CAPS if t >= t0][-1]
            stamp(right, cap, 14, H - 58 if t < T8 else 58)
            stamp(left, "旁观", 14, 12)
            if t < MUSIC_END:
                nb = int((max(orig(t), BAR0) - BAR0) / (BAR / 4)); stamp(left, f"音乐：原曲第 {nb // 4 + 1} 小节 第 {nb % 4 + 1} 拍", 14, H - 58)
        watermark(right, 14, 12)
        return left, right
    def sheet(times, name, cols=3):
        rows = []
        for t in times:
            l, r = shot(int(round(t * FPS))); f = np.hstack([l, r]); f[:, W - 2:W + 2] = 255
            rows.append(f[::2, ::2])
        while len(rows) % cols: rows.append(np.full_like(rows[0], 255))
        Image.fromarray(np.vstack([np.hstack(rows[k:k + cols]) for k in range(0, len(rows), cols)])).save(out / name); print("写好", name, flush=True)
    KEYS = [0.05, 0.28, 0.9, T_EDGE + 0.05, 1.75, T1 + 0.3, T1 + 1.2, T3 + 0.1, T4 + 0.6, T_LIFT + 0.7, T_LIFT + 1.4, T_LIFT + 2.1,
            T5 + 0.6, T_PUSH + 1.1, T_HIT - 0.1, T7 + 0.8, T8 + 0.4, T_CAP2 + 0.5]
    try:
        if mode == "stills":
            if still_times:
                for t in still_times:
                    l, r = shot(int(round(t * FPS))); f = np.hstack([l, r]); f[:, W - 2:W + 2] = 255
                    Image.fromarray(f).save(out / f"试看{VER}_{t:05.2f}秒.png"); print("写好", f"试看{VER}_{t:05.2f}秒.png")
            else:
                sheet(KEYS[:9], f"试看{VER}_前九帧.png", 3); sheet(KEYS[9:], f"试看{VER}_后九帧.png", 3)
            return
        def encode(size, name, music=True):
            # 音乐后面补静音，跟着画面一起收尾。
            audio = ["-i", str(MUSIC), "-map", "0:v", "-map", "1:a", "-c:a", "aac",
                     "-b:a", "192k", "-af", "apad", "-shortest"] if music else []
            return subprocess.Popen(
                ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                 "-s", size, "-r", str(FPS), "-i", "-", *audio, "-c:v", "libx264",
                 "-crf", "19", "-pix_fmt", "yuv420p", str(out / name)],
                stdin=subprocess.PIPE,
            )

        with ExitStack() as encoders:
            if mode == "clean":
                plain = encoders.enter_context(encode(f"{W}x{H}", f"白模{VER}_成片画面.mp4", False))
                streams = (plain,)
            else:
                both = encoders.enter_context(encode(f"{2 * W}x{H}", f"白模{VER}_带音乐_旁观加成片画面.mp4"))
                pov_only = encoders.enter_context(encode(f"{W}x{H}", f"白模{VER}_带音乐_只看成片画面.mp4"))
                streams = (both, pov_only)
            try:
                for i in range(len(ts)):
                    left, right = shot(i)
                    if mode == "clean":
                        plain.stdin.write(right.tobytes())
                    else:
                        frame = np.hstack([left, right])
                        frame[:, W - 2:W + 2] = 255
                        both.stdin.write(frame.tobytes())
                        pov_only.stdin.write(right.tobytes())
                for encoder in streams:
                    encoder.stdin.close()
                for encoder in streams:
                    if encoder.wait(timeout=120):
                        raise SystemExit(f"FFmpeg 编码失败（退出码 {encoder.returncode}）。")
            finally:
                for encoder in streams:
                    if encoder.poll() is None:
                        encoder.kill()
        if mode == "clean":
            print(f"写好 白模{VER}_成片画面.mp4", flush=True)
            return
        sheet(KEYS, f"白模{VER}_十八帧.png", 3)
        print(f"写好 全片：{len(ts) / FPS:.1f} 秒，{len(ts)} 帧", flush=True)
    finally:
        ren.close()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="小球广告 v5 白模（只算模拟姿态）")
    parser.add_argument("out", type=Path, help="输出文件夹")
    parser.add_argument("mode", nargs="?", default="film",
                        choices=("film", "export", "check", "stills", "clean", "scan"))
    parser.add_argument("still_times", nargs="*", type=float, help="可选截图时间（秒）")
    args = parser.parse_args()
    if args.still_times and (args.mode != "stills" or any(
        not 0 <= round(t * FPS) < round(TEND * FPS) for t in args.still_times
    )):
        parser.error("截图时间只用于 stills，且必须落在片中（0 至 15.2667 秒）。")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        main(args.out, args.mode, args.still_times)
