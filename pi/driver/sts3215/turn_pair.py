#!/usr/bin/env python3
"""Explicit unloaded CCW/CW revolution pair, measured with unwrapped feedback."""
import argparse
import json
from pathlib import Path
import signal
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / 'vendor/FTServo_Python'))
from scservo_sdk import PortHandler
from scservo_sdk.sms_sts import sms_sts


def run(port_name, sid, ccw_sign, degrees=360):
    target_counts = round(degrees * 4096 / 360)
    port = PortHandler(port_name)
    sdk = sms_sts(port)
    touched = False
    original_lock = None
    results = []

    def check(result):
        *data, comm, error = result
        if comm or error:
            raise RuntimeError(f'通信={comm} 舵机错误={error}: {sdk.getTxRxResult(comm)}')
        return data[0] if len(data) == 1 else data

    def r1(addr):
        return check(sdk.read1ByteTxRx(sid, addr))

    def w1(addr, value):
        check(sdk.write1ByteTxRx(sid, addr, value))

    def velocity(value):
        check(sdk.WriteSpec(sid, value, 5))

    def state():
        return check(sdk.ReadPosSpeed(sid))

    def stop():
        velocity(0)
        until = time.monotonic() + 3
        while time.monotonic() < until:
            p, v = state()
            if abs(v) <= 2:
                time.sleep(.15)
                p, v = state()
                if abs(v) <= 2:
                    return p
            time.sleep(.02)
        raise RuntimeError('速度归零未确认')

    try:
        if not port.setBaudRate(1000000):
            raise RuntimeError('无法打开串口')
        port.ser.write_timeout = .5
        model = check(sdk.ping(sid))
        start, speed = state()
        original_lock = r1(55)
        if model != 777 or r1(33) != 0 or r1(40) != 0 or abs(speed) > 2:
            raise RuntimeError('预检不符：要求已确认型号 777、位置模式、卸力且静止')
        if not 90 <= r1(62) <= 126 or r1(63) >= 60:
            raise RuntimeError('电压或温度不满足首测条件')
        print(json.dumps(dict(event='start',position=start,mode=0,torque=0)),flush=True)
        touched = True
        w1(40, 0)
        w1(55, 0)
        w1(33, 1)
        if r1(33) != 1:
            raise RuntimeError('轮式模式写入未生效')
        velocity(0)
        w1(40, 1)

        for label, direction in [('ccw', ccw_sign), ('cw', -ccw_sign)]:
            previous, _ = state()
            total = 0
            started = time.monotonic()
            last_tick = started
            last_progress = started
            last_report = started
            window_start = started
            window_total = 0
            raw = 5
            gain = None
            velocity(direction * raw)
            print(json.dumps(dict(event='turn',direction=label,sign=direction)),flush=True)
            while total < target_counts - 3:
                time.sleep(.02)
                now = time.monotonic()
                if now - last_tick > .3:
                    raise RuntimeError('控制反馈间隔过长')
                position, measured_speed = state()
                delta = (position - previous + 2048) % 4096 - 2048
                previous = position
                last_tick = now
                advance = delta * direction
                if abs(delta) > 256 or advance < -8:
                    raise RuntimeError('位置反馈跳变或旋转方向不符')
                total += advance
                if advance > 0:
                    last_progress = now
                if now - started > 150 or now - last_progress > 5:
                    raise RuntimeError('运动超时或堵转')
                if total > target_counts + 24:
                    raise RuntimeError('超过一圈允许余量')
                if now - window_start >= 1:
                    rate = (total - window_total) / (now - window_start)
                    if rate > 512:
                        raise RuntimeError('实际转速超过首测上限 45°/s')
                    if rate >= 2:
                        estimate = rate / raw
                        gain = estimate if gain is None else .5 * gain + .5 * estimate
                    desired = min(120, max(8, (target_counts-total)*1.2))
                    new_raw = min(150, max(1, round(desired/gain))) if gain else min(40,raw*2)
                    if new_raw != raw:
                        raw = new_raw
                        velocity(direction * raw)
                    window_start, window_total = now, total
                    if r1(63) >= 60 or not 90 <= r1(62) <= 126:
                        raise RuntimeError('温度或电压异常')
                if now - last_report >= 5:
                    print(json.dumps(dict(event='progress',direction=label,degrees=round(total*360/4096,2),speed_raw=raw)),flush=True)
                    last_report = now
            final = stop()
            total += ((final-previous+2048)%4096-2048)*direction
            result = dict(direction=label,counts=total,degrees=round(total*360/4096,3),position=final)
            results.append(result)
            print(json.dumps(dict(event='complete',**result)),flush=True)
            if abs(total - target_counts) > 16:
                raise RuntimeError('停稳后一圈误差超过 1.41°，不继续下一方向')
            time.sleep(1)
        return results
    finally:
        if port.is_open and touched:
            failures = []
            for name, action in [('stop',lambda:velocity(0)),('torque_off',lambda:w1(40,0)),
                                 ('unlock',lambda:w1(55,0)),('position_mode',lambda:w1(33,0)),
                                 ('restore_lock',lambda:w1(55,original_lock))]:
                try:
                    action()
                except Exception as exc:
                    failures.append(f'{name}: {exc}')
            try:
                p, v = state()
                mode, torque = r1(33), r1(40)
                print(json.dumps(dict(event='restored',position=p,speed=v,mode=mode,torque=torque,failures=failures)),flush=True)
                if mode != 0 or torque != 0 or abs(v) > 2:
                    failures.append('恢复状态不符')
            except Exception as exc:
                failures.append(str(exc))
            port.closePort()
            if failures:
                raise RuntimeError('无法确认停车/恢复，请断开舵机电源：'+str(failures))
        elif port.is_open:
            port.closePort()


if __name__ == '__main__':
    p = argparse.ArgumentParser(description='执行空载逆时针一圈、顺时针一圈；会临时切换轮式模式')
    p.add_argument('--port',required=True)
    p.add_argument('--id',type=int,default=1,choices=range(1,254))
    p.add_argument('--ccw-sign',type=int,choices=(-1,1),default=-1,
                   help='逆时针对应的编码器符号，用户实物确认当前安装为 -1')
    p.add_argument("--degrees", type=float, default=360)
    args=p.parse_args()
    if not 5 <= args.degrees <= 360:
        p.error("degrees must be 5–360")
    def interrupt(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupt)
    signal.signal(signal.SIGHUP,interrupt)
    try:
        run(args.port,args.id,args.ccw_sign,args.degrees)
    except (Exception,KeyboardInterrupt) as exc:
        print(f'失败：{exc}',file=sys.stderr)
        sys.exit(1)
