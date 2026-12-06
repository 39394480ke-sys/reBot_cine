"""Run on board over SSH stdio: python -m pi.service.turntable.

EOF, invalid input, expired heartbeat, serial errors and handled signals all stop the servo.
The process never starts the P7 service. No network port is exposed.
"""
import os
import selectors
import signal
import sys
import time
from pi.executor.turntable import TurntableExecutor
from shared.contracts.turntable import TurntableCommand, TurntableStatus


def main():
    executor = TurntableExecutor()
    selector = selectors.SelectSelector()
    buffer = b''
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        executor.open()
        selector.register(sys.stdin.fileno(), selectors.EVENT_READ)
        next_status = 0
        while True:
            if selector.select(.025):
                chunk = os.read(sys.stdin.fileno(), 4096)
                if not chunk:
                    break
                buffer += chunk
                if len(buffer) > 8192:
                    raise RuntimeError('指令积压，停止转盘')
                commands = []
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n',1)
                    commands.append(TurntableCommand.model_validate_json(line))
                # Do not replay stale intermediate speed changes after a network stall.
                if commands:
                    executor.command(commands[-1])
            if time.monotonic() >= next_status:
                print(executor.status().model_dump_json(), flush=True)
                next_status = time.monotonic()+.1
    except (Exception, KeyboardInterrupt) as exc:
        # Stop before reporting a failure to the network client.
        try:
            executor.close()
        except Exception as stop_exc:
            exc = stop_exc
        print(TurntableStatus(connected=False,error=str(exc) or '转盘连接已停止').model_dump_json(),flush=True)
        return 1
    finally:
        executor.close()
        selector.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
