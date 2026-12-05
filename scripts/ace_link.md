# Ace Pro 2 预览和切视角

## 主控板

先按 [ace_wifi.md](ace_wifi.md) 连相机热点，Mac 继续用网线连板子。第一次拿到相机，先在板子上运行 [ace_probe.md](ace_probe.md) 的只读探测和预览采样，核对连线、出包格式和设备实际报告的视角档。探测过后退出探针和相机手机 App，再启动预览服务。

在板子上的项目目录和 `cine` 环境里运行。现有 `pi_env.sh` 装的是 `pi` 或 `base`，相机可选组按下面命令另装一次。可选的 `insta360` 依赖采用 GPL-3.0-or-later。

```sh
cd ~/reBot_cine
source ~/miniforge3/etc/profile.d/conda.sh
conda activate cine
python -m pip install -e '.[pi,camera]'
python scripts/ace_probe.py
python scripts/ace_probe.py --preview --seconds 20
python -m pi.camera_link --source ace --host 192.168.127.10
```

把最后一行的 IP 换成当前板子的网线地址。前台按 Ctrl-C 停止该进程。日志在 `data/pi/ace_link.log`，单个 2 MiB，另保留两份轮转。后台运行时可以记住 PID 后用 TERM 停止。

```sh
python -m pi.camera_link --source ace --host 192.168.127.10 >/dev/null 2>&1 &
ACE_PID=$!
# 结束预览服务
kill -TERM "$ACE_PID"
wait "$ACE_PID"
```

Mac 用外部 Chrome 打开 `http://localhost:8001`，在相机监视器里选「Ace Pro 2（经主控板）」。按钮使用相机库的档名。切档时会短暂停流，状态按相机读回更新。Ace 画面允许框选跟踪，机械臂自动跟随禁用。其他页面接管观看后，可点「重新观看」。

## 本机回放

从项目根目录生成样本。每种编码有两档，画面上的帧计数会变化。生成时才调用 ffmpeg 和 ffprobe。也可以直接用探针存下的同名 `.bin` 和 `.jsonl`，用文件路径回放一档，用目录路径时每个文件名是一个档。

```sh
python scripts/make_ace_samples.py
(cd computer/web && npm ci && npm run build)
```

开发工作树的 `data/computer/settings.json` 里把 `pi_host` 设为 `127.0.0.1`，其余字段保留。开两个终端，从同一个项目根目录运行下面两条命令。这里复用已有环境的解释器。

```sh
/Users/rullerzhou/Developer/reBot_cine/.venv-pisim/bin/python -m pi.camera_link \
  --source replay:data/ace_link_samples/h264 --host 127.0.0.1 --log-file data/ace_link_evidence/manual.log
```

```sh
/Users/rullerzhou/Developer/reBot_cine/.venv/bin/python -m computer.service --host 127.0.0.1
```

打开 `http://127.0.0.1:8001` 后选 Ace 来源。切档时看画面上的档名、状态行和 Chrome 控制台的 `[Ace] FOV readback`。验重连时在相机终端按 Ctrl-C，再执行同一条启动命令。验 H.265 时把路径尾部的 `h264` 改成 `hevc`。两项服务验完分别按 Ctrl-C。若要限定运行时长，可在命令前加 `perl -e 'alarm shift; exec @ARGV' 90`，90 秒后结束。

本机看框前先确认跟踪模型已就绪。

```sh
curl --max-time 2 http://127.0.0.1:8001/api/track/status
```

返回 `{"ready":true}` 后，在 Ace 画面上拖框。松手后框应为虚线。在 Chrome 的网络面板里看 `ws/track`，框选会发跟踪帧。有已连接的仿真主控时也可看 `ws/teleop`，框选期间应只有原有的空闲帧，`deadman` 为 false，`axes` 全为 0。然后切回本地摄像头并确认视频继续播放。仿真主控在线时确认来源列表出现「仿真相机」。

## 断流或切档失败

先检查网页的 `pi_host`、板子传给 `--host` 的地址，以及相机服务日志。WebSocket 地址是 `ws://<主控板网线 IP>:8010/ws/video`。HTTP 状态可从 Mac 读，Origin 要和网页相同。

```sh
curl --max-time 2 -H 'Origin: http://localhost:8001' http://192.168.127.10:8010/api/status
```

Chrome 控制台里 `[Ace]` 会记首个解码帧、重同步和视角回读。卡住时，可在开发者工具运行 `setTimeout(() => { const end = performance.now() + 1300; while (performance.now() < end) {} }, 0)`，让网页暂停确认帧，再看它是否重连跳到新画面。

在真机上依次核对 `ace.py` 的连接钩子、开流请求、视频回调和 `read_settings` / `write_fov`。开流按探针的顺序轮试三种分辨率，每种先试 ace-studio 字段、再试最简字段。收到确认和首包后记住该组。指定 `--preview-request '<JSON>'` 时只试指定请求。切视角后若录像分辨率或焦距跟着变，网页状态会显示相机读回的变化。

还可用 `--handshake osc`、`--camera-host`、`--camera-port`、`--codec h264|hevc`、`--timestamp-scale`、`--fov ENUM_NAME`（可重复）或 `--fov-mode` 调整。库把包时间戳描述为毫秒，实际值以探针为准。若负载不是 Annex B，在视频回调处转换成 Annex B 后再交给组帧。预览中直接改档留待真机验证。
