"""Real arm: AIRBOT P7 through its own SDK (arm_p7_sdk, gRPC to the arm service on the P7's board).

Plan A (AGENTS.md 7b): we still plan, teleop and track; every control cycle the joint positions go
to the P7's Servo stream and the P7 closes the loop itself. Hand guiding is the P7's own gravity
compensation mode. The SDK is imported only in this directory. All hardware values are in
hardware.yaml next to this file.

- connect(): read only. A reader thread polls joint and motor state (the SDK reads are blocking
  network calls and must not hold up the 5 ms control loop); read() returns the latest copy.
- enable(): take the control lease and switch to servo control (the brakes open). Blocking,
  about 0.5 s, only from DISABLED.
- send(): q, dq set: the latest q goes to the Servo stream (latest wins, never blocks; dq and tau
  are not used, the P7 does its own feed-forward). q, dq empty: switch to the P7's gravity
  compensation in the background and drop commands until the switch is done; the next q switches
  back to servo control the same way.
- disable(): switch to idle (the brakes close and hold the arm where it is) and give the lease back.
- Faults (motor error codes, emergency stop, unknown error, collision, stale readings, a failed
  switch or a dead Servo stream) come back as JointState.errors; the executor then faults, and
  after acknowledging it goes back to DISABLED and enables again.
- direction, zero_offset: our joint = direction * (SDK angle - zero_offset).
"""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path

import numpy as np
import yaml

from shared.contracts import JointCommand, JointState, RobotConfig

from .. import Driver

log = logging.getLogger(__name__)

HARDWARE = Path(__file__).resolve().parent / "hardware.yaml"
FIRST_READ_TIMEOUT = 3.0  # s, the arm service must answer once by then
STALE = 0.1  # s without a fresh joint reading: an error
READ_PERIOD = 0.002  # s, pause between joint reads in the reader thread
SLOW_PERIOD = 0.1  # s, motor state (temperatures, error codes)
SWITCH_TIMEOUT_MS = 2000
BAD_FSM = {"UNKNOWN_ERROR": "未知错误", "EMERGENCY_STOPPED": "急停", "IN_COLLISION": "碰撞保护"}
# what the arm service should be in while we drive it
MODE_FSM = {"servo": "SERVO_CONTROL", "gravity": "GRAVITY_COMPENSATION"}


class AirbotP7Driver(Driver):
    is_sim = False

    def __init__(self, config: RobotConfig, hardware: Path = HARDWARE):
        hw = yaml.safe_load(hardware.read_text(encoding="utf-8"))
        self.host, self.port = str(hw["host"]), int(hw["port"])
        self.servo_speed = float(hw["servo_speed"])
        joints = hw["joints"]
        if [j["name"] for j in joints] != config.joint_names:
            raise ValueError("hardware joints must match RobotConfig.joint_names in order")
        self.n = len(joints)
        self.names = [j["name"] for j in joints]
        self.threshold = [float(j["current_threshold"]) for j in joints]
        self.direction = np.array([float(j["direction"]) for j in joints])
        self.zero_offset = np.array([float(j["zero_offset"]) for j in joints])
        if not np.all(np.isin(self.direction, (-1.0, 1.0))):
            raise ValueError("direction must be 1 or -1")
        self.client = None
        self.enabled = False
        self.mode: str | None = None  # "servo" or "gravity" once switched; None while switching
        self._lock = threading.Lock()
        self._latest: tuple[float, list, list, list] | None = None  # stamp, q, dq, tau (SDK units)
        self._motor_errors: list[str] = []
        self._errors: list[str] = []  # one-off errors since the last read()
        self._stop = threading.Event()
        self._reader: threading.Thread | None = None
        self._switching: threading.Thread | None = None

    # ---- connection -------------------------------------------------------------------------

    def connect(self) -> None:
        from arm_p7_sdk import AirbotClient  # only on the P7's board

        # the name must be unique on the arm service; a process that died may still hold its name for a while
        self.client = AirbotClient(host=self.host, port=self.port, client_name=f"reBot_cine-{os.getpid()}")
        self.enabled, self.mode = False, None
        self._stop.clear()
        self._reader = threading.Thread(target=self._read_loop, name="p7-reader", daemon=True)
        self._reader.start()
        t0 = time.monotonic()
        while self._latest is None:
            if time.monotonic() - t0 > FIRST_READ_TIMEOUT:
                self.close()
                raise RuntimeError(f"P7 没有回报关节状态（{self.host}:{self.port}，检查机械臂服务是否已启动，末端灯是否黄色常亮）")
            time.sleep(0.02)

    def close(self) -> None:
        self._stop.set()
        if self._reader is not None:
            self._reader.join(timeout=1.0)
            self._reader = None
        if self.client is None:
            return
        try:
            if self.enabled:
                self._switch_idle()
            self.client.release_control()
        except Exception as e:
            log.warning("P7 关闭时出错：%s", e)
        finally:
            try:
                self.client.close()  # AirbotClient.close is a property in SDK 1.2.8: reading it closes
            except TypeError:
                pass
            self.client = None
            self.enabled, self.mode = False, None

    # ---- enable / disable -------------------------------------------------------------------

    def enable(self) -> None:
        c = self.client
        bad = self._bad_fsm()
        if bad:
            raise RuntimeError(f"P7 处于{bad}，先在 P7 上清除后再使能")
        if not c.acquire_control():
            raise RuntimeError("拿不到 P7 的控制权（另一个程序在控制它？）")
        self._wait_switch()
        if not c.switch_controller(_controller("servo_control"), timeout_ms=SWITCH_TIMEOUT_MS):
            c.release_control()
            raise RuntimeError("P7 切不到伺服控制")
        if not c.set_arm_speed([self.servo_speed] * self.n):
            log.warning("P7 伺服速度上限没设上，用的是 SDK 默认值")
        with self._lock:
            self._errors.clear()
        self.mode = "servo"
        self.enabled = True

    def disable(self) -> None:
        self.enabled = False
        if self.client is None:
            return
        self._wait_switch()
        try:
            self._switch_idle()
        finally:
            self.mode = None
            self.client.release_control()

    def power_lost(self) -> bool:
        """The P7's emergency stop cuts the motors; it must be disabled and enabled again."""
        return self._fsm() == "EMERGENCY_STOPPED"

    # ---- control cycle ----------------------------------------------------------------------

    def send(self, cmd: JointCommand) -> None:
        if not self.enabled:
            return
        want = "gravity" if cmd.q is None else "servo"
        if self.mode != want:
            if self._switching is None:  # one switch at a time; commands are dropped meanwhile
                self.mode = None
                self._switching = threading.Thread(target=self._switch_to, args=(want,), name="p7-switch", daemon=True)
                self._switching.start()
            return
        if want == "gravity":
            return  # the P7 compensates gravity itself; our tau is not used
        from arm_p7_sdk import JointMoveOptions

        q = np.asarray(cmd.q) * self.direction + self.zero_offset
        ok = self.client.move_joint(q.tolist(), JointMoveOptions(eff=self.threshold, blocking=False))
        if not ok:
            self._error("P7 伺服指令没有发出去（伺服流断开或控制权丢失）")

    def read(self) -> JointState:
        with self._lock:
            latest = self._latest
            errors = self._motor_errors + self._errors
            self._errors = []
        now = time.monotonic()
        stamp, q, dq, tau = latest
        if now - stamp > STALE:
            errors.append(f"P7 关节状态 {now - stamp:.2f} s 没有更新")
        bad = self._bad_fsm()
        if bad:
            errors.append(f"P7 {bad}")
        fsm = self._fsm()
        if self.enabled and self.mode is not None and fsm is not None and fsm != MODE_FSM[self.mode]:
            errors.append(f"P7 控制状态变成了 {fsm}（应为 {MODE_FSM[self.mode]}）")
        q = self.direction * (np.asarray(q) - self.zero_offset)
        dq = self.direction * np.asarray(dq)
        tau = self.direction * np.asarray(tau)  # effort as the SDK reports it, 待真机核对 units
        return JointState(stamp=stamp, q=q.tolist(), dq=dq.tolist(), tau=tau.tolist(), errors=errors)

    # ---- internals --------------------------------------------------------------------------

    def _read_loop(self) -> None:
        next_slow = 0.0
        while not self._stop.is_set():
            try:
                js = self.client.get_arm_joint_state()
                if js is not None and len(js.angles) >= self.n:
                    with self._lock:
                        self._latest = (time.monotonic(), list(js.angles[: self.n]),
                                        list(js.velocities[: self.n]), list(js.efforts[: self.n]))
                now = time.monotonic()
                if now >= next_slow:
                    next_slow = now + SLOW_PERIOD
                    ms = self.client.get_arm_motor_state()
                    if ms is not None:
                        errs = [f"{self.names[i]} 电机错误码 {code}" for i, code in enumerate(ms.error_ids[: self.n]) if code]
                        with self._lock:
                            self._motor_errors = errs
            except Exception as e:  # never let the reader die; stale readings show up in read()
                log.warning("读取 P7 状态出错：%s", e)
                time.sleep(0.05)
            self._stop.wait(READ_PERIOD)

    def _switch_to(self, want: str) -> None:
        try:
            if want == "gravity":
                ok = self.client.enter_gravity_compensation_mode(timeout_ms=SWITCH_TIMEOUT_MS)
            else:
                ok = self.client.switch_controller(_controller("servo_control"), timeout_ms=SWITCH_TIMEOUT_MS)
            if ok and self.enabled:
                self.mode = want
            elif not ok:
                self._error(f"P7 切到{'重力补偿' if want == 'gravity' else '伺服控制'}没成功")
        except Exception as e:
            self._error(f"P7 切换控制模式出错：{e}")
        finally:
            self._switching = None

    def _wait_switch(self) -> None:
        t = self._switching
        if t is not None:
            t.join(timeout=SWITCH_TIMEOUT_MS / 1000 + 1.0)

    def _switch_idle(self) -> None:
        if not self.client.switch_controller(_controller("idle"), timeout_ms=SWITCH_TIMEOUT_MS):
            raise RuntimeError("P7 切不回空闲（抱闸）状态")

    def _fsm(self) -> str | None:
        s = self.client.get_service_state() if self.client is not None else None
        return s.fsm_state if s is not None and s.valid else None

    def _bad_fsm(self) -> str | None:
        return BAD_FSM.get(self._fsm() or "")

    def _error(self, text: str) -> None:
        with self._lock:
            if text not in self._errors:
                self._errors.append(text)


def _controller(name: str):
    from arm_p7_sdk import Controller

    return Controller[name]
