#!/usr/bin/env python3
"""Standalone, unloaded STS3215 bench test using the unmodified Feetech SDK."""
import argparse
import json
import math
from pathlib import Path
import signal
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor/FTServo_Python"))


def arguments():
    p = argparse.ArgumentParser(description="STS3215 空载测试；默认只读，不改 ID/模式/EEPROM")
    p.add_argument("--port", required=True, help="例如 /dev/ttyUSB0 或 /dev/serial/by-id/…")
    p.add_argument("--baud", type=int, default=1000000)
    p.add_argument("--id", type=int, default=1)
    p.add_argument("action", choices=("read", "scan", "jog"), nargs="?", default="read")
    p.add_argument("--delta-deg", type=float, default=5.0, help="jog 相对当前位置偏移，最大 ±15°")
    a = p.parse_args()
    if not 1 <= a.id <= 253:
        p.error("ID 必须是 1–253，禁止广播控制")
    if not math.isfinite(a.delta_deg) or not 0.1 <= abs(a.delta_deg) <= 15:
        p.error("偏移必须是有限数，绝对值 0.1–15°")
    return a


def main():
    args = arguments()
    try:
        from scservo_sdk import PortHandler, COMM_SUCCESS
        from scservo_sdk.sms_sts import (
            sms_sts, SMS_STS_MODE, SMS_STS_TORQUE_ENABLE,
            SMS_STS_MIN_ANGLE_LIMIT_L, SMS_STS_MAX_ANGLE_LIMIT_L,
            SMS_STS_PRESENT_VOLTAGE, SMS_STS_PRESENT_TEMPERATURE,
        )
    except ModuleNotFoundError as e:
        raise RuntimeError("缺少依赖；在项目根目录执行 python -m pip install -e '.[sts3215]'") from e

    port = PortHandler(args.port)
    sdk = sms_sts(port)
    touched = False
    cleanup_failed = False

    def checked(result):
        *values, comm, error = result
        if comm != COMM_SUCCESS:
            raise RuntimeError(sdk.getTxRxResult(comm))
        if error:
            raise RuntimeError(f"舵机错误 {error}: {sdk.getRxPacketError(error)}")
        return values[0] if len(values) == 1 else values

    def read1(address):
        return checked(sdk.read1ByteTxRx(args.id, address))

    def read2(address):
        return checked(sdk.read2ByteTxRx(args.id, address))

    try:
        if not port.setBaudRate(args.baud):
            raise RuntimeError("串口打开失败或波特率不支持")
        # Bound host writes as well as the SDK's receive timeout.
        port.ser.write_timeout = 0.5
        if args.action == "scan":
            found = []
            for sid in range(1, 254):
                model, comm, error = sdk.ping(sid)
                if comm == COMM_SUCCESS:
                    found.append(sid)
                    print(f"ID={sid} model={model} error={error}", flush=True)
            if not found:
                raise RuntimeError("没有回应；检查独立电源、TTL 接口、USB 路由、波特率")
            return

        model = checked(sdk.ping(args.id))
        pos, speed = checked(sdk.ReadPosSpeed(args.id))
        info = dict(id=args.id, model=model, position_raw=pos, speed_raw=speed,
                    mode=read1(SMS_STS_MODE), torque=read1(SMS_STS_TORQUE_ENABLE),
                    voltage_V=round(read1(SMS_STS_PRESENT_VOLTAGE) / 10, 1),
                    temperature_C=read1(SMS_STS_PRESENT_TEMPERATURE),
                    min_position=read2(SMS_STS_MIN_ANGLE_LIMIT_L),
                    max_position=read2(SMS_STS_MAX_ANGLE_LIMIT_L))
        print(json.dumps(info, ensure_ascii=False, indent=2), flush=True)
        if args.action == "read":
            return
        # Only a small relative movement in an already configured position mode.
        if info['mode'] != 0:
            raise RuntimeError("当前不是位置模式 0；本工具不自动修改模式")
        if abs(speed) > 2:
            raise RuntimeError("舵机还在运动，请停稳后测试")
        if not 9 <= info['voltage_V'] <= 12.6 or info['temperature_C'] >= 60:
            raise RuntimeError("12V 版首测门限：电压应在 9–12.6V，温度低于 60°C")
        target = pos + round(args.delta_deg * 4096 / 360)
        low = max(32, info['min_position'])
        high = min(4063, info['max_position'])
        if not low <= pos <= high or not low <= target <= high:
            raise RuntimeError("当前位置或目标靠近限位/单圈边界；不跨零，改方向或先卸载调整")
        print(f"空载相对移动 {args.delta_deg:+g}°: {pos} → {target}；完成后卸力", flush=True)
        touched = True
        # Clear any stale target before enabling torque. Never jump to absolute 2048.
        checked(sdk.WritePosEx(args.id, pos, 5, 5))
        checked(sdk.write1ByteTxRx(args.id, SMS_STS_TORQUE_ENABLE, 1))
        checked(sdk.WritePosEx(args.id, target, 5, 5))
        deadline = time.monotonic() + 40
        stable = 0
        while time.monotonic() < deadline:
            actual, speed = checked(sdk.ReadPosSpeed(args.id))
            stable = stable + 1 if abs(actual - target) <= 4 and abs(speed) <= 2 else 0
            if stable >= 3:
                print(f"到位：{actual}，误差 {actual-target} counts", flush=True)
                break
            if read1(SMS_STS_PRESENT_TEMPERATURE) >= 60:
                raise RuntimeError("温度达到首测停止门限 60°C")
            time.sleep(0.1)
        else:
            raise RuntimeError("40 秒未到位；检查负载、阻挡、供电和实际速度单位")
    finally:
        if touched and port.is_open:
            try:
                checked(sdk.write1ByteTxRx(args.id, SMS_STS_TORQUE_ENABLE, 0))
                print("已卸力；这套测试仅用于固定好的空载舵机。", flush=True)
            except Exception as e:
                cleanup_failed = True
                print(f"无法确认卸力：{e}。请立即断开舵机 12V 电源。", file=sys.stderr)
        if port.is_open:
            port.closePort()
        if cleanup_failed:
            raise RuntimeError("卸力未确认，测试失败")


if __name__ == "__main__":
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    try:
        main()
    except KeyboardInterrupt:
        print("测试已中断。", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        print(f"失败：{exc}", file=sys.stderr)
        sys.exit(1)
