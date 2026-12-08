# 双 P7 小球 · 六种镜头顺序

[六组同时看](./六组同屏.mp4) · [02 双臂旁观与摄影机对照](./dive-roll-arc/comparison.mp4)

每个工程一次导入就有完整的 A、B 两轨。A 拿稳小球，B 装相机。三个镜头共 16 秒，镜头之间各有 2.40 秒的连续换位，每组一共 **20.80 秒**。预览按同一个播放时钟渲染，转场也在画面里。

| 组 | 镜头顺序 | 成片 | 控制台导入 |
| --- | --- | --- | --- |
| 01 | 俯冲 → 横掠 → 翻腕 | [播放](dive-arc-roll/camera.mp4) | [双轨工程](dive-arc-roll/project.json) |
| 02 | 俯冲 → 翻腕 → 横掠 | [播放](dive-roll-arc/camera.mp4) | [双轨工程](dive-roll-arc/project.json) |
| 03 | 横掠 → 俯冲 → 翻腕 | [播放](arc-dive-roll/camera.mp4) | [双轨工程](arc-dive-roll/project.json) |
| 04 | 横掠 → 翻腕 → 俯冲 | [播放](arc-roll-dive/camera.mp4) | [双轨工程](arc-roll-dive/project.json) |
| 05 | 翻腕 → 俯冲 → 横掠 | [播放](roll-dive-arc/camera.mp4) | [双轨工程](roll-dive-arc/project.json) |
| 06 | 翻腕 → 横掠 → 俯冲 | [播放](roll-arc-dive/camera.mp4) | [双轨工程](roll-arc-dive/project.json) |

想从高处降到球前，再拉开看到夹爪，可以先跑 **02**。想最后停在球面特写，选 **04** 或 **06**。
## 队友怎么跑

检出本 PR 后，在私有仓库根目录使用原小球仿真的 `cine` Python 环境。下面两条命令全程离线。第一条检查六组，第二条重新生成 02 的摄影机预览。每组都有现成 MP4，可以直接选片。

```sh
python previz/ball_cine/shot_orders/run.py check all
python previz/ball_cine/shot_orders/run.py render dive-roll-arc
```

重新渲染需要 FFmpeg 和 MuJoCo 图形上下文，默认输出到 `previz/ball_cine/shot_orders/out/`。将组合名换成上表对应的目录名可跑其他组；加 `--compare` 可在左侧看到两台 P7 的动作。六个工程都在本 PR 里，检出即可独立运行。

用双臂仿真控制台时，在「编排 → 工程菜单 … → 导入」打开所选组的 `project.json`，分别切到 A、B 看规划。要让两台仿真一起回放，在同一页持有两台的控制权，分别下发当前工程的轨迹，使两台到各自首节点并处于「保持」，再点「两台同时开始」。相邻镜头已用关节轨迹相连，组内无需手动复位。从别的组切换过来，需要重新下发并到新组起点。

## 摆位和验证

沿用 `main@24796d8` 的小球模型和默认摆位。A 在转盘右侧，B 在转盘前方，两底座的前缘分别离转盘中心 38 cm。A 使用 G2P，整个组合维持 35% 闭合目标并假设球已夹稳，B 的仿真光心在法兰前方 50 mm。工程引用控制台内置的 `none` 工具。离线检查会读取本机仓库的场景和两臂配置，缺省时使用出厂参数。

镜头取自 [原三镜 PR #28](https://github.com/39394480ke-sys/reBot_cine/pull/28)。横掠、翻腕和 A 臂沿用原节点。俯冲的 B 臂改用与另两镜相近的肘部姿态，以便连续换位。和原镜对照，四个俯冲节点的最大光心差约 0.16 mm，最大朝向差约 0.024°。

六份工程均在 Mac 控制台接口保存、读回并分别规划 A、B。每组两轨均为 200 Hz、4,161 个采样，十二个节点的到达时刻一一相同。以 30 fps 加节点、终点核对全程，六组都能把完整球体留在画幅内；默认场景中 A 臂含球与 B 臂含相机的最小采样间距约 7.1 cm。同步预览包括每组的两段换位。以上为仿真验证，尚未上真机，也未验证从现场任意姿态到首节点的路径。

跑完请在本 PR 或 [Issue #29](https://github.com/39394480ke-sys/reBot_cine/issues/29) 留下组号，以及更想保留哪一段。如果本机规划报错，请附 A/B 臂位和报错节点，方便复现。
