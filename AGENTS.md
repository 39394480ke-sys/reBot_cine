# reBot_cine 开发约定（给 AI 和人看）

开工前先读 `docs/摄影机械臂模块与数据约定.md`。三份设计文档的原件在用户的 Obsidian 里，`docs/` 里是拷贝；设计改动先改原件，再拷进来。

## 规矩


1. **数据约定只有一份。** 模块之间传的所有数据，都定义在 `shared/contracts/` 里（Python 的 pydantic 模型）。网页前端的类型由它自动生成，不手写。
2. **模块之间只通过约定交流。** 一个模块不能 import 另一个模块的内部代码，只能收发 `shared/contracts/` 里定义的数据。允许的依赖关系见第二节的表，表外的引用一律不允许。
3. **改约定要一次改完。** 改了 `shared/contracts/` 里的任何字段，同一次改动里必须把所有用到它的模块一起改好，并更新本文。
4. **不加本文没有的东西。** 新的数据类型、字段、模块、配置项，先提出来，确认后再加。本文没写清楚的行为，也先提问，不要自行假设。
5. **单位统一。** 文件、消息和计算一律用米、弧度、秒。界面可以显示毫米和度，换算只在网页界面里做。
6. **优先复用成熟库。** 系统架构文档里列了每项功能用哪个库。不要自己重写这些库已经做好的算法。
7. **不写测试套件。** 用户在真机上实测，发现问题再修。
8. **每台机器只跑自己那部分。** Mac 只运行 `computer/`，树莓派只运行 `pi/`（包括仿真）。`computer/` 不得 import `pi/` 的任何代码，反之亦然。例外（2026-11-24 用户同意）：手边没有主控板时，可以在 Mac 上用单独的 mamba 环境 `cine-pi`（不是 `cine`）运行 `pi/` 的仿真（`--driver sim`），只用来验证逻辑，命令见"常用命令"；真机驱动只在主控板上跑，周期超时、速度这类性能结论也只认主控板上的。
9. **只在 Mac 上改代码。** 改完用 `scripts/` 里的同步脚本（rsync `--delete`）单向覆盖到树莓派，让树莓派上的代码和 Mac 完全一致。同步时排除 `data/`、`.git/`、`node_modules/`、`__pycache__/`，绝不覆盖树莓派上的 `data/pi/`。
10. **不引用项目外的代码。** 不 import、不用相对路径读取 Rebot 文件夹或其他项目里的任何文件。需要的东西已经拷贝或移植进本项目。
11. **未标定不上真机。** 机械臂配置里的限位、速度、加速度还是待实测值时（calibrated 为 false），真机只能读数：可以用 `--driver real` 启动看实测角度，但不能使能。
12. **SSH 只用来看和启停，不用来改。** SSH 到树莓派只做这些事：配置环境、启动和停止服务、查看 CAN 和串口状态、读取运行日志。**严禁通过 SSH 修改树莓派上的任何源码文件**，调试时发现问题，也回到 Mac 上改，再同步过去。树莓派上也不临时 `pip install`：缺包就改 `pyproject.toml`，同步后重新安装。需要 sudo 的操作，整理成命令交给用户执行。
13. **机械臂使能着不能停树莓派服务。** 达妙电机没有抱闸，服务一停臂就掉。`scripts/pi_service.sh` 的 start、stop 会先读 `GET /api/status`，只在未使能（DISABLED）或驱动未连接（DISCONNECTED）时执行；故障时电机可能还在保持，也要先在网页上确认故障、失能。`--force` 只在状态接口没回应时用，而且要先确认机械臂已失能或断电，AI 不得自己决定加。

## 当前阶段

一步一步开发，每个阶段由用户验收通过后才进入下一阶段。**只做当前阶段的内容，不提前写后面阶段的代码。**

- AI 接口：第 1 步 2026-11-18 验收通过；第 2 步（对话框 + 中转）2026-11-18 验收通过；第 3 步（动臂按钮 + 确认卡片）2026-11-20 真机验收通过；内置助手（DeepSeek）2026-11-20 验收通过；第 4 步：代码已完成，待用户验收
- 已完成：阶段 0（准备）、阶段 1（骨架、数据格式、运动学）、阶段 2（树莓派仿真闭环）、阶段 3（最小网页 + 三维预览 + 遥控）、阶段 5（编排 + 跑轨迹，2026-11-10 验收）
- 阶段 4（上真机）：4a–4d 已验收；4e 代码已提交，无相机测量已通过，装相机校准还没验收（还没有相机）
- 阶段 6（网页画布 + 时间轴 + 工程库）：2026-11-10 在真机上验收（无相机）——在网页上编镜头、和树莓派同步工程、下发、移到起点、播放都正常。代码：6a 编排页、6c 编排时的碰撞检查（用仿真模型里的高保真碰撞网格）、6b 工程库和同步工程。只差装上相机从头到尾真拍一条镜头，等有相机后和 4e 一起做
- **P7 迁移（当前阶段）**：黑客松借用求之 AIRBOT P7 七轴臂（赛后归还），同一个仓库同时支持 reBot 和 P7，用配置选驱动和模型，代码里不写"如果是 P7"。分两小步，每步用户验收后再做下一步：
  - 7a 关节数可配置（分支 `joints-n`，验收后合进 main）：去掉代码里写死的 6 个关节，关节数由 RobotConfig 的 joint_names 决定；关节模式的遥控轴数等于关节数，末端和目标锁定固定 6 个；关节数和配置对不上的轨迹、工程、关键姿态报 VERSION_MISMATCH。验收：reBot 仿真和真机行为不变。2026-11-20 已在 Mac 上用 reBot 仿真验过（遥控三种模式、轨迹、暂停继续、失能、网页滑块和三维），**还差主控板仿真和 reBot 真机**
  - 7b P7 驱动和模型（分支 `p7`，已合入 7a；定期合入 main，P7 真机跑通后合回）。**接法 A**：cine 照旧负责规划、遥控、视觉跟踪，每个控制周期算出 7 个关节位置交给 P7 的 Servo 位置流，P7 自己闭环和做重力补偿；不用 SDK 自带的轨迹规划（没有暂停继续，也不按我们的时间曲线走）。手推用 P7 自带的重力补偿模式（客服确认一两百克的相机直接用它），不走 MIT，不做负载校准（SDK 没有设置负载的接口）；执行器发来 q 为空的 JointCommand 时，P7 驱动在臂停稳时切到重力补偿，忽略 tau。驱动放 `pi/driver/airbot_p7/`，SDK（arm_p7_sdk 1.2.8，gRPC 50071，默认 IP 192.168.25.201）只在这个目录里 import，pyproject 里单独一个可选依赖组；读状态是同步网络请求，放后台线程，不能卡住 5 ms 控制周期；故障先一律回到未使能、重新使能。已完成：P7 模型 `shared/robot/p7/`（URDF、MJCF、简化网格，见该目录 README）。7b-1、7b-2 代码已完成，待用户验收（Mac 上 P7 和 reBot 仿真都跑过遥控三种模式、四种路线加暂停继续、停放、失能再使能）：RobotConfig 多了 `mjcf`（仿真、遥控逆解、编排碰撞检查用的 MuJoCo 模型）和 `real_driver`（`damiao` 或 `airbot_p7`，`--driver real` 启动哪个真机驱动）；`python -m pi.service --arm p7` 让新的 `data/pi/` 从 P7 出厂配置（`shared/robot/p7/defaults/`，calibrated 为 false）开始，每台臂用自己的工作目录（`data/` 各一份），数据目录里是另一台臂时拒绝启动，运行中不许换模型和驱动；主控板上只有一个代码目录（同步脚本固定同步到 `~/reBot_cine`）和一份 `data/pi/`，在板上换臂要先手动把原来的 `data/pi/` 挪开，第一次用 P7 时加 `--arm p7` 启动；碰撞部件对按模型分表（`shared/validation/collision.py`）；P7 的 MJCF 标了有抱闸，仿真里失能就原地锁住；关节数多于 6 时，笛卡尔路线在零空间里把关节引向起止节点之间的关节线（两头缓入缓出），到终点和节点自己的关节角一致。7b-3 P7 驱动代码已写（2026-12-05，未上真机）：`pi/driver/airbot_p7/`（`hardware.yaml` 放 host、端口、伺服速度上限、每关节电流阈值、方向和零位偏移，后两项待真机核对），后台线程读关节和电机状态，使能＝拿控制权并切到伺服控制，失能＝切回空闲（抱闸）并交回控制权，q 为空时在后台切到 P7 的重力补偿，切换期间不发指令；P7 的急停当作掉电（POWER_LOSS）；P7 开重力补偿不要求先做相机负载校准（一两百克的相机直接用 P7 自带的重力补偿）。2026-12-05 只读接通：真机读数和渲染的姿态一致，SDK 零位和正方向与模型对得上，`hardware.yaml` 的方向 1、零位偏移 0 不用改。2026-12-05 P7 4d 标定：用户过目后按出厂配置的值标定（限位 URDF 收 0.1 rad，v_max 1.0/1.5、a_max 2/3、j_max 10/15，j1–4/j5–7），经 `PUT /api/robot_config` 写进 P7 板 `data/pi/`（版本 2，calibrated true，不进仓库）；还没使能过，首次使能遥控速度 10–20%。2026-12-05 真机首测：使能、保持、关节遥控、回停放位失能正常；手推第一次臂倒下又弹回（伺服直切重力补偿 + 故障后追旧目标），改成切换都经过空闲（抱闸）、出错即抱闸回 DISABLED、伺服目标离实测超过 0.15 rad 不发、伺服速度上限 1.5 rad/s 后，手推验收通过（每次切换经过抱闸时关节会因齿隙掉一点点，用户可接受）。末端遥控卡顿（2026-12-06 用户真机验收够用）：P7 板上末端逆解约 3 ms，加读状态线程、发送、网页推送挤满 5 ms 周期；改成遥控每 10 ms 规划/逆解一次（`TELEOP_EVERY = 2`，中间周期沿用上次速度，reBot 也一样，Mac 上 reBot 和 P7 仿真都跑过）、P7 读状态 10 ms 一次、Servo 指令参数只建一次、状态推送 50→25 Hz（`docs/` 里两份文档已改，用户说 Obsidian 原件不用改）；执行器只在那 10 s 有周期超时时才在日志里记周期分段计时。外置 RDK X5 同为 A55，换板帮不上。7 轴来回推路径不一致（冗余自由度漂移），用户决定不加参考姿态。pyproject 加了 `p7` 可选依赖组（SDK wheel 的 URL）。P7 内置板作为第三块主控板 `p7`（`scripts/use_board.sh p7`、启动器菜单），服务直接跑在 P7 里，SDK 连本机 robot_app。真机第一天：核对零位和正方向、Servo 慢速连续运动是否平稳、静止姿态力矩读数和模型是否对得上、Servo 与重力补偿切换是否跳动
- 视觉跟踪（阶段 6 之后加的功能，不单独编号）：在监视器上框住物体，机械臂只转动镜头跟着它；DaSiamRPN 快跟踪 + EdgeTAM 慢核验，跟丢 10 秒内自动找回，界面只显示「跟踪中」和「跟丢」。2026-11-13 合进 main，参数用摄像头录像调过；还没在真机上跟着转动验收。验收前要先同步树莓派，并在相机设备库里填相机的视场角
- 遥控停车（2026-11-26 改，待真机验收）：末端和目标锁定模式停车不分原因，都先试平滑：各关节速度按同一个限 jerk 的比例曲线停下；做不到（会超速、停不进限位余量、超过 2 秒）就照原来的直线减速刹车。超时、控制通道断开、交回控制时的停车锁定到停稳，重连或迟到的包撤不掉；普通松手后平滑停途中再按同一模式可以接着走（回退成直线刹车时要等停稳）。网页失焦等发出的普通停车也走平滑，比原来多滑一点。关节模式只在超时、断开、交回控制时锁定到停稳，其余不变。仿真测过，真机未测

**阶段 5 验收（2026-11-10）**：Mac 上的 `shared/planner` 把工程算成轨迹（4 种路线、拐角过渡、整段移动统一的时间曲线、按 97% 限制同比缩放），本地服务 `POST /api/plan`，网页临时工程下拉框 + 下发 / 开始 / 暂停 / 继续 / 中止。`data/computer/projects/` 里 5 个示例工程（joint-3、joint-pass、linear、spline、orbit，不进仓库）在仿真里跑过暂停继续、连续暂停、接近终点暂停、断线自动暂停，在真机低速各跑一遍中途暂停：都无故障，暂停到停稳 0.2–0.6 s，减速中点继续被拒绝，结束时间按暂停时长顺延，停下时不离开原路径。


阶段 4 分 5 小步，每一步用户验收通过才做下一步。每一步先用 `--driver sim` 跑通同样的操作，再上真机；首次上真机时总速度倍率 10–20%，物理急停随时可断电。

| 小步 | 做什么 | 验收 | 状态 |
| --- | --- | --- | --- |
| 4a 读数接通 | 真机驱动只连接、读取，不使能（`pi/driver/real/` + `hardware.yaml`，初值照搬 control_py 在真机上跑过的参数；6 个电机，总线上没有 motor7）。网页显示真机实测角度 | 用手扳动机械臂，网页模型跟着动，方向和零位都对 | 已验收 |
| 4b 使能、保持、失能 | 使能后原地保持；失能先回零；电机报错、CAN 断开、急停、掉电都进故障，确认后恢复 | 保持不抖不漂；回零后失能，臂不乱掉；拍急停后能确认故障并恢复 | 已验收（掉电检测后来改过，见下） |
| 4c 手推（无相机） | 重力补偿：kp = 0、kd = kd_free，力矩乘各关节的重力系数（本体重力系数见下） | 推到哪停在哪，不往回弹；松手不下坠也不上飘；切回保持不跳 | 已验收 |
| 4d 标定配置 | 限位取 URDF 往里收 0.1 rad；速度、加速度、Jerk 取保守值，先在仿真里确认、用户过目，再写进树莓派 `data/pi/` 并标为已标定（这组值不进仓库） | 10–20% 速度下遥控跑一圈不报错，再逐步加速 | 已验收 |
| 4e 负载校准 + 相机设备库 | 执行器跑负载校准；网页相机设备库：新建、删除相机，填光心偏移，"校准负载"按钮和进度条（不放电子秤重量） | 装上相机后校准成功，之后手推不下坠 | 代码已提交，装相机校准未验收 |

**本体重力系数**（`pi/driver/real/hardware.yaml` 的 gravity_scale）：全部 1.0，URDF 不用改。2026-11-17 末端零件装齐后重新扫描，拟合出 j2 0.95、j3 1.02、j4 1.05，零位偏移 j2 −0.06、j4 +0.10 rad，误差都小于各关节静摩擦，本机手推验证不漂。之前 j2 0.85、j3 0.82、j4 0.77 是因为末端零件还没装，实物比 URDF 轻；系数回到 1 也说明误差来自模型质量，不是电机力矩不准。测法：Rebot/reBotArm_control_py 的 `tools/gravity_calibration`（单关节 PD 来回扫描，拟合重力系数、零位偏移和摩擦），USB2CAN 插到 Mac 上跑，拟合用 cine 的 URDF（`fit_sweeps.py --urdf`）；j2 拟合时去掉 j2 > −0.3 的那段（靠近折叠位，数据不干净）。本体重力补偿只标定一次，不在网页里跑；网页上的"校准负载"只用于装上相机以后。

**掉电检测**：已经去掉"6 个电机读数 0.5 s 不变"这一条（机械臂静止时读数本来就不变，手推时误报，臂掉了下来），只剩"回报过使能的电机又回报未使能"。急停复测已通过：重新上电后报 POWER_LOSS，确认故障后能恢复、再使能正常。

## 还差的和以后要做的

还差的（都要等有相机）：

1. 4e：装上相机跑负载校准，校准后手推不往下坠。
2. 阶段 6 最后一项：装着相机，从头到尾真拍一条镜头。
3. 两项实测：遥控手感（满杆速度、手柄肩键滚转速度），以及腕部硅胶垫的尺寸。

以后可能做（文档里记着，目前不在计划内）：

- 加摩擦前馈，改善低速时的抖动；扫描测出的库仑摩擦 fc：j2 1.14、j3 0.91、j4 0.14 N·m
- 手腕 j5 有约 ±0.2 N·m 的力矩，现在的模型解释不了
- 碰撞检查还不包括相机机身，以后要给每台相机加上外形
- 变速曲线现在只有自动（auto）这一种，预设曲线和自定义曲线以后再加
- reBot 碰撞检测（撞了就停，参考 P7 的电流上限保护）：每个控制周期比较实测力矩和模型力矩（重力 + 加减速），差值超过各关节阈值，或跟踪误差突增，就进故障，停下保持或变软，网页确认后恢复；手推时关闭。要新增错误码和每关节阈值配置，阈值在真机上记录正常运动的偏差后再定。排在 P7 迁移 7a 之后

## 机器

Mac 加一块主控板。主控板现在换成 RDK X5（地瓜黑客松），树莓派留作备用；两块板跑的是同一份 `pi/` 代码，本文其他地方说的"树莓派"都指当前选中的主控板。

| 机器 | 地址 | 环境 |
| --- | --- | --- |
| Mac | 本机，代码在 `/Users/ke/dev/reBot_cine` | mamba 环境 `cine`，装 `.[computer]` |
| RDK X5（默认） | `sunrise@192.168.127.10`（网线直连 Mac，出厂固定 IP；主机名 BensonRDK），代码在 `~/reBot_cine` | RDK OS 3.5.0（Ubuntu 22.04），系统 Python 3.10 不用；Miniforge 在 `~/miniforge3`，环境 `cine`（Python 3.12），装 `.[pi]` |
| 树莓派 4B（备用） | `bensonpi@192.168.1.107`（网线，主机名 BensonPi），代码在 `~/reBot_cine` | Miniforge 在 `~/miniforge3`，环境 `cine`，装 `.[pi]` |
| P7 内置板（p7 分支） | `root@192.168.25.201`（P7 底座网口，出厂固定 IP，Mac 有线网卡加 `192.168.25.100`），代码在 `~/reBot_cine` → `/userdata/reBot_cine` | 厂家的 Ubuntu 22.04，根分区只剩约 1.6 GB，所以 Miniforge 和代码都放 `/userdata`，家目录里是链接；环境 `cine`，装 `.[pi,p7]`；rsync 也装在 Miniforge 里（系统没有，不用 apt 动厂家系统）；没有 C++ 编译器，`pi_env.sh` 临时建编译环境编 ruckig，装完删掉并清缓存；没联网时钟会不对（到过 2026 年 6 月），下载前用 Mac 的时间校准：`ssh root@192.168.25.201 "date -u -s '$(date -u '+%F %T')'"`。厂家的东西（`/opt/arm_*`、`/userdata` 里厂家的目录、arm-app 等服务）一律不碰 |

选哪块板：控制面板右上角的标签是当前主控板，在旁边「⋯」菜单里点「切换到…」；当前板上的机械臂使能着时不让切，先在网页上失能。切换后控制台网页自动刷新，原来那块板上的服务不动。换网或重启后地址变了：「⋯」菜单里「改地址…」填新 IP（填 default 恢复默认；连不上时提示行里也有「改地址」），同样要先失能。「停止服务…」也在这个菜单里，要再确认一次。命令行也可以：`scripts/use_board.sh rdk`、`pi` 或 `p7` 切换，`scripts/use_board.sh rdk 192.168.1.50` 切换并改 IP，不带参数显示当前的。都写在 `data/computer/`（不进仓库）：`board` 是选哪块，`ip_rdk` / `ip_pi` / `ip_p7` 是改过的 IP，并把网页读的 `settings.json`（地址和板名）改成同一块；默认地址和登录用户名写在 `scripts/pi.env`。新地址的 SSH 主机指纹会自动接受；同一个地址指纹变了照样拒绝，那时先确认是不是同一块板。网页文字里的「RDK」「树莓派」跟着这个选择。

RDK X5 的几点不同：
- 直连 Mac 时没有外网，下载照样经 Mac 的代理；板子没联网时开机时间会回到 2000 年，HTTPS 下载会报证书无效，先用 Mac 的时间校准：`ssh sunrise@192.168.127.10 "sudo date -u -s '$(date -u '+%F %T')'"`。
- CPU 是 8 个 A55 小核，单核慢。实测每个 5 ms 控制周期里：控制逻辑约 0.15 ms，仿真推进约 3.9 ms（几乎都是碰撞计算），遥控逆解 2–3.6 ms（末端 / 目标锁定）。所以仿真模式下空闲也会偶尔超时，仿真加遥控时超时很多，跑 `pi_probe.py` 功能都正常。真机不跑仿真，但遥控时逆解加串口收发能不能在 5 ms 内做完，要插上 USB2CAN 实测。
- 服务启动约 6 s（树莓派约 4 s）。
- 标定数据（`data/pi/` 里的限位、速度）还没从树莓派拷过来，现在用的是出厂默认配置，上真机前要拷。

## 常用命令

```bash
mamba activate cine
python scripts/check_model.py      # 基准点、逆解、重力力矩自检
scripts/use_board.sh rdk           # 选主控板（rdk / pi / p7），不带参数显示当前的
scripts/sync.sh                    # 把代码同步到树莓派（rsync --delete，不碰 data/）
scripts/pi_env.sh                  # 在树莓派上建好或更新 cine 环境（下载经 Mac 的代理）
scripts/pi_run.sh python scripts/check_model.py   # 在树莓派上运行一条命令
scripts/pi_service.sh start sim   # 在树莓派后台启动服务（stop / status / log）；未使能才会停或重启，见规矩 13
scripts/code_rev.sh                # 当前代码版本（HEAD + 未提交改动的哈希），sync.sh 写到树莓派的 .code_rev
python scripts/pi_probe.py --traj # 从 Mac 连树莓派：遥控、轨迹、暂停继续、失能

# 没有主控板时在 Mac 上跑仿真（规矩 8 的例外）
mamba create -y -n cine-pi python=3.12 && mamba install -y -n cine-pi -c conda-forge pinocchio=3.8.0
mamba run -n cine-pi python -m pip install -e ".[pi]"          # 只建一次
mamba run -n cine-pi python -m pi.service --driver sim --host 127.0.0.1 --port 8000   # 终端 1（P7：在另一个工作目录里加 --arm p7）
scripts/use_board.sh pi 127.0.0.1                               # 网页连本机（换回板子：scripts/use_board.sh rdk default）
python -m computer.service                                      # 终端 2，cine 环境，打开 http://localhost:8001
NO_PROXY=127.0.0.1,localhost mamba run -n cine-pi python -c 'import asyncio, scripts.pi_probe as p; p.BASE = "127.0.0.1:8000"; asyncio.run(p.main(True))'   # 可选：自动跑遥控、轨迹、暂停继续、失能

# 启动器：平时用它，不用手敲下面这些
python -m computer.launcher       # reBot_cine App：控制面板（树莓派连接、服务模式、机械臂状态，启停、同步）+ 控制台窗口
scripts/make_app.sh                # 生成 ~/Applications/reBot_cine.app（双击即用）

# 网页控制台（阶段 3）
cd computer/web && npm install && npm run build && cd ../..   # 第一次，或改了网页代码后
python -m computer.service         # Mac 本地服务，打开 http://localhost:8001（Ctrl-C 停止）
claude mcp add --transport http rebot-cine http://localhost:8001/mcp
# Claude Code 当中转时，在会话里说「循环：wait_for_message → 处理 → reply」
python scripts/gen_types.py        # 改了 shared/contracts 后重新生成网页类型
cd computer/web && npm run dev     # 开发时热更新，http://localhost:5173
```

网页代码结构：`src/theme/tokens.css` 是全部设计变量；`src/Layout.tsx` 拼装各块界面（`src/ui/`）；连接、按钮能不能点、摇杆换算和手柄这些逻辑在 `src/logic/`，不写在界面组件里。`src/contracts.ts` 是生成的，不手改。

夹爪（2026-12-06，用户要求 P7 配套夹爪的「张开 / 夹紧」按钮，代码待真机验收）：顶部手推旁手动控制。`gripper_open` 无 payload；`gripper_close` 使用 `GripperClosePayload.closure`（0–1 有限数值，绝对闭合行程比例，不是力度），旧版无 payload 兼容为 1。只在持有控制权且 HOLD 时接受；RobotStatus 增加 `gripper_available`、`gripper_busy`（默认 false）。驱动报告能力，网页和执行器不按机械臂型号分支。P7 从 SDK 固件信息识别 G2 / G2L / G2P，张开目标分别 0.072 / 0.100 / 0.095 m（来自 SDK；其中 G2P 行程在 SDK 中标记 FIXME，尚待真机核对），目标开度为张开行程 × (1 − closure)，100% 夹紧目标为 0；未知型号、reBot 和仿真不支持，按钮禁用。驱动用 SDK 的独立 EEF CSP 接口，不改机械臂控制器；hardware.yaml 的 gripper.speed 为 m/s，current_threshold 为 SDK 原始电流阈值，初值 0.02 / 5.0，待实测。SDK 的 mm 换算只在驱动边界。请求由服务命令线程执行，网络等待不占用执行器锁；准备后再次检查控制连接和 HOLD，发送期间禁止其他控制命令及遥控，故障抱闸仍正常工作。成功只表示指令被接受，不表示已经夹住物体；没有夹爪实测开度或夹持检测，不联动轨迹，不改夹爪几何和碰撞模型。

Mac 服务同时提供 `/mcp`（AI 编排工具，streamable HTTP）和 `/ws/events`（`shared/contracts/events.py` 的 LocalEvent 变更通知）。AI 工具不发送运动命令；工程编辑自动保存，网页保留撤销历史。

AI 对话和轮次由 `computer/ai/conversation.py` 管理，数据约定在 `shared/contracts/chat.py`；`data/computer/ai_chat.json` 是所有网页共用的对话记录。`/api/ai/` 提供读取、发消息、停止、清空接口；LocalEvent 增加对话和轮次通知。同一轮改动一次撤销，等待及处理中锁定上下文工程和本轮改过的工程。

AI 操作提案由 `computer/ai/proposals.py` 管理，约定在 `shared/contracts/proposal.py`。Mac 只读状态、编排并保存预览轨迹，绝不发送控制命令；指定网页原子领取卡片后用原有 `run` 执行，结果回报到 `/api/ai/proposals/{id}/result`。

内置助手在 `computer/ai/agent.py`：key 放 `data/computer/ai_secrets.json` 的 `deepseek_api_key`，或环境变量 `DEEPSEEK_API_KEY`（优先）。不输出密钥。模型、brain 和 base_url 在 `data/computer/ai_settings.json` 修改，重启 Mac 服务生效；有 key 默认 deepseek，无 key 强制 relay。工具函数和参数目录由 `computer/ai/registry.py` 统一提供给 MCP 和内置助手。只读 `GET /api/ai/brain` 返回 brain、model、has_key。

录像（2026-12-06 加，待验收）：数据线模式下 Ace Pro 2 不能机内录，改在 Mac 上录。监视器标题栏「录制」按钮，只做手动开始、停止，不跟轨迹联动，不录声音。Mac 服务 `computer/service/recorder.py` 用 ffmpeg（AVFoundation 取 1080p30，VideoToolbox H.264 25 Mbps）录当前选中的 Mac 摄像头到 `data/computer/recordings/`；约定在 `shared/contracts/record.py`，接口 `GET /api/record`、`POST /api/record/start|stop`。同时只录一路；两台相机按设备绑定机械臂等做双臂时再定。启动 Mac 服务的程序要有 macOS 摄像头权限，否则开始录制时报「等不到画面」。实测相机在 1080p 下实际只给约 15 帧每秒，原因未查。

第 4 步移动工具复用 shared/planner/moves.py 做目标运动学和路径检查。约定增加 MoveToJointsPayload、MovePreview、移动目标与关键姿态 id；主控板 move_to_joints 与 move_to_keypose 共用 Executor.move_to，网页确认后执行，Mac 不发命令。

2026-12-06 双 P7 网络实测（只读）：交换机上右臂 `192.168.25.201`、左臂 `192.168.25.202`，两台的 8000 控制台服务和 50071 SDK 可达，均为 DISABLED、无故障。SDK GetRuntimeInfo 报右臂末端 G2P、eef_dof=1，左臂末端 none、eef_dof=0。电脑有线口需要同网段地址；本次只临时增加 192.168.25.100/24，未改持久网络配置。SDK 只读直连时需绕过 HTTP 代理。未下发任何运动指令，未更新或重启两台服务。

夹爪部署与验证（2026-12-06）：右臂 192.168.25.201 已部署六个后端文件，保留板上的其他更新；部署版本 7189250b183535675ccbc932593f5253a494c2a4+46c9d069+gripper.4b4c64f5。先按现有状态机回停放位并失能，备份后停服务、局部 rsync、校验哈希并启动 real。随后通过 /ws/control 实际执行一次 gripper_close，返回成功，SDK 三次读数均为 0 mm、末端错误码 0，最后恢复 DISABLED 并释放控制权。网页已连通，顶部「夹爪」的「张开 / 夹紧」均走该命令通道；需持有控制权且 HOLD。张开未做真机动作验收，G2P 95 mm 行程仍待核对。备份、补丁与验证记录在 data/computer/deploy/right-gripper/（不进 git）。电脑临时增加 192.168.25.123/24，并给右臂 .201 设置 src=.123 的主机路由以恢复连接；网络重连后可能需要重新配置。不保存 SSH 密码。

夹爪闭合程度（2026-12-06，用户要求）：控制台增加 20%、35%、50%、70%、100% 五档，默认 50%；选择不发命令，点击「夹紧」才执行，张开仍是全开。比例是相对全行程的绝对闭合位置，不是夹持力、增量或实际反馈。Driver.set_gripper 接收 closure 数值而非 opened 布尔值；后端校验有限值与 0–1 范围，前端类型通过 scripts/gen_types.py 生成。新网页发送显式 payload，旧后端会拒绝而非误执行全闭合；新后端兼容旧网页全闭合。新增比例档位待真机验收。

闭合程度接口已部署至右臂 .201（2026-12-06）：用户确认失能后按安全流程停服务，仅同步指定文件，保留板上双臂相关的 Track / ArmId 等导出。版本后缀 closure.54491aee；文件哈希、远端参数解析、网页构建和本地模拟 SDK 检查通过。最终服务为 DISABLED、无故障，网页已重连；本次未发送新的夹爪动作，百分比行程仍待实测。备份和部署记录位于 data/computer/deploy/right-gripper-ratio/（不进 git）。

夹爪滑块布局（2026-12-06，用户指定）：取代顶部按钮和五档下拉框，移至遥控模式栏总速度倍率下方。目标开度 0–100%、步长 1%，左夹紧右放开，默认目标 50% 并明确不是实测值。拖动仅预览，松开指针或调整键才发一次 gripper_close，closure=(100-opening)/100；取消、失焦不发，发送前仍复核控制权、HOLD，发送中禁用。复用已部署的比例接口，只需更新本机网页，无需重启机械臂服务。
