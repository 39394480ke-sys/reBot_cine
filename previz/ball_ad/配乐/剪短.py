"""把「碰一碰」主题曲（32.5 秒）剪短。接口都选在长得几乎一样的小节之间，每个接口叠 8 毫秒。一次写出两个版本。

20.7 秒版（白模第 4 版用的）。留下的（原曲的秒数）：
  第 3–6 小节   3.98–11.91    开头两小节稀疏的 + 鼓点进来的头两小节
  第 9–13 小节  15.84–25.66   旋律加进来 → 鼓和低音空一下 → 重音回来
  第 15 小节开头 27.63–28.35  收下来的那一下
  第 16 小节后半 30.32–32.52  最后几个音 + 最后一记

14.8 秒版（白模第 5 版用的）。留下的：
  第 4–6 小节   5.96–11.91    开头只留一小节 + 鼓点进来的头两小节
  第 11–13 小节 19.77–25.66   带旋律的一小节 → 鼓和低音空一下 → 重音回来
  第 15 小节开头、第 16 小节后半  同上

用法：python 配乐/剪短.py <输出文件夹>   只读原曲，写出两个剪短版。
"""
import argparse
import wave
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
SRC = HERE / "碰一碰_30秒_suno.wav"
BAR0, BAR = 0.122, 1.9651                       # 第 1 小节从第几秒开始；一小节多长
line = lambda k: BAR0 + (k - 1) * BAR
TAIL = [(line(15) - 0.005, 28.350), (30.315, None)]
CUTS = {"碰一碰_剪短版_20.7秒.wav": [(3.98, line(7) - 0.005), (line(9) - 0.005, line(14) - 0.005)] + TAIL,
        "碰一碰_剪短版_14.8秒.wav": [(5.96, line(7) - 0.005), (line(11) - 0.005, line(14) - 0.005)] + TAIL}
XF = 0.008                                      # 接口叠多长

parser = argparse.ArgumentParser(description="按原剪法重生成两条短配乐")
parser.add_argument("out", type=Path, help="输出文件夹")
out_dir = parser.parse_args().out
out_dir.mkdir(parents=True, exist_ok=True)

w = wave.open(str(SRC)); sr, ch = w.getframerate(), w.getnchannels()
x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, ch).astype(float)
h = int(XF * sr / 2)
for name, SEGS in CUTS.items():
  DST = out_dir / name; out = None; marks = []
  for a, b in SEGS:
      ia, ib = int(a * sr), (len(x) if b is None else int(b * sr))
      if out is None:
          seg = x[ia:ib + h].copy(); n = int(0.02 * sr); seg[:n] *= np.linspace(0, 1, n)[:, None]      # 开头淡入 20 毫秒
          out = seg
      else:
          seg = x[ia - h:(ib if b is None else ib + h)].copy()
          ramp = np.linspace(0, 1, 2 * h)[:, None]
          out[-2 * h:] = out[-2 * h:] * (1 - ramp) + seg[:2 * h] * ramp                                # 前一段淡出、后一段淡入
          marks.append((len(out) - h) / sr)
          out = np.vstack([out, seg[2 * h:]])
  o = wave.open(str(DST), "wb"); o.setnchannels(ch); o.setsampwidth(2); o.setframerate(sr)
  o.writeframes(np.clip(np.round(out), -32768, 32767).astype("<i2").tobytes()); o.close()
  print(f"写好 {DST.name}：{len(out) / sr:.2f} 秒；接口在第 " + "、".join(f"{m:.2f}" for m in marks) + " 秒")
