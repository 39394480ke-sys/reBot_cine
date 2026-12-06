# 小球广告 v5 白模

**白模，不是实拍。** 这是两只 P7 机械臂和 G2P 夹爪演的小球广告。全片 15.3 秒、7 个镜头。制作署名 RullerZhou，配乐由 RullerZhou 用 Suno 付费档生成。只想看效果，直接打开 [成片画面](白模/白模v5_带音乐_只看成片画面.mp4)、[旁观＋成片](白模/白模v5_带音乐_旁观加成片画面.mp4) 或 [十八帧图](白模/白模v5_十八帧.png)。分镜和道具清单在 [拍摄脚本](拍摄脚本.md)。

## 第一次怎么装

先安装 Git、Python 3.12 和带 `libx264` 的 FFmpeg。Mac 上已有 Homebrew 的话，可以用 `brew install python@3.12 ffmpeg`。打开终端，确认 `python3.12 --version` 和 `ffmpeg -version` 有输出。这个分支在私有 fork，GitHub 账号需要有访问权限。

```sh
git clone --branch previz/ball-ad-v5 --single-branch https://github.com/rullerzhou-afk/reBot_cine.git
cd reBot_cine/previz/ball_ad
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Windows PowerShell 上，确认 `py -3.12 --version` 和 `ffmpeg -version` 有输出。建环境用 `py -3.12 -m venv .venv`，下面命令里的 `.venv/bin/python` 都换成 `.\.venv\Scripts\python.exe`。导表只需要 Python 环境。生成视频需要 FFmpeg，请在有桌面图形环境的终端里跑，受限终端可能连不上 MuJoCo 渲染用的 OpenGL。字幕会优先用系统中文字体。系统缺少中文字体时，部分字幕显示英文，「白模，不是实拍」仍会保留。

## 两条命令

```sh
.venv/bin/python -B ball_v5.py out film
.venv/bin/python -B ball_v5.py out export
```

- 第一条在 `out/` 里生成两条带音乐的 MP4 和一张十八帧图。视频都是 30 帧/秒。
- 第二条重算并生成 [关节角表](白模/关节角_v5.csv) 和 [摆位表](白模/摆位_v5.csv)，两份也随仓库附上。关节角表从第 0 帧开始，共 459 行。时间用秒，A 是相机臂，B 是夹爪臂，各按模型 joint1–7 顺序用弧度记录。`gripper_gear` 是白模档位（0 最开、11 合拢）。`ball_held` 为 1 表示这一帧白模里球随夹爪走，为 0 表示尚未夹住。
- `配乐/` 里有 14.8 秒成片配乐、原曲音频和剪短、量拍子脚本。
- 摆位表用米。原点是灯箱底面中心在桌面上的投影。面对灯箱开口，+X 朝右、+Y 朝灯箱后方、+Z 朝上。球停点写球心，白板写板中心。模型来源和 MIT 许可证在 [models](models/来源.txt)。[参考 NPZ](参考_关节角_v5.npz) 是搬运前保存的 v5 计算结果。

## 哪些数字是白模里的

白模只计算姿态，球怎么滚、何时被夹住都是脚本设定。碰撞只做过外形粗查。关节角、档位、速度、距离和摆位都没有上过真机。两张表用于看动作和讨论摆位，现场实物的坐标和运动要另行标定、验收。

**实跑过** macOS 26.6.2（Apple Silicon），Python 3.12.13、FFmpeg 6.0。新建虚拟环境装好依赖后，视频和两张 CSV 都生成成功，关节角与参考逐值一致。Windows、Linux、Intel Mac 没试过。
