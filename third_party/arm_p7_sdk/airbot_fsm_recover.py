#!/usr/bin/env python3
"""自动识别机械臂错误状态并恢复。

- EMERGENCY_STOPPED -> set_arm_emergency_stop(False)
- UNKNOWN_ERROR     -> clear_error()
- 其他状态          -> 不操作

用法:
    python airbot_fsm_recover.py [--host HOST] [--port PORT]
"""
import argparse
import time

from arm_p7_sdk import AirbotClient


def main():
    parser = argparse.ArgumentParser(description="自动识别并恢复机械臂错误状态")
    parser.add_argument("--host", default="192.168.25.201")
    parser.add_argument("--port", type=int, default=50071)
    args = parser.parse_args()

    c = AirbotClient(host=args.host, port=args.port)
    try:
        s = c.get_service_state()
        print("当前 fsm_state:", s.fsm_state)
        if s.fsm_state == "EMERGENCY_STOPPED":
            print("检测到软急停状态，调用 set_arm_emergency_stop(False) 解除...")
            print("  result:", c.set_arm_emergency_stop(False))
        elif s.fsm_state == "UNKNOWN_ERROR":
            print("检测到未知错误状态，调用 clear_error() 清除...")
            print("  result:", c.clear_error())
        else:
            print("状态正常，无需清除")
        time.sleep(0.5)
        print("恢复后 fsm_state:", c.get_service_state().fsm_state)
    finally:
        c.close()


if __name__ == "__main__":
    main()
