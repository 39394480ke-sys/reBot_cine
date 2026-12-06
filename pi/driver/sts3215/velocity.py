"""Single owner of the STS3215 serial port; all SDK calls stay on the board."""
import math
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / 'vendor/FTServo_Python'))
from scservo_sdk import PortHandler
from scservo_sdk.sms_sts import sms_sts
from shared.contracts.turntable import TurntableStatus

PORT = '/dev/serial/by-id/usb-1a86_USB_Single_Serial_5B14031387-if00'
MAX_RAW_SPEED = 150  # bench-verified low-speed range; positive = observed CW


class TurntableDriver:
    def __init__(self):
        self.port = PortHandler(PORT)
        self.sdk = sms_sts(self.port)
        self.active = False
        self.original_lock = 1
        self.speed = 0.0
        self.last_raw = None

    def check(self, result):
        *values, comm, error = result
        if comm or error:
            raise RuntimeError(f'舵机通信失败：{comm} / {error}')
        return values[0] if len(values) == 1 else values

    def read(self, address):
        return self.check(self.sdk.read1ByteTxRx(1, address))

    def write(self, address, value):
        self.check(self.sdk.write1ByteTxRx(1, address, value))

    def open(self):
        self.port.setBaudRate(1000000)
        self.port.ser.exclusive = True
        self.port.ser.write_timeout = .3
        if self.check(self.sdk.ping(1)) != 777:
            raise RuntimeError('当前串口不是已验证的 STS3215')
        if self.read(33) != 0 or self.read(40) != 0:
            raise RuntimeError('请先停止其他舵机程序，恢复位置模式并卸力')
        self.original_lock = self.read(55)
        self.status()

    def set_speed(self, value):
        if not math.isfinite(value) or not -1 <= value <= 1:
            raise ValueError('速度比例越界')
        if not self.active and value == 0:
            self.speed = 0.0
            return
        if not self.active:
            self.active = True  # cleanup must run even if a write acknowledgement is lost
            self.write(40, 0)
            self.write(55, 0)
            self.write(33, 1)
            if self.read(33) != 1:
                raise RuntimeError('无法进入速度模式')
            self.check(self.sdk.WriteSpec(1, 0, 5))
            self.write(40, 1)
        raw = round(value * MAX_RAW_SPEED)
        if raw != self.last_raw:
            self.check(self.sdk.WriteSpec(1, raw, 5))
            self.last_raw = raw
        self.speed = value

    def status(self):
        position, speed = self.check(self.sdk.ReadPosSpeed(1))
        voltage = self.read(62) / 10
        temperature = self.read(63)
        if not 9 <= voltage <= 12.6 or temperature >= 60:
            raise RuntimeError('舵机电压或温度超出首测范围')
        return TurntableStatus(connected=True, speed=self.speed,
                               position=(position % 4096)*2*math.pi/4096,
                               voltage=voltage, temperature=temperature)

    def close(self):
        errors = []
        if self.port.is_open:
            if self.active:
                for action in (lambda:self.check(self.sdk.WriteSpec(1,0,5)),
                               lambda:self.write(40,0), lambda:self.write(55,0),
                               lambda:self.write(33,0), lambda:self.write(55,self.original_lock)):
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
            raise RuntimeError('无法确认舵机停止，请断开舵机电源：'+'; '.join(errors))
