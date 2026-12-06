"""Single owner of the STS3215 serial port; all SDK calls stay on the board.

The turntable turns at a speed set from the console, smoothly also at low speed (2026-12-06, measured
with smooth_test.py): multi-turn position mode, the target kept LEAD seconds ahead of the turntable
and sent again on every update (status, about 10 Hz); the servo runs its own speed-limited profile
toward it. The servo's wheel (velocity) mode only steps its speed by 50 raw and crawls stop-start
below 100, which is why it is not used. When the updates stop, the servo stops by itself within LEAD.

Multi-turn: both angle limits 0. The servo reports its position within one turn (0..4095) but counts
its goals across turns from power-up, so the count is restarted (calibrate-middle, then the zero
offset written back) before taking hold, and again when it has turned far while standing still.
"""
import math
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / 'vendor/FTServo_Python'))
from scservo_sdk import PortHandler
from scservo_sdk.sms_sts import sms_sts
from shared.contracts.turntable import TurntableStatus

PORT = '/dev/serial/by-id/usb-1a86_USB_Single_Serial_5B14031387-if00'
MAX_RAW_SPEED = 150  # steps/s at full slider (13.2°/s); positive = observed CW = increasing position
LEAD = 0.5  # s of travel the target is kept ahead
ACC = 5  # servo acceleration, 100 steps/s² a unit
TURN = 4096
GOAL_LIMIT = 28000  # the servo's goals reach ±30719
REBASE = 3 * TURN  # at rest this far from the restarted count: restart it again


def circular(a, b):
    """b − a, the short way round one turn."""
    return ((b - a + TURN // 2) % TURN) - TURN // 2


class TurntableDriver:
    def __init__(self):
        self.port = PortHandler(PORT)
        self.sdk = sms_sts(self.port)
        self.active = False
        self.original_lock = 1
        self.original_limits = (0, TURN - 1)
        self.speed = 0.0
        self.raw_speed = 0  # steps/s now commanded
        self.moving_speed = 0  # the last nonzero raw speed, for the stop
        self.count = 0  # unwrapped position in the servo's goal coordinates
        self.reading = 0
        self.stop_target = None
        self.note = None

    def check(self, result):
        *values, comm, error = result
        if comm or error:
            raise RuntimeError(f'舵机通信失败：{comm} / {error}')
        return values[0] if len(values) == 1 else values

    def read(self, address):
        return self.check(self.sdk.read1ByteTxRx(1, address))

    def write(self, address, value):
        self.check(self.sdk.write1ByteTxRx(1, address, value))

    def read2(self, address):
        return self.check(self.sdk.read2ByteTxRx(1, address))

    def write2(self, address, value):
        self.check(self.sdk.write2ByteTxRx(1, address, value))

    def open(self):
        self.port.setBaudRate(1000000)
        self.port.ser.exclusive = True
        self.port.ser.write_timeout = .3
        if self.check(self.sdk.ping(1)) != 777:
            raise RuntimeError('当前串口不是已验证的 STS3215')
        if self.read(33) != 0 or self.read(40) != 0:
            raise RuntimeError('请先停止其他舵机程序，恢复位置模式并卸力')
        self.original_lock = self.read(55)
        limits = (self.read2(9), self.read2(11))
        self.original_limits = limits if limits != (0, 0) else (0, TURN - 1)  # (0, 0): left by a crash
        self.status()

    # ── turn count ──
    def _restart_turns(self):
        """Torque must be off. Afterwards the goal coordinates match the reading (within one turn)."""
        offset = self.read2(31)
        before, _ = self.check(self.sdk.ReadPosSpeed(1))
        self.write(55, 0)
        try:
            self.write(40, 128)  # calibrate-middle: restarts the count, moves the zero
        finally:
            time.sleep(.05)
            self.write2(31, offset)  # the zero back
        if self.read2(31) != offset:
            raise RuntimeError('舵机零点偏移没有写回，请检查舵机')
        now, _ = self.check(self.sdk.ReadPosSpeed(1))
        if abs(circular(before, now)) > 20:
            raise RuntimeError(f'重置圈数时读数变了：{before} → {now}')
        self.reading = self.count = now

    def _take_hold(self):
        self.write(40, 0)
        self._restart_turns()
        self.write2(9, 0)
        self.write2(11, 0)
        self.write(33, 0)
        if self.read(33) != 0:
            raise RuntimeError('无法进入位置模式')
        self.check(self.sdk.WritePosEx(1, self.count, MAX_RAW_SPEED, ACC))  # the goal first: torque on drives to it
        self.write(40, 1)
        self.stop_target = self.count

    # ── commands ──
    def set_speed(self, value):
        if not math.isfinite(value) or not -1 <= value <= 1:
            raise ValueError('速度比例越界')
        if not self.active and value == 0:
            self.speed = 0.0
            return
        if not self.active:
            self.active = True  # cleanup must run even if a write acknowledgement is lost
            self._take_hold()
        raw = round(value * MAX_RAW_SPEED)
        if raw != self.raw_speed:
            if raw:
                self.moving_speed = raw
                self.stop_target = None
            else:  # stop: just past where it can brake to from this speed
                v = self.moving_speed
                self.stop_target = round(self.count + math.copysign(v * v / (2 * ACC * 100), v))
            self.raw_speed = raw
            self.speed = value
            self._steer()
        self.speed = value

    def _steer(self):
        if not self.active:
            return
        if self.raw_speed:
            target, speed = self.count + self.raw_speed * LEAD, abs(self.raw_speed)
        else:
            target, speed = self.stop_target, max(abs(self.moving_speed), 1)
        # the servo's goals end at about ±7.5 turns: it slows down to the end and stays there
        self.note = '已连续转了约 7 圈，到舵机上限；回中停下后会自动重新计圈' if abs(target) > GOAL_LIMIT else None
        target = max(-GOAL_LIMIT, min(GOAL_LIMIT, target))
        self.check(self.sdk.WritePosEx(1, int(round(target)), int(speed), ACC))

    def status(self):
        position, speed = self.check(self.sdk.ReadPosSpeed(1))
        self.count += circular(self.reading, position)
        self.reading = position
        voltage = self.read(62) / 10
        temperature = self.read(63)
        if not 9 <= voltage <= 12.6 or temperature >= 60:
            raise RuntimeError('舵机电压或温度超出首测范围')
        if self.active:
            if not self.raw_speed and abs(speed) <= 2 and abs(self.count - self.reading) >= REBASE:
                self._take_hold()  # at rest and turned far: restart the count, torque off for a moment
            else:
                self._steer()
        return TurntableStatus(connected=True, speed=self.speed, position=position * 2 * math.pi / TURN,
                               voltage=voltage, temperature=temperature, error=self.note)

    def close(self):
        errors = []
        if self.port.is_open:
            if self.active:
                for action in (lambda: self.check(self.sdk.WritePosEx(1, int(self.count), 50, ACC)),
                               lambda: time.sleep(.3),
                               lambda: self.write(40, 0), lambda: self.write(55, 0), lambda: self.write(33, 0),
                               lambda: self.write2(9, self.original_limits[0]),
                               lambda: self.write2(11, self.original_limits[1]),
                               lambda: self.write(55, self.original_lock)):
                    try:
                        action()
                    except Exception as exc:
                        errors.append(str(exc))
                try:
                    time.sleep(.1)
                    _, speed = self.check(self.sdk.ReadPosSpeed(1))
                    if self.read(33) != 0 or self.read(40) != 0 or abs(speed) > 2:
                        errors.append('停止/恢复状态未确认')
                except Exception as exc:
                    errors.append(str(exc))
            self.port.closePort()
        self.active = False
        if errors:
            raise RuntimeError('无法确认舵机停止，请断开舵机电源：' + '; '.join(errors))
