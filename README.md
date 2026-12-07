# 一镜到底！Momo：你的 AI 拍摄搭子（reBot_cine）

让两台七轴机械臂当你的摄影组：一台举着手机掌镜，一台拿着道具「表演」，再加一个转盘，三者在同一条时间线上精确联动，一镜到底拍完产品短片。

说一句想拍什么，AI 只写分镜意图；Momo 把它编译成两台臂真正走得到的轨迹：自动查可达、查碰撞、查设备速度极限、查构图。网页上预览、确认后两台同时起跑，可以重复拍很多遍。

地瓜机器人黑客松 DDC2026 参赛作品 · RDK X5 · 创意交互

## 它能做什么

- **双臂同步拍摄**：一个网页控制台连两块主控板，每台臂一条轨，两台按同一时钟同时开始；暂停、继续、中止一起执行，一台停下另一台也停。
- **镜头编排**：节点画布 + 时间轴，4 种路线（关节、直线、样条、环绕），限 jerk 的时间曲线，暂停后继续不离开原路径；节点上可以写夹爪开度，同一位置的两个节点之间可以原地停留、开合夹爪。
- **编排时的安全检查**：按各臂的标定限位、速度、加速度、jerk 自动放慢；用 MuJoCo 模型每 0.02 s 查一次两台臂之间的距离，太近就报碰撞、不出轨迹。
- **遥控和手推找机位**：关节、末端、目标锁定三种模式，支持屏幕摇杆和 Xbox 手柄；P7 用自带的重力补偿手推。
- **转盘**：STS3215 舵机，多圈位置前瞻控制，低速也平滑。
- **AI 助手**：网页对话框（DeepSeek）或通过 MCP 接入 Claude Code，AI 可以编辑工程；要动臂时只能提案，用户在确认卡片上点了才执行。
- **白模到真机的闭环**：Mac 上逐帧仿真、渲染、质检（遮挡、构图、超速、碰撞），把关节角表导入成双轨工程、按真机限制放慢，再一键下发。
- **视觉跟踪、录像**：在监视器上框住物体，机械臂转动镜头跟着它（DaSiamRPN + EdgeTAM）；在 Mac 上录相机画面。

## AI 和程序怎么分工

AI 擅长「拍什么、为什么拍」，不擅长保证轨迹走得通，所以能算的部分都交给程序：

| 层 | 做什么 | 谁做 |
| --- | --- | --- |
| 分镜意图 | 看点、主体动作、镜头动作、景别、时长 | 大模型 |
| 镜头语法 | 落到运镜原语（推拉、环绕、升降、跟拍…）和联动约束（如「转盘角 = 镜头方位角变化」） | 程序，模型从菜单里选 |
| 可行域拟合 | 在两台臂的可达域里搜原语参数，选离限位余量最大的一组 | 程序 |
| 逐帧逆解 | 两台臂整段连续，7 轴冗余自由度按位姿收敛 | 程序 |
| 设备时序 | 按各臂限制让两台一起放慢；夹爪、转盘按实际设备速度 | 程序 |
| 预演和质检 | 渲染旁观视角和成片画面；逐帧算脸露出比例、遮挡、构图、超速、碰撞 | 程序 |

AI 永远不直接发运动命令。过程和踩过的坑见 [previz/ball_reel/复盘.md](previz/ball_reel/复盘.md)。

## 硬件和系统结构

```
 Mac（computer/）                         主控板（pi/）× 2
 ┌──────────────────────────┐            ┌────────────────────────────┐
 │ 网页控制台 React + 三维   │  HTTP/WS   │ 5 ms 控制周期 · 执行器      │
 │ 编排器 shared/planner     │ ─────────► │ 遥控逆解 · 轨迹播放         │
 │ AI 助手 / MCP             │            │ 驱动：P7 SDK / 达妙 / 仿真  │
 │ 视觉跟踪 · 录像           │            └────────────────────────────┘
 └──────────────────────────┘            RDK X5：转盘舵机 STS3215 等
```

- **机械臂**：两台 AIRBOT P7 七轴臂（A 道具臂带 G2P 夹爪，B 摄影臂带相机），也支持 reBot Arm B601（6 轴）。用哪台由配置决定，代码里不按型号写分支。
- **主控板**：RDK X5，跑实时控制服务；P7 的内置主控板跑同一份 `pi/` 代码。
- **Mac**：编排、网页、AI、视觉。
- 模块之间只通过 `shared/contracts/` 里的 pydantic 数据约定通信，网页的 TypeScript 类型由它自动生成。单位一律用米、弧度、秒。

## 目录

| 目录 | 内容 |
| --- | --- |
| `shared/contracts/` | 所有模块之间的数据约定 |
| `shared/planner/` | 轨迹规划、两台臂之间的碰撞检查 |
| `shared/robot/` | 机械臂模型（URDF、MJCF、网格），`p7/` 是 P7 |
| `computer/` | Mac 端：本地服务、网页 `web/`、AI `ai/`、视觉跟踪、启动器 |
| `pi/` | 主控板端：服务、执行器、驱动（`driver/airbot_p7`、`driver/real` 达妙、`driver/sts3215` 转盘、仿真） |
| `previz/` | 白模：小球广告分镜、仿真、质检、渲染 |
| `scripts/` | 同步、远程启停、导入白模、摆位实测等工具 |
| `docs/` | 设计文档：系统架构、模块与数据约定、双臂设计 |

开发约定见 [AGENTS.md](AGENTS.md)。

## 复现

### 1. 环境

Mac：

```bash
mamba env create -f environment.yml
mamba activate cine
pip install -e ".[computer]"
cd computer/web && npm install && npm run build && cd ../..
```

主控板：把地址写进臂清单后，在 Mac 上运行 `scripts/sync.sh` 同步代码，再运行 `scripts/pi_env.sh` 建好板上的环境（P7 内置板额外安装 `.[pi,p7]`）。

### 2. 没有机械臂：在 Mac 上跑仿真

```bash
mamba create -y -n cine-pi python=3.12 && mamba install -y -n cine-pi -c conda-forge pinocchio=3.8.0
mamba run -n cine-pi python -m pip install -e ".[pi]"
# 终端 1：仿真主控板（P7 加 --arm p7，带假夹爪加 --sim-gripper；每台臂用自己的工作目录）
mamba run -n cine-pi python -m pi.service --driver sim --arm p7 --sim-gripper --host 127.0.0.1 --port 8000
# 终端 2：Mac 服务
python -m computer.service
```

打开 http://localhost:8001 。先在启动器里把 A 臂的地址改成 `127.0.0.1`，然后点「获取控制权」→「使能」，就可以遥控、编排、播放。

### 3. 真机

```bash
python -m computer.launcher         # 启动器：每台臂的连接、服务模式、启停和同步
scripts/sync.sh                     # 同步代码到各块主控板
scripts/pi_service.sh a start real  # 启动 A 臂的服务（b 是 B 臂，不写就是两台都启动）
python -m computer.service          # Mac 服务，打开 http://localhost:8001
```

安全规则：限位和速度没标定（calibrated 为 false）时只能读数、不能使能；第一次上真机总速度倍率用 10–20%；机械臂使能着不要停主控板服务（达妙电机没有抱闸）。

### 4. 白模到真机

```bash
python previz/ball_cine/ball_cine.py check    # 够不够得着、离限位多远、最近距离
python previz/ball_cine/ball_cine.py film     # 白模视频
python previz/ball_cine/ball_cine.py export   # 导出双臂关节角表
python scripts/import_previz.py previz/ball_cine/out/关节角.csv   # 按真机限制两台一起放慢，存成工程并同步到两块板
```

之后在网页工程库里打开这个工程，点「两台同时开始」。

### 5. 接入 AI

- 内置助手：把 DeepSeek key 写进环境变量 `DEEPSEEK_API_KEY`，或 `data/computer/ai_secrets.json` 的 `deepseek_api_key`。
- Claude Code：`claude mcp add --transport http rebot-cine http://localhost:8001/mcp`

### 其他

- 自检：`python scripts/check_model.py`（基准点、逆解、重力力矩）
- 改了 `shared/contracts/` 以后，运行 `python scripts/gen_types.py` 重新生成网页类型
- 网页开发：在 `computer/web` 里运行 `npm run dev`，打开 http://localhost:5173

## 致谢

- P7 模型来自求之 AIRBOT P7 的开源资料，G2P 夹爪外形来自求之官方（MIT），许可证都在对应目录里
- 飞特 STS3215 官方 Python SDK（MIT），在 `pi/driver/sts3215/vendor/`
- EdgeTAM（许可证见 `computer/tracking/EDGETAM_LICENSE`）
