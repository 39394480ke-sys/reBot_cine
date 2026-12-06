# 转盘模型

一个达妙 4310 竖轴直驱的转盘，由单独一块 RDK X5（主控板 `turn`）控制。在 cine 里它就是"只有一个关节的机械臂"：
同一份 `pi/` 代码、同一个执行器，关节数由 RobotConfig 的 `joint_names`（只有 `joint1`）决定。

- `urdf/turntable.urdf`：三维视图和 Pinocchio 用。底座圆柱 Ø160 × 50 mm，转盘 Ø300 × 10 mm，边上一个橙色标记看转动。
  `tool0` 在转盘上表面中心（没有相机，相机选「无」，相机位置就是这一点）。
- `mjcf/turntable.xml`：仿真、遥控逆解和编排碰撞检查用，和 URDF 同尺寸。位置执行器 kp 30、kv 1.5、力矩 ±7 N·m（4310 峰值）。
  转盘没有抱闸，失能后可以自由转动，仿真里也一样（轴上没有阻尼，失能时还在转会靠惯性滑一段）。
- `defaults/robot_config.json`：出厂配置，calibrated 为 false。限位 ±12 rad（约 ±1.9 圈，见下），速度 1.5 rad/s、
  加速度 3、jerk 15，停放位 0。`payload_calib_q` 是数据约定要求的 8 个占位角度：**转盘不做负载校准**（竖轴，
  重力力矩为 0），网页上不要点「校准负载」。
- 碰撞检查：`shared/validation/collision.py` 的 `TURNTABLE`，没有部件对（转盘只在自己平面里转）。
- 电机参数：`pi/driver/real/turntable.yaml`（`RealDriver` 按 RobotConfig.mjcf 选这份，而不是 reBot 的 `hardware.yaml`）。

**尺寸、质量、增益全是占位值**，做出实物后按实物改（URDF 和 MJCF 一起改）。

## 能转几圈

4310 本身能无限转，限制在位置读数：MIT 模式下位置按电机的 PMAX 寄存器映射（出厂 12.5 rad），超过就回绕。
所以限位取 ±12 rad。motorbridge 0.5.6 在 PMAX 改大以后是否跟着用新的范围编码还没核对，先别改 PMAX。
要转更多圈，先确认这一点，再把 PMAX、URDF / MJCF 的限位和 robot_config 的 q_min / q_max 一起放大。
断电重启后电机读到的是它自己记的位置，转盘断电时被手转过多圈，上电后的角度要在网页上核对一下。

## 待实物确认

- USB2CAN 的串口路径（`turntable.yaml` 的 port，插上后换成 `/dev/serial/by-id/...`）、电机 ID（默认 0x01 / 反馈 0x11）。
- 零位：在转盘上定一个零位标记，读数填 `zero_offset`；正方向（俯视逆时针为正）。
- kp / kd：转盘加上实际负载后，保持不抖、启停不过冲。
- 限位、速度、加速度标定后经 `PUT /api/robot_config` 写进转盘板的 `data/pi/`，标为 calibrated（不进仓库），之后才能使能。
