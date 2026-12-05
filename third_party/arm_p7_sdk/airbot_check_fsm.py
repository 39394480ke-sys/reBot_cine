#!/usr/bin/env python3
"""查询机械臂当前 FSM 状态。

用法:
    python airbot_check_fsm.py [--host HOST] [--port PORT]
"""
import argparse

from arm_p7_sdk import AirbotClient


def main():
    parser = argparse.ArgumentParser(description="查询机械臂 FSM 状态")
    parser.add_argument("--host", default="192.168.25.201")
    parser.add_argument("--port", type=int, default=50071)
    args = parser.parse_args()

    c = AirbotClient(host=args.host, port=args.port)
    try:
        s = c.get_service_state()
        print("fsm_state:", s.fsm_state)
    finally:
        c.close()


if __name__ == "__main__":
    main()
