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
        self.notice = None  # shown as the status error until the next accepted command

    def open(self):
        self.driver.open()

    def command(self, command: TurntableCommand):
        """A repeated or stale command (its token older than TIMEOUT, e.g. queued while the board was
        busy taking hold of the servo) is dropped, not an error: the next fresh one counts."""
        now = time.monotonic()
        if command.seq <= self.seq or now - self.tokens.get(command.token, -100) > self.TIMEOUT:
            return
        self.seq = command.seq
        self.driver.set_speed(command.speed)
        self.last_command = time.monotonic()  # after set_speed, which may block while taking hold
        self.notice = None

    def status(self):
        now = time.monotonic()
        if self.driver.speed and now - self.last_command > self.TIMEOUT:
            # no heartbeat: stop the turntable but keep the connection; a fresh command starts it again
            self.driver.set_speed(0.0)
            self.notice = '控制心跳中断，转盘已停；再拖滑条就会接着转'
        self.tokens = {k:v for k,v in self.tokens.items() if now-v <= self.TIMEOUT}
        token = secrets.token_hex(12)
        self.tokens[token] = now
        status = self.driver.status()
        return status.model_copy(update={'token': token, 'error': status.error or self.notice})

    def close(self):
        self.driver.close()
