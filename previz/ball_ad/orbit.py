"""环绕镜（鹿鹿剧本里「举起可乐」那一镜）：一个不切的长镜头，两只臂一起动，最后落到瓶盖上。
A 臂（相机）：从右下往左上绕着瓶子走弧线，再升到瓶子上方。
B 臂（夹爪）：把瓶子举起来，朝相反方向转瓶子，最后像手腕一样把瓶口歪向镜头，再把瓶盖上的记号转正。
只算姿态不跑物理，没做碰撞检查。沿用昨晚 分镜动画_2026-12-05/shot.py 的场景和模型。
用法：python orbit.py <输出文件夹>     左半幅旁观，右半幅是相机画面。"""
import subprocess, sys, warnings
from pathlib import Path
import numpy as np, mujoco

import shot as S
from render_support import stamp

W, H, FPS = S.W, S.H, S.FPS
B_BASES = [(0.64, -0.05), (0.58, -0.05)]   # B 臂底座的几个候选位置（灯箱右边），挑一个全程够得着、离限位最远的
R_CAM = 0.42                                       # 相机离瓶子 42 cm（最近对焦 37 cm）
T_LIFT, T_ORBIT, T_RISE, T_TURN, T_END = 1.1, 4.3, 6.3, 7.5, 8.0
PHI0, PHI1 = 28.0, -15.0                           # 相机绕瓶子的方位角：右 28° → 左 15°（再多就够不着）
YAW0, YAW1 = -20.0, 20.0                           # 瓶子自己转的角度：和相机反着转（往正方向超过 20° 夹爪臂够不着；往负方向再多，夹爪臂会挡到相机前面）
TWIST = -25.0                                      # 记号一开始歪多少度（往这个方向拧夹爪臂才够得着，反方向不行）

_add = S.add_bottle
def add_bottle(parent, pos, R):                    # 给瓶盖顶面加一个白色「T」形记号，转正以后 T 是正的
    b = _add(parent, pos, R)
    BX, z = mujoco.mjtGeom.mjGEOM_BOX, 0.2003
    b.add_geom(name="cap_mark1", type=BX, size=[0.0055, 0.0016, 0.0004], pos=[0.0005, 0, z], rgba=[1, 1, 1, 1])
    b.add_geom(name="cap_mark2", type=BX, size=[0.0016, 0.0062, 0.0004], pos=[-0.0062, 0, z], rgba=[1, 1, 1, 1])
    return b

def lerp(a, b, s): return a + (b - a) * s

def path(t):
    lift = S.smooth(t / T_LIFT)
    orb = S.smooth((t - 0.6) / (T_ORBIT - 0.6))
    rise = S.smooth((t - T_ORBIT + 0.3) / (T_RISE - T_ORBIT + 0.3))
    turn = S.smooth((t - T_RISE) / (T_TURN - T_RISE))
    gz = lerp(S.FLOOR + 0.16, 0.27, lift)                         # 夹着瓶颈的高度
    grip = np.array([0.0, 0.0, gz])
    phi = np.radians(lerp(lerp(PHI0, PHI1, orb), 0.0, rise))      # 相机方位角
    cz = lerp(lerp(0.09, 0.27, orb), 0.44, rise)                  # 相机高度
    yaw = lerp(lerp(YAW0, YAW1, orb), 0.0, rise)
    cap_up = grip + [0, 0, 0.034]
    cam = np.array([R_CAM * np.sin(phi), -R_CAM * np.cos(phi), cz])
    # 瓶口歪向镜头：瓶子的轴线对准相机
    v = cam - grip; elev = np.degrees(np.arctan2(v[2], np.hypot(v[0], v[1])))
    roll = (90.0 - elev) * rise
    twist = TWIST * rise * (1 - turn)
    gR = S.rot("z", yaw) @ S.rot("x", roll) @ S.rot("z", twist)
    cap = grip + gR[:, 2] * 0.034
    look = lerp(grip + [0, 0, -0.06], cap, rise)                  # 先看瓶身，后看瓶盖
    push = 0.05 * turn                                            # 最后往前凑 5 cm，停在 37 cm
    cam = cam + (cap - cam) / np.linalg.norm(cap - cam) * push
    return dict(cam=cam, look=look, grip=grip, gR=gR, phi=np.degrees(phi), yaw=yaw, roll=roll, dist=np.linalg.norm(cap - cam))

def best_track(arm, tg, seed):
    """顺着走会卡在关节限位上，所以换着从中间某一帧起步，往前、往后各走一遍，挑误差最小、离限位最远的。"""
    rng, n, best = np.random.default_rng(seed), len(tg), None
    for a in (0, n // 4, n // 2, 3 * n // 4, n - 1):
        for k in range(6):
            q0, e0 = arm.solve(tg[a][0], tg[a][1], S.NOMINAL if k == 0 else rng.uniform(arm.lo, arm.hi))
            if e0 > 1.0: continue
            qs, errs = [None] * n, np.zeros(n); qs[a] = q0; errs[a] = e0
            for rng_i in (range(a + 1, n), range(a - 1, -1, -1)):
                q = q0
                for i in rng_i:
                    q, errs[i] = arm.solve(tg[i][0], tg[i][1], q); qs[i] = q
            qs = np.array(qs); e = float(errs.max())
            key = (e > 1.0, -arm.margin(qs) if e <= 1.0 else e)
            if best is None or key < best[0]: best = (key, qs, e, errs)
    return best[1], best[2], best[3]


def main(OUT):
    OUT.mkdir(parents=True, exist_ok=True)
    import json
    poses = json.loads((S.HERE / "models" / "g2p_poses.json").read_text())
    m = S.build("bottle_side", np.array([*B_BASES[0], 0.0]), add_prop=add_bottle); d = mujoco.MjData(m)
    A, B = S.Arm(m, d, "a_", "a_cam"), S.Arm(m, d, "b_", "b_grip")
    S.set_gripper(m, d, poses, 8)
    for i in range(m.ngeom):                           # 真机 P7 是哑光黑，把两只臂涂黑（模型自带的是白色）
        n = m.geom(i).name
        if n.startswith(("a_vis", "b_vis")):
            m.geom_matid[i] = -1; m.geom_rgba[i] = [0.13, 0.13, 0.14, 1]
    ts = np.arange(0, T_END, 1 / FPS)
    cam, grip, extra = S.targets(path, ts)
    qa, ea, _ = best_track(A, cam, 1)
    bid, best = m.body("b_base_link").id, None
    for base in B_BASES:                               # 每个候选底座、换几个起始姿势各走一遍，留最好的
        m.body_pos[bid] = [base[0], base[1], 0.0]
        q, e, errs = best_track(B, grip, 2)
        key = (e > 1.0, -B.margin(q) if e <= 1.0 else e)
        bad = ts[errs > 1.0]
        print(f"   B 底座 {base}：最差误差 {e:.2f}，离限位最近 {B.margin(q):.0f}°" + (f"，够不着的时段 {bad.min():.1f}–{bad.max():.1f} 秒" if len(bad) else ""), flush=True)
        if best is None or key < best[0]: best = (key, base, q, e)
    _, base, qb, eb = best
    m.body_pos[bid] = [base[0], base[1], 0.0]
    print(f"B 臂底座选 {base}")
    print(f"A 臂（相机）：最差误差 {ea:.2f}，离限位最近 {A.margin(qa):.0f}°；各关节走了（度）", np.round(np.degrees(np.ptp(qa, axis=0))).astype(int))
    print(f"B 臂（夹爪）：最差误差 {eb:.2f}，离限位最近 {B.margin(qb):.0f}°；各关节走了（度）", np.round(np.degrees(np.ptp(qb, axis=0))).astype(int))
    print("（误差单位：毫米或度，取大的；小于 1 算够得着）")
    va = np.degrees(np.abs(np.diff(qa, axis=0)).max(axis=0)) * FPS; vb = np.degrees(np.abs(np.diff(qb, axis=0)).max(axis=0)) * FPS
    print("A 臂各关节最快（度/秒）", np.round(va).astype(int), " B 臂", np.round(vb).astype(int))
    print(f"相机实际绕了 {PHI0 - PHI1:.0f}°，瓶子反着转了 {YAW1 - YAW0:.0f}°，合起来看着像绕了 {PHI0 - PHI1 + YAW1 - YAW0:.0f}°；"
          f"最后相机离瓶盖 {extra[-1]['dist']*100:.0f} cm，瓶子歪了 {extra[-1]['roll']:.0f}°", flush=True)
    if max(ea, eb) > 1.0:
        print("!! 有够不着的地方，先不出片"); return
    ren = mujoco.Renderer(m, H, W)
    o1, o2 = mujoco.MjvOption(), mujoco.MjvOption(); o1.geomgroup[1] = 0; o1.sitegroup[:] = 0; o2.sitegroup[:] = 0
    out = OUT / "环绕镜_旁观加相机画面.mp4"
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{2*W}x{H}",
                           "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "19",
                           "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    stills, pick = [], [int(x * FPS) for x in (0.2, 2.4, 4.3, 5.4, 6.3, 7.8)]
    try:
        for i in range(len(ts)):
            d.qpos[A.qadr], d.qpos[B.qadr] = qa[i], qb[i]
            mujoco.mj_forward(m, d)
            ren.update_scene(d, camera="overview", scene_option=o1); left = ren.render().copy()
            ren.update_scene(d, camera="pov", scene_option=o2); right = ren.render().copy()
            frame = np.hstack([left, right]); frame[:, W - 2:W + 2] = 255
            if i in pick:
                stills.append(frame[::2, ::2].copy())
            stamp(frame, "旁观", 16, 14)
            stamp(frame, "白模，不是实拍", W + 16, 14)
            ff.stdin.write(frame.tobytes())
    finally:
        ff.stdin.close(); ff.wait(timeout=120); ren.close()
    from PIL import Image
    Image.fromarray(np.vstack(stills)).save(OUT / "环绕镜_六帧.png")
    print("写好", out.name, len(ts), "帧")

if __name__ == "__main__":
    with warnings.catch_warnings():
        warnings.simplefilter("ignore"); main(Path(sys.argv[1]))
