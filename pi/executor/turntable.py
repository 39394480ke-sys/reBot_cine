"""Independent turntable lease; no P7 joint control or existing executor imports."""
import secrets
import time
from pi.driver.sts3215.velocity import TurntableDriver
from shared.contracts.turntable import TurntableCommand


class TurntableExecutor:
    TIMEOUT = .6

    def __init__(self):
        self.driver = TurntableDriver()
        self.tokens = {}
        self.last_command = time.monotonic()
        self.seq = -1

    def open(self):
        self.driver.open()

    def command(self, command: TurntableCommand):
        now = time.monotonic()
        if command.seq <= self.seq or now - self.tokens.get(command.token, -100) > self.TIMEOUT:
            raise RuntimeError('控制指令过期，请重新连接转盘')
        self.seq = command.seq
        self.last_command = now
        self.driver.set_speed(command.speed)

    def status(self):
        now = time.monotonic()
        if self.driver.speed and now - self.last_command > self.TIMEOUT:
            raise RuntimeError('控制心跳中断，转盘已请求停止')
        self.tokens = {k:v for k,v in self.tokens.items() if now-v <= self.TIMEOUT}
        token = secrets.token_hex(12)
        self.tokens[token] = now
        return self.driver.status().model_copy(update={'token':token})

    def close(self):
        self.driver.close()
