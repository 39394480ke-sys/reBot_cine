# P7 迁移交接说明

给接手"reBot_cine 适配求之 AIRBOT P7"的同事。先读 `AGENTS.md`（开发约定和"P7 迁移"阶段），本文只讲从哪开始。

## 背景

- reBot_cine 是摄影机械臂系统：Mac 跑网页、编排、规划、碰撞检查、视觉跟踪（`computer/`）；主控板（RDK X5 或树莓派）跑 200 Hz 执行器、驱动和安全（`pi/`）。原来只支持自制 6 轴 reBot。
- 黑客松借了 P7（7 轴，赛后归还），同一个仓库要同时支持两台臂，**用配置选模型和驱动，代码里不写"如果是 P7"**。
- 采用**接法 A**：cine 照旧算每个控制周期的关节位置，交给 P7 SDK 的 Servo 位置流；手推用 P7 自带的重力补偿模式。细节见 `AGENTS.md` 的 7b。

## 分支

| 分支 | 内容 | 状态 |
| --- | --- | --- |
| `joints-n` | 7a：关节数由 RobotConfig 决定（去掉写死的 6） | Mac 上 reBot 仿真已验过；主控板和 reBot 真机待验收 |
| `p7` | 7a + P7 模型 `shared/robot/p7/` + 本文 | 在这上面继续做 7b |

规则：在 `p7` 上开自己的分支，走 PR 合回 `p7`；7a 的修复在 `joints-n` 上做再合进 `p7`；不直接动 `main`。提交和推送前跟项目负责人确认。

## 没有主控板怎么跑仿真

`AGENTS.md` 规矩 8 的例外：Mac 上用单独的 `cine-pi` 环境跑 `pi/` 仿真，命令在 `AGENTS.md` 的"常用命令"最后一段。Mac 端照常用 `cine` 环境（`environment.yml` + `pip install -e ".[computer]"`）。第一次还要：

- `cd computer/web && npm install && npm run build`
- `python -m computer.tracking.fetch_models`（视觉跟踪模型，Mac 服务启动要用）
- `scripts/use_board.sh pi 127.0.0.1`（让网页连本机仿真；这会写 `data/computer/`，不进仓库）

先用 reBot 仿真把整套跑通：网页上获取控制权、使能、关节/末端/目标锁定遥控、编排一条镜头并播放、暂停继续、失能。现在仓库里只有 reBot 的配置，**P7 还不能在仿真里启动**——让 P7 能选、能跑就是 7b-1 和 7b-2 的工作。

## P7 资料

- 模型：`shared/robot/p7/`（厂家 URDF v4.5、MJCF、简化网格），README 里有来源、改动、零位、待真机核对的事项和数值检查结果。
- 官方文档：https://docs.discover-robotics.com/document/airbot-p7/user-manual/overview.html
- SDK：arm_p7_sdk 1.2.8（纯 Python wheel，gRPC，默认 IP 192.168.25.201，端口 50071），下载 https://docs.discover-robotics.com/document/assets/airbot-p7/1.2.8/arm_p7_sdk-1.2.8-py3-none-any.whl 。只能在 `pi/driver/airbot_p7/` 里 import。
- 要点：Servo 每帧只发 7 个关节位置 + 每关节电流阈值，客户端只留最新一帧；读状态是同步网络请求（放后台线程）；没有使能/失能和负载设置接口，idle 即抱闸；控制权由 `acquire_control` 管，运动接口没控制权时会自动去申请。

## 已知要注意的

- P7 零位（全 0）是大臂后倾、小臂水平朝前，限位收紧 0.1 rad 后全 0 在 J4 限位外，停放姿态不能用全 0。
- 7 轴冗余：编排里的直线、样条路线可能报"关节跳变"（`shared/planner/paths.py`），先在仿真里量出来再讨论，不要直接放宽容差。
- 模型里手腕 link5–link7 只隔 2–3 mm、底座和大臂约 5 mm，P7 的碰撞规则要单独定，不能套 reBot 的。
- 没有实物：零位方向、Servo 平稳性、读数单位都要等真机核对，仿真只能验证逻辑。

## 接下来做什么

快速版的步骤写在 `AGENTS.md` 的 7b（7b-1 配置选模型和驱动 + P7 出厂配置，7b-2 P7 仿真跑通，7b-3 P7 驱动）。具体分工和每步的验收标准和项目负责人对齐后再开工；新加配置字段、数据类型前先提出来确认（规矩 4）。
