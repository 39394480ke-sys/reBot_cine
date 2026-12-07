# 小球补拍 · 双 P7 三条运镜

[三镜连看，16 秒](./三镜连看.mp4) · [九帧选片图](./三镜画面.jpg)

A 臂用 G2P 持球，B 臂装相机。三条都从已经夹稳小球的状态开拍，可以在原版小球广告举球翻面之后剪入。合辑按下表顺序硬切，两镜之间需要各自重新就位。

| 镜头 | 规划时长 | 画面 | 成片与工程 |
| --- | ---: | --- | --- |
| 俯冲亮相 | 5.05 秒 | 从桌上方约 47° 俯看，镜头下降 21 cm，同时球面转向镜头。结尾几乎平视，镜头距球心约 10.4 cm。 | [成片](takes/dive/camera.mp4) · [双臂旁观对照](takes/dive/comparison.mp4) · [工程](takes/dive/project.json) |
| 横掠转面 | 5.35 秒 | 开始时球在画面右侧。摄影臂从侧前方横掠，夹爪把球转回来，最后停在画面左侧。球的大小接近不变，横移更明显。 | [成片](takes/arc/camera.mp4) · [双臂旁观对照](takes/arc/comparison.mp4) · [工程](takes/arc/project.json) |
| 翻腕拉远 | 5.60 秒 | 从倾斜的球面特写开场，摄影臂一边拉远一边转腕，镜头滚转由 −25° 经过水平到 +19°，夹指和手腕逐渐入画。 | [成片](takes/roll/camera.mp4) · [双臂旁观对照](takes/roll/comparison.mp4) · [工程](takes/roll/project.json) |

## 在队长的仿真里打开

1. 用有 A、B 两个 P7 槽位的私有 `main` 控制台，进入「编排」→ 工程菜单 `…` →「导入」，选上表任意一份 `project.json`。每份都有 A、B 两轨，切换臂位可分别看四个节点。样例用 P7 出厂配置和控制台内置的 `none` 工具配置；MuJoCo 画面里的光心在 B 臂法兰前方 50 mm。
2. 每个镜头同目录有 `trajectory.json`，内含规划器输出的 A、B 七轴轨迹及节点时刻。成片直接用这两条轨迹在 MuJoCo 中回放，取 B 臂镜头的画面。旁观对照的左半是固定机位，右半和成片用同一个时钟。
3. `joints.csv` 是按 30 fps 采样的规划回放关节表，末行保留精确终点。`joints.meta.json` 记录槽位、摆位和节拍。沿用原小球导表约定，表头 `a_joint*` 对应摄影臂 B，`b_joint*` 对应道具臂 A。直接复现本片请选工程 JSON；CSV 重新导入时会重新抽取节点和规划。

## 重新生成一条

从仓库根目录，在 `cine` Python 环境执行。渲染需要 FFmpeg 和 MuJoCo 能使用的图形上下文。可把 `dive` 换成 `arc` 或 `roll`。

```sh
python previz/ball_cine/camera_studies/shots.py build dive
python previz/ball_cine/camera_studies/shots.py render dive
```

结果在 `previz/ball_cine/camera_studies/out/dive/`。脚本复用 [小球仿真](https://github.com/39394480ke-sys/reBot_cine/blob/24796d864e53be5357e0672cb979969cc1249003/previz/ball_cine/README.md) 的场景、夹爪、逆解和相机，使用仓库的双轨工程格式与规划器。本地有 `data/computer/scene.json` 和各臂配置时按本地参数计算。发布的样例使用 `main@24796d8` 的默认摆位，A 在转盘右侧，B 在转盘前方，两底座前缘各离转盘中心 38 cm。

## 核对结果

三份工程均通过 Mac 控制台的工程保存、读回和 A/B 分别规划；重算的六条轨迹与随片关节数据逐点相同。200 Hz 轨迹每臂分别有 1,011、1,071、1,121 个采样。另用模型检查臂间距离，并以 30 fps 查夹爪、球、相机和布景的净空与球体构图。三镜中「持球 A 臂含球」与「B 臂含相机」的最小采样间距分别约 7.1、13.3、8.7 cm，详见各自的 `check.json`。

这些是离线仿真素材。镜头起点假设 A 臂已经稳稳夹住球，全段保持同一夹持目标。三条工程各自独立，实物夹持、去起点、镜间换位和现场标定需要另行核对。
