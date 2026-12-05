# Ace Pro 2 板上探路

**请队长先同意在板上装包和使用 GPL 库，再执行下面的安装。** 先确认板子已连上热点，Mac 仍走网线。探路期间让相机亮屏，手机 App 退出相机连接。若要试写视角，先停止录像并切到普通录像模式。 [连热点说明](ace_wifi.md)

## 准备

代码同步到 RDK 后，在板上另建环境。请在板子还能联网时装好。

```sh
cd ~/reBot_cine
~/miniforge3/bin/conda create -n ace-probe -c conda-forge python=3.12 pip ffmpeg
~/miniforge3/bin/conda run -n ace-probe python -m pip install \
  'insta360==0.1.24' 'lib-one-proto==0.1.4'
source ~/miniforge3/bin/activate ace-probe
```

## 按顺序跑

| 命令 | 会做什么 |
| --- | --- |
| `python scripts/ace_probe.py` | 最安全。只读型号、固件、电量和录像设置。输出里能找视角档名。 |
| `python scripts/ace_probe.py --preview` | 开 20 秒预览、存画面。录像设置保持原样。 |
| `python scripts/ace_probe.py --preview --minutes 5` | 看长跑稳不稳。按提示用第二个终端手动断一次相机 Wi-Fi，再连回。网线保持连接。 |
| `python scripts/ace_probe.py --try-fov FOV_LINEAR` | 会改相机设置，再尝试恢复。把 `FOV_LINEAR` 换成队长点名的档，可重复写 `--try-fov`。只有明确知道相机支持的焦距时，才用 `档名:焦距值`。 |

跑完把最后一段结果和屏幕上显示的整个 `data/pi/ace_probe/<时间>/` 目录发回给 RullerZhou。里面有画面 `.bin`、每包索引 `.jsonl` 和离线检查结果 `.json`。每轮最多存 512 MiB。测试中途按 Ctrl-C 可触发收尾。若提示恢复失败，或试档时进程被强制结束，先按 `restore.json` 对照恢复原设置。

## 顺手记三件事

- 对着刻度或明显边缘。每档存一张相机照片，再在对应预览片段里截一帧。文件名带 `stopped` 的片段从改档后开始。记下片段名和档名，方便比较视角。
- 先看包间隔和断流秒数。这轮板子只存盘，实时画面延迟留到第 1 段再测。
- 跑 5 分钟时另开终端看 `tail -n 100 -f data/pi/logs/service.log`，比较开预览前后每 10 秒的「控制周期没按时跑完」记录。该时段没有超期时，服务不会打印这条。
