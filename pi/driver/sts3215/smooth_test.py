"""Bench: how smooth is slow turning in each control method? Runs on the board, servo free to turn.

    python -m pi.driver.sts3215.smooth_test [raw speed | method:raw speed ...]   (default 45 90 = slider 30% 60%)

For each speed, about 4 s each of:
  wheel   – velocity mode (mode 1), one WriteSpec: what the console slider does now
  profile – position mode (mode 0), one WritePosEx far ahead at that speed: the servo's own profile
  stream  – position mode, the board writes position = start + v·t every 10 ms, speed 0 (max)
Samples ReadPosSpeed as fast as the bus allows and prints, per run: mean speed, the RMS and largest
deviation from a straight line (deg), and the share of 50 ms windows without movement (a stall).
Position runs stay inside one turn (they go the other way when near the end of the turn). Always ends
with speed 0, torque off, mode 0 and the original EEPROM lock.
"""
import math
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor/FTServo_Python"))
from scservo_sdk import PortHandler  # noqa: E402
from scservo_sdk.sms_sts import sms_sts  # noqa: E402

from pi.driver.sts3215.velocity import PORT  # noqa: E402

SECONDS = 4.0
DEG = 360 / 4096


class Bench:
    def __init__(self):
        self.port = PortHandler(PORT)
        self.sdk = sms_sts(self.port)

    def ok(self, result):
        *values, comm, error = result
        if comm or error:
            raise RuntimeError(f"舵机通信失败：{comm} / {error}")
        return values[0] if len(values) == 1 else values

    def w1(self, address, value):
        self.ok(self.sdk.write1ByteTxRx(1, address, value))

    def r1(self, address):
        return self.ok(self.sdk.read1ByteTxRx(1, address))

    def open(self):
        self.port.setBaudRate(1000000)
        self.port.ser.exclusive = True
        if self.ok(self.sdk.ping(1)) != 777:
            raise RuntimeError("不是已验证的 STS3215")
        if self.r1(33) != 0 or self.r1(40) != 0:
            raise RuntimeError("请先停止其他舵机程序（转盘网页），恢复位置模式并卸力")
        self.lock = self.r1(55)
        self.w1(55, 0)

    def mode(self, m):
        self.w1(40, 0)
        self.w1(33, m)
        if self.r1(33) != m:
            raise RuntimeError(f"切不到模式 {m}")

    def pos(self):
        p, s = self.ok(self.sdk.ReadPosSpeed(1))
        return p, s

    def sample(self, seconds, each=None):
        out = []
        t0 = time.monotonic()
        while (t := time.monotonic() - t0) < seconds:
            if each:
                each(t)
            p, s = self.pos()
            out.append((t, p, s))
        return np.array(out, dtype=float)

    def stop(self):
        for f in (lambda: self.ok(self.sdk.WriteSpec(1, 0, 5)), lambda: self.w1(40, 0), lambda: self.w1(33, 0)):
            try:
                f()
            except Exception as e:
                print("停止时出错：", e)
        time.sleep(0.5)

    def close(self):
        try:
            self.stop()
            self.w1(55, self.lock)
        finally:
            self.port.closePort()

    # ── the three methods ──
    def wheel(self, raw):
        self.mode(1)
        self.ok(self.sdk.WriteSpec(1, 0, 5))
        self.w1(40, 1)
        self.ok(self.sdk.WriteSpec(1, raw, 5))
        time.sleep(0.5)  # past the acceleration
        return self.sample(SECONDS)

    def _start(self, raw):
        self.mode(0)
        p0, _ = self.pos()
        span = abs(raw) * (SECONDS + 1.0)
        sign = 1 if p0 + span < 4000 else -1
        if sign < 0 and p0 - span < 96:
            raise RuntimeError(f"位置 {p0} 离单圈两端都太近，转一点再测")
        self.ok(self.sdk.WritePosEx(1, p0, 0, 0))  # hold where it is before torque on
        self.w1(40, 1)
        time.sleep(0.2)
        return p0, sign * abs(raw)

    def profile(self, raw):
        p0, v = self._start(raw)
        self.ok(self.sdk.WritePosEx(1, int(p0 + v * (SECONDS + 1.0)), abs(v), 0))
        time.sleep(0.5)
        return self.sample(SECONDS)

    def stream(self, raw):
        p0, v = self._start(raw)
        state = {"next": 0.0}

        def each(t):
            if t >= state["next"]:
                self.ok(self.sdk.WritePosEx(1, int(round(p0 + v * (t + 0.5))), 0, 0))
                state["next"] += 0.01

        self.sample(0.5, each)  # get up to speed
        state["next"] = 0.0
        p1 = p0 + v * 0.5

        def each2(t):
            if t >= state["next"]:
                self.ok(self.sdk.WritePosEx(1, int(round(p1 + v * t)), 0, 0))
                state["next"] += 0.01

        return self.sample(SECONDS, each2)


def report(name, raw, d):
    t, p = d[:, 0], np.unwrap(d[:, 1] * 2 * math.pi / 4096) * 4096 / (2 * math.pi)
    a, b = np.polyfit(t, p, 1)
    dev = (p - (a * t + b)) * DEG
    win = np.floor(t / 0.05)
    moved = [np.ptp(p[win == w]) > 0 for w in np.unique(win)]
    print(f"{name:8s} 原始速度 {raw:4d}  采样 {len(t) / t[-1]:6.0f} Hz  平均 {a * DEG:6.2f} °/s  "
          f"偏离直线 RMS {np.sqrt(np.mean(dev ** 2)):.3f}° 最大 {np.max(np.abs(dev)):.3f}°  "
          f"50 ms 不动 {100 * (1 - np.mean(moved)):4.1f}%", flush=True)


def main():
    # arguments: raw speeds, optionally method:speed (wheel:90) to run only that method
    runs = []
    for x in sys.argv[1:] or ["45", "90"]:
        name, _, raw = x.rpartition(":")
        runs += [(n, int(raw)) for n in ([name] if name else ["wheel", "profile", "stream"])]
    b = Bench()
    b.open()
    try:
        for name, raw in runs:
            if True:
                d = getattr(b, name)(raw)
                b.stop()
                report(name, raw, d)
    finally:
        b.close()


if __name__ == "__main__":
    main()


def multiturn(raw=400, turns=1.2):
    """Does position mode go past one turn with both angle limits at 0? Restores the limits after."""
    b = Bench()
    b.open()
    lim = None
    try:
        lim = (b.ok(b.sdk.read2ByteTxRx(1, 9)), b.ok(b.sdk.read2ByteTxRx(1, 11)))
        print("原角度限制", lim, flush=True)
        b.ok(b.sdk.write2ByteTxRx(1, 9, 0))
        b.ok(b.sdk.write2ByteTxRx(1, 11, 0))
        b.mode(0)
        p0, _ = b.pos()
        b.ok(b.sdk.WritePosEx(1, p0, 0, 0))
        b.w1(40, 1)
        time.sleep(0.2)
        target = int(p0 + turns * 4096)
        b.ok(b.sdk.WritePosEx(1, target, raw, 0))
        d = b.sample(turns * 4096 / raw + 1.5)
        raw_pos = d[:, 1]
        print(f"起点 {p0}，目标 {target}，读数范围 {raw_pos.min():.0f}–{raw_pos.max():.0f}，最后 {raw_pos[-1]:.0f}", flush=True)
        report("multi", raw, d[d[:, 0] < turns * 4096 / raw - 0.2])
    finally:
        b.stop()
        if lim:
            b.ok(b.sdk.write2ByteTxRx(1, 9, lim[0]))
            b.ok(b.sdk.write2ByteTxRx(1, 11, lim[1]))
            print("角度限制已恢复", (b.ok(b.sdk.read2ByteTxRx(1, 9)), b.ok(b.sdk.read2ByteTxRx(1, 11))), flush=True)
        b.close()


def lookahead(raw=45, seconds=4.0, ahead=0.5, rate=10):
    """Multi-turn position mode, target re-sent `rate` times a second `ahead` s in front of the
    unwrapped position: the planned turntable control. Then whether torque off/on re-bases the count."""
    b = Bench()
    b.open()
    lim = None
    try:
        lim = (b.ok(b.sdk.read2ByteTxRx(1, 9)), b.ok(b.sdk.read2ByteTxRx(1, 11)))
        b.ok(b.sdk.write2ByteTxRx(1, 9, 0))
        b.ok(b.sdk.write2ByteTxRx(1, 11, 0))
        b.mode(0)
        p0, _ = b.pos()
        b.ok(b.sdk.WritePosEx(1, p0, 0, 0))
        b.w1(40, 1)
        time.sleep(0.2)
        st = {"next": 0.0, "u": float(p0), "last": p0}

        def each(t):
            if t >= st["next"]:
                st["next"] += 1 / rate
                b.ok(b.sdk.WritePosEx(1, int(round(st["u"] + raw * ahead)), raw, 50))

        def track(d):
            pass

        out = []
        t0 = time.monotonic()
        while (t := time.monotonic() - t0) < seconds + 1.0:
            each(t)
            p, s = b.pos()
            st["u"] += ((p - st["last"] + 2048) % 4096) - 2048
            st["last"] = p
            out.append((t, p, s))
        d = np.array(out, dtype=float)
        report("ahead", raw, d[d[:, 0] > 1.0])
        # stop: target where it is now
        b.ok(b.sdk.WritePosEx(1, int(round(st["u"])), raw, 50))
        time.sleep(1.0)
        p_stop, _ = b.pos()
        print(f"展开位置 {st['u']:.0f}，读数 {p_stop}", flush=True)
        # re-base test: torque off/on, then +200 counts from the reading
        b.w1(40, 0)
        time.sleep(0.2)
        p1, _ = b.pos()
        b.ok(b.sdk.WritePosEx(1, p1, 0, 0))
        b.w1(40, 1)
        time.sleep(0.2)
        b.ok(b.sdk.WritePosEx(1, p1 + 200, 200, 50))
        time.sleep(1.5)
        p2, _ = b.pos()
        print(f"使能重来后从读数 {p1} 走 +200 → 读数 {p2}（{'按读数重新计数' if abs(((p2 - p1 + 2048) % 4096) - 2048 - 200) < 20 else '没有按读数重新计数'}）", flush=True)
    finally:
        b.stop()
        if lim:
            b.ok(b.sdk.write2ByteTxRx(1, 9, lim[0]))
            b.ok(b.sdk.write2ByteTxRx(1, 11, lim[1]))
        b.close()


def steps():
    """Step mode (mode 3): is each goal relative to where the servo is, or to the previous goal?"""
    b = Bench()
    b.open()
    unwrap = lambda a, c: ((c - a + 2048) % 4096) - 2048  # noqa: E731
    try:
        b.mode(3)
        b.w1(40, 1)
        time.sleep(0.2)
        p0, _ = b.pos()
        b.ok(b.sdk.WritePosEx(1, 200, 200, 50))
        time.sleep(1.5)
        p1, _ = b.pos()
        print(f"一次 +200：走了 {unwrap(p0, p1)}", flush=True)
        b.ok(b.sdk.WritePosEx(1, 200, 200, 50))
        time.sleep(0.1)
        b.ok(b.sdk.WritePosEx(1, 200, 200, 50))
        time.sleep(2.5)
        p2, _ = b.pos()
        print(f"0.1 s 内两次 +200：走了 {unwrap(p1, p2)}（约 200 = 相对当前位置，约 400 = 相对上一个目标）", flush=True)
        b.ok(b.sdk.WritePosEx(1, -300, 200, 50))
        time.sleep(2.0)
        p3, _ = b.pos()
        print(f"一次 -300：走了 {unwrap(p2, p3)}", flush=True)
    finally:
        b.close()


def registers():
    """Torque off, no motion: goal and present position registers, limits 4095 and 0/0, after a mode switch."""
    b = Bench()
    b.open()
    s16 = lambda v: v - 65536 if v & 0x8000 else v  # noqa: E731
    show = lambda tag: print(tag, "目标", s16(b.ok(b.sdk.read2ByteTxRx(1, 42))), "当前", s16(b.ok(b.sdk.read2ByteTxRx(1, 56))),  # noqa: E731
                             "限位", b.ok(b.sdk.read2ByteTxRx(1, 9)), b.ok(b.sdk.read2ByteTxRx(1, 11)), "相位", b.r1(18), flush=True)
    lim = (b.ok(b.sdk.read2ByteTxRx(1, 9)), b.ok(b.sdk.read2ByteTxRx(1, 11)))
    try:
        show("单圈")
        b.ok(b.sdk.write2ByteTxRx(1, 11, 0))
        show("多圈")
        b.mode(1)
        b.mode(0)
        show("切模式后")
    finally:
        b.ok(b.sdk.write2ByteTxRx(1, 9, lim[0]))
        b.ok(b.sdk.write2ByteTxRx(1, 11, lim[1]))
        show("恢复后")
        b.close()


def restart_turns(b):
    """Restart the servo's turn count (it counts goals across turns from power-up): the servo's own
    calibrate-middle (torque register 128) restarts it, then the zero offset is written back.
    Torque off, no motion. Returns the reading, which is then also the count."""
    off = b.ok(b.sdk.read2ByteTxRx(1, 31))
    before, _ = b.pos()
    b.w1(55, 0)
    try:
        b.w1(40, 128)
    finally:
        time.sleep(0.05)
        b.ok(b.sdk.write2ByteTxRx(1, 31, off))
    if b.ok(b.sdk.read2ByteTxRx(1, 31)) != off:
        raise RuntimeError("零点偏移没有写回")
    now, _ = b.pos()
    if abs(((now - before + 2048) % 4096) - 2048) > 20:
        raise RuntimeError(f"重置圈数时读数变了：{before} → {now}")
    return now


def frame_check():
    """Restart the count, then hold at the reading in multi-turn position mode: no motion expected.
    Then +300 and −300 counts by the reading."""
    b = Bench()
    b.open()
    lim = (b.ok(b.sdk.read2ByteTxRx(1, 9)), b.ok(b.sdk.read2ByteTxRx(1, 11)))
    off = b.ok(b.sdk.read2ByteTxRx(1, 31))
    try:
        p = restart_turns(b)
        print("重置圈数后读数", p, "零点偏移", b.ok(b.sdk.read2ByteTxRx(1, 31)), "（原来", off, "）", flush=True)
        b.ok(b.sdk.write2ByteTxRx(1, 9, 0))
        b.ok(b.sdk.write2ByteTxRx(1, 11, 0))
        b.mode(0)
        b.ok(b.sdk.WritePosEx(1, p, 100, 5))
        b.w1(40, 1)
        time.sleep(1.0)
        q, _ = b.pos()
        print(f"保持在 {p}：一秒后读数 {q}（应几乎不动）", flush=True)
        for d in (300, -300):
            b.ok(b.sdk.WritePosEx(1, p + d, 200, 5))
            time.sleep(2.5)
            q, _ = b.pos()
            print(f"目标 {p + d}：读数 {q}", flush=True)
    finally:
        b.stop()
        b.ok(b.sdk.write2ByteTxRx(1, 9, lim[0]))
        b.ok(b.sdk.write2ByteTxRx(1, 11, lim[1]))
        b.close()


def driver_test(seconds=4.0):
    """The console's driver (velocity.py) as the service runs it: status() every 100 ms, sampled fast."""
    from pi.driver.sts3215.velocity import TurntableDriver
    d = TurntableDriver()
    d.open()
    try:
        def run(value, secs, update=True):
            d.set_speed(value)
            out, t0, nxt = [], time.monotonic(), 0.0
            while (t := time.monotonic() - t0) < secs:
                if update and t >= nxt:
                    d.status()
                    nxt += 0.1
                p, s = d.check(d.sdk.ReadPosSpeed(1))
                out.append((t, p, s))
            return np.array(out, dtype=float)
        for v in (0.3, 0.6, -0.3):
            run(v, 0.7)
            report(f"驱动{v:+.1f}", round(v * 150), run(v, seconds))
        a = run(0.0, 1.5)
        p = np.unwrap(a[:, 1] * 2 * math.pi / 4096) * 4096 / (2 * math.pi)
        print(f"停车：滑了 {abs(p[-1] - p[0]) * DEG:.2f}°，最后速度 {a[-1, 2]:.0f}", flush=True)
        run(0.6, 1.0)
        a = run(0.6, 1.5, update=False)  # no updates: the servo must stop within LEAD by itself
        p = np.unwrap(a[:, 1] * 2 * math.pi / 4096) * 4096 / (2 * math.pi)
        still = a[:, 0][np.abs(np.gradient(p, a[:, 0])) < 5]
        print(f"不再更新：{(still[0] if len(still) else float('nan')):.2f} s 后停住（应 ≤ 0.6 s），共走 {abs(p[-1] - p[0]) * DEG:.2f}°", flush=True)
    finally:
        d.close()
        print("已关闭：模式", d.read(33) if d.port.is_open else "端口已关", flush=True)
