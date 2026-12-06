"""量一首曲子的拍子、小节和段落。只读 wav，不写文件。用法：python analyze.py xxx.wav"""
import sys, wave
import numpy as np

w = wave.open(sys.argv[1]); sr = w.getframerate(); n = w.getnframes()
x = np.frombuffer(w.readframes(n), dtype="<i2").reshape(-1, w.getnchannels()).mean(1) / 32768.0
dur = len(x) / sr
print(f"时长 {dur:.2f}s  采样 {sr}")

HOP, WIN = 480, 2048                       # 10 ms 一帧
nf = 1 + (len(x) - WIN) // HOP
idx = np.arange(WIN)[None, :] + HOP * np.arange(nf)[:, None]
S = np.abs(np.fft.rfft(x[idx] * np.hanning(WIN), axis=1))
fr = np.fft.rfftfreq(WIN, 1 / sr)
tt = (np.arange(nf) * HOP + WIN / 2) / sr
L = np.log1p(50 * S)


def flux(lo, hi):
    b = (fr >= lo) & (fr < hi)
    d = np.diff(L[:, b], axis=0)
    return np.r_[0, np.maximum(d, 0).sum(1)]


f_all, f_low, f_hi = flux(30, 12000), flux(30, 160), flux(2000, 12000)
rms = np.sqrt((x[idx] ** 2).mean(1))


def band(lo, hi):
    b = (fr >= lo) & (fr < hi)
    return np.sqrt((S[:, b] ** 2).sum(1))


# ---- 速度：对整条 onset 曲线做梳状打分 ----
on = f_all / (f_all.max() + 1e-9)
best = []
for bpm in np.arange(121.0, 123.0, 0.01):
    per = 60 / bpm
    sc_best, ph_best = -1, 0
    for ph in np.arange(0, per, 0.01):
        bt = np.arange(ph, dur - 0.05, per)
        k = np.clip(np.round((bt - WIN / 2 / sr) * sr / HOP).astype(int), 0, nf - 1)
        # 取拍点前后 ±20 ms 里最大的
        sc = np.mean([on[np.clip(k + o, 0, nf - 1)] for o in (-2, -1, 0, 1, 2)], axis=0).mean()
        if sc > sc_best:
            sc_best, ph_best = sc, ph
    best.append((sc_best, bpm, ph_best))
best.sort(reverse=True)
print("速度候选（分数、BPM、第一拍位置）：")
seen = []
for sc, bpm, ph in best:
    if all(abs(bpm - b) > 1.5 for b in seen):
        seen.append(bpm); print(f"  {sc:.4f}  {bpm:7.2f}  {ph:.2f}s")
    if len(seen) >= 6:
        break

# ---- 每 0.5 秒的响度和高低频 ----
print("\n每 0.5 秒：响度 / 低频 / 中频 / 高频（相对值）")
lo, mid, hi = band(30, 160), band(160, 2000), band(2000, 12000)
for a in np.arange(0, dur, 0.5):
    m = (tt >= a) & (tt < a + 0.5)
    if not m.any():
        continue
    r = rms[m].mean()
    print(f"  {a:5.1f}  rms {r:.3f} {'#' * int(r * 120):<28s} lo {lo[m].mean():6.1f} mid {mid[m].mean():6.1f} hi {hi[m].mean():6.1f}")

# ---- 最响的起音 ----
print("\n最强的 25 个起音（时间、强度、低频占比）：")
pk = [i for i in range(2, nf - 2) if f_all[i] == f_all[max(0, i - 6):i + 7].max() and f_all[i] > 0]
pk.sort(key=lambda i: -f_all[i])
for i in sorted(pk[:25]):
    print(f"  {tt[i]:6.2f}s  {f_all[i] / f_all.max():.2f}  low {f_low[i] / (f_all[i] + 1e-9):.2f}  hi {f_hi[i] / (f_all[i] + 1e-9):.2f}")

# ---- 低频（底鼓）起音 ----
print("\n低频起音（底鼓/贝斯）：")
pk = [i for i in range(2, nf - 2) if f_low[i] == f_low[max(0, i - 8):i + 9].max() and f_low[i] > 0.25 * f_low.max()]
print("  " + " ".join(f"{tt[i]:.2f}" for i in pk))

# ---- 安静的地方 ----
print("\n安静段（响度低于全曲中位数的 15%，长于 0.15 秒）：")
th = 0.15 * np.median(rms)
q = rms < th
i = 0
while i < nf:
    if q[i]:
        j = i
        while j < nf and q[j]:
            j += 1
        if tt[j - 1] - tt[i] > 0.15:
            print(f"  {tt[i]:.2f} – {tt[j - 1]:.2f}s")
        i = j
    else:
        i += 1

# ---- 用低频起音精修拍点：最小二乘 ----
kt = np.array([tt[i] for i in pk if 7.5 < tt[i] < 28.2])
per0 = 60 / 121.95
kidx = np.round((kt - 0.08) / (per0 / 2))            # 半拍为格
A = np.c_[kidx, np.ones(len(kidx))]
(half, t0), *_ = np.linalg.lstsq(A, kt, rcond=None)
res = kt - A @ [half, t0]
print(f"\n精修：半拍 {half:.5f}s → BPM {30 / half:.3f}，零点 {t0:.3f}s，残差最大 {abs(res).max() * 1000:.0f} ms，均方根 {res.std() * 1000:.0f} ms")
bar = half * 8
print("小节线：" + " ".join(f"{k + 1}:{t0 + k * bar:.2f}" for k in range(18)))
