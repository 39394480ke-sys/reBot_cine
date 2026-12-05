# Quickstart

## 一、网络连接

用网线连接机械臂，配置本机 IP 并验证连通性：
```
sudo ip addr add 192.168.25.100/24 dev enp7s0
ping -c 3 192.168.25.201
```
强制释放控制权，然后再归零
```
conda activate airbot && python /home/xinyun/github/hackathon/arm_p7_sdk-1.2.8-py3-none-any/airbot_estop_reset.py

arm-p7-sdk examples run airbot_example_return_zero --host 192.168.25.201 --port 50071
```
```
conda activate airbotpython
python /home/xinyun/github/hackathon/arm_p7_sdk-1.2.8-py3-none-any/airbot_keyboard_pose_estop.py
```

## 二、清除错误状态并归零

适用场景：机械臂因急停（`set_arm_emergency_stop(True)`）或异常进入错误状态，
归零示例报 `switch control state rejected by current FSM state` 时使用。

### 状态转换路径

FSM 有两种错误状态，**恢复方法不同，必须对症下药**：

| FSM 状态 | 触发原因 | 恢复方法 |
| --- | --- | --- |
| `EMERGENCY_STOPPED` | `set_arm_emergency_stop(True)` 软急停 | `set_arm_emergency_stop(False)` |
| `UNKNOWN_ERROR` | 其他异常（如硬件故障、轨迹超限等） | `clear_error()` |

```
EMERGENCY_STOPPED ──set_arm_emergency_stop(False)──> IDLE ──switch_controller(planning)──> planning_control
UNKNOWN_ERROR     ──clear_error()─────────────────> IDLE ──switch_controller(planning)──> planning_control
```

> **关键区别**：`clear_error()` 只能清 `UNKNOWN_ERROR`，对 `EMERGENCY_STOPPED` 会报
> `CallClearError failed: fsm state is not UNKNOWN_ERROR`；
> 反之 `set_arm_emergency_stop(False)` 用于解除软急停。
> **先查 `get_service_state().fsm_state`，再选对应恢复方法。**

### 一键恢复并归零（自动识别状态，推荐）

调用 `airbot_fsm_recover.py` 自动识别并恢复错误状态，再执行归零：

```bash
conda activate airbot && python /home/xinyun/github/hackathon/arm_p7_sdk-1.2.8-py3-none-any/airbot_fsm_recover.py && arm-p7-sdk examples run airbot_example_return_zero --host 192.168.25.201 --port 50071
```

也可指定其他主机端口：

```bash
python airbot_fsm_recover.py --host 192.168.25.201 --port 50071
```

### 分步执行（便于排错）

```bash
conda activate airbot

# 1. 先查当前 FSM 状态，确定走哪条恢复路径
python airbot_check_fsm.py --host 192.168.25.201 --port 50071

# 2. 自动识别并恢复（EMERGENCY_STOPPED -> set_arm_emergency_stop(False)，
#    UNKNOWN_ERROR -> clear_error()，其他状态不操作）
python airbot_fsm_recover.py --host 192.168.25.201 --port 50071

# 3. 再执行归零
arm-p7-sdk examples run airbot_example_return_zero --host 192.168.25.201 --port 50071
```

### 常见错误对照

| 现象 | 原因 | 解决 |
| --- | --- | --- |
| `switch control state rejected by current FSM state` | FSM 处于错误状态 | 先查 `fsm_state`，按上表选恢复方法 |
| `CallClearError failed: fsm state is not UNKNOWN_ERROR` | 对 `EMERGENCY_STOPPED` 误用 `clear_error()` | 改用 `set_arm_emergency_stop(False)` |
| `ConnectionError: Timeout connecting to 192.168.25.201:50071` | 本机缺少 25 网段 IP，路由走错网卡 | `sudo ip addr add 192.168.25.100/24 dev enp7s0` |
| `EnvironmentNameNotFound: airbotpython` | `conda activate airbot` 与下一条命令被拼成一行 | 用换行或 `&&` 分隔 |
| `acquire_control` 返回 False（`RESOURCE_EXHAUSTED`） | 控制权被其他客户端占用 | 协调后释放，或等待旧租约过期 |

### 注意事项

- `set_arm_emergency_stop(False)` 和 `clear_error()` 都不需要控制权租约，可在错误状态下直接调用。
- 归零示例内部会自行 `acquire_control` + `switch_controller(planning)`，无需手动获取控制权。
- 控制权是限时独占租约，归零示例结束时会自动 `release_control`，无需手动释放。
- 急停（`set_arm_emergency_stop(True)`）会让 FSM 进入 `EMERGENCY_STOPPED`，并失效当前 servo session 和控制权租约，是强制操作，需确认现场安全。
- **不要对 `EMERGENCY_STOPPED` 调用 `clear_error()`**，会报 `fsm state is not UNKNOWN_ERROR`。
