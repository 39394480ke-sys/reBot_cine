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
  are not used, the P7 does its own feed-forward). A target more than JUMP away from the measured
  position is never sent: it is an error. q, dq empty: switch to the P7's gravity compensation in
  the background and drop commands until the arm service reports the new state; the next q
  switches back to servo control the same way.
- disable(): switch to idle (the brakes close and hold the arm where it is) and give the lease back.
- Faults (motor error codes, emergency stop, unknown error, collision, stale readings, a failed
  switch, a dead Servo stream, a jump) come back as JointState.errors. While enabled, the first
  error also brakes the arm at once (idle, lease given back) and power_lost() turns true, so the
  executor reports POWER_LOSS and acknowledging it goes back to DISABLED: after a fault the P7 is
  always enabled again from scratch, never resumed (2026-12-05: resuming a stale servo target
  after a fault threw the arm back to where it had been).
- direction, zero_offset: our joint = direction * (SDK angle - zero_offset).
"""

from __future__ import annotations

import logging
import math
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
STALE = 0.2  # s without a fresh joint reading: an error (it brakes the arm while enabled)
READ_PERIOD = 0.01  # s, pause between joint reads (one GetJointState takes ~4 ms on the P7's board;
# polling faster only fights the control loop for Python, it gives no fresher data)
SLOW_PERIOD = 0.1  # s, motor state (temperatures, error codes)
SWITCH_TIMEOUT_MS = 2000
CONFIRM_TIMEOUT = 1.5  # s, a switch counts once the arm service reports the new state (SDK cache, ~10 ms poll)
JUMP = float("inf")  # rad, largest servo target step sent (2026-12-07 user turned it off; was 0.15)
BAD_FSM = {"UNKNOWN_ERROR": "未知错误", "EMERGENCY_STOPPED": "急停", "IN_COLLISION": "碰撞保护"}
# what the arm service should be in while we drive it
MODE_FSM = {"servo": "SERVO_CONTROL", "gravity": "GRAVITY_COMPENSATION", "idle": "IDLE"}
# SDK 1.2.8 utilities' linear gripper ranges. Its G2P 95 mm entry is marked FIXME:
# confirmed model on the right arm, but travel still needs physical acceptance testing.
GRIPPER_OPENING = {"G2": 0.072, "G2L": 0.100, "G2P": 0.095}  # m
GRIPPER_TIMEOUT_MS = 1000


class AirbotP7Driver(Driver):
    is_sim = False

    def __init__(self, config: RobotConfig, hardware: Path = HARDWARE):
        hw = yaml.safe_load(hardware.read_text(encoding="utf-8"))
        self.host, self.port = str(hw["host"]), int(hw["port"])
        self.servo_speed = float(hw["servo_speed"])
        gripper = hw.get("gripper", {})
        self.gripper_speed = float(gripper.get("speed", 0.02))  # m/s
        self.gripper_current = float(gripper.get("current_threshold", 5.0))  # SDK native units
        if not (math.isfinite(self.gripper_speed) and 0.01 <= self.gripper_speed <= 0.2
                and math.isfinite(self.gripper_current) and 0 < self.gripper_current <= 100):
            raise ValueError("夹爪速度或电流阈值无效")
        self.gripper_available = False
        self._gripper_opening = 0.0
        self._gripper_rpc = threading.Lock()
        self._gripper_idle = False  # set when hand guiding put the gripper idle; the next command switches back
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
        self._options = None  # JointMoveOptions for the Servo stream
        self.faulted = False  # braked after an error while enabled; cleared by enable()
        self._braking: threading.Thread | None = None

    # ---- connection -------------------------------------------------------------------------

    def connect(self) -> None:
        from arm_p7_sdk import AirbotClient  # only on the P7's board

        # the name must be unique on the arm service; a process that died may still hold its name for a while
        self.client = AirbotClient(host=self.host, port=self.port, client_name=f"reBot_cine-{os.getpid()}")
        firmware = self.client.get_firmware_info()
        kind = str(firmware.eef_type).strip().upper() if firmware else ""
        self._gripper_opening = GRIPPER_OPENING.get(kind, 0.0)
        self.gripper_available = self._gripper_opening > 0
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
        self._wait_brake()
        bad = self._bad_fsm()
        if bad:
            raise RuntimeError(f"P7 处于{bad}，先在 P7 上清除后再使能")
        if not c.acquire_control():
            raise RuntimeError("拿不到 P7 的控制权（另一个程序在控制它？）")
        self._wait_switch()
        if not (c.switch_controller(_controller("servo_control"), timeout_ms=SWITCH_TIMEOUT_MS)
                and self._confirm("servo")):
            self._switch_idle_quietly()
            c.release_control()
            raise RuntimeError("P7 切不到伺服控制")
        if not c.set_arm_speed([self.servo_speed] * self.n):
            log.warning("P7 伺服速度上限没设上，用的是 SDK 默认值")
        with self._lock:
            self._errors.clear()
        self.faulted = False
        self.mode = "servo"
        self.enabled = True

    def disable(self) -> None:
        self.enabled = False
        if self.client is None:
            return
        if self.faulted:  # already braked and the lease given back
            self._wait_brake()
            return
        self._wait_switch()
        try:
            self._switch_idle()
        finally:
            self.mode = None
            self.client.release_control()

    def power_lost(self) -> bool:
        """Braked after a fault, or the P7's emergency stop: disable and enable again from scratch."""
        return self.faulted or self._fsm() == "EMERGENCY_STOPPED"

    # ---- control cycle ----------------------------------------------------------------------

    def _need_gripper(self) -> None:
        if not self.gripper_available:
            raise RuntimeError("未识别到 G2 / G2L / G2P 夹爪，请检查末端连接和固件型号")
        if not self.enabled or self.faulted or self.mode != "servo" or self._fsm() != MODE_FSM["servo"]:
            raise RuntimeError("机械臂没有处于可用的伺服保持状态")

    def prepare_gripper(self) -> None:
        with self._gripper_rpc:
            self._need_gripper()
            self._gripper_csp()

    def _gripper_csp(self) -> None:
        from arm_p7_sdk import EEFControlMode

        if not self.client.switch_eef_control_mode(EEFControlMode.csp, timeout_ms=GRIPPER_TIMEOUT_MS):
            raise RuntimeError("夹爪切换位置控制失败")
        if not self.client.set_eef_speed(self.gripper_speed * 1000):  # SDK uses mm/s
            raise RuntimeError("夹爪速度设置失败")
        self._gripper_idle = False

    def set_gripper(self, closure: float) -> None:
        from arm_p7_sdk import EEFMoveOptions

        if isinstance(closure, bool) or not math.isfinite(closure) or not 0 <= closure <= 1:
            raise ValueError("夹爪闭合比例必须是 0 到 1 之间的有限数值")
        with self._gripper_rpc:
            self._need_gripper()
            if self._gripper_idle:  # hand guiding released it since the last prepare_gripper
                self._gripper_csp()
            options = EEFMoveOptions(eff=[self.gripper_current], blocking=False)
            position = self._gripper_opening * (1.0 - closure)
            if not self.client.move_eef([position * 1000], options, timeout_ms=GRIPPER_TIMEOUT_MS):
                raise RuntimeError("夹爪未接受指令；请检查末端状态，确认实际位置后再操作")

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
        q = np.asarray(cmd.q) * self.direction + self.zero_offset
        with self._lock:
            measured = np.asarray(self._latest[1])
        step = float(np.max(np.abs(q - measured)))
        if step > JUMP:
            self._error(f"伺服目标离实测位置 {step:.2f} rad，超过 {JUMP} rad，没有发出")
            return
        if self._options is None:  # built once: constructing it validates every field (~0.3 ms)
            from arm_p7_sdk import JointMoveOptions

            self._options = JointMoveOptions(eff=self.threshold, blocking=False)
        ok = self.client.move_joint(q.tolist(), self._options)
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
        if errors and self.enabled:
            self._brake(errors)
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
        """Servo <-> gravity compensation always through idle: the brakes hold the arm in between.
        Idle <-> gravity (end button test) and idle -> servo (enable) are the paths seen to work;
        going straight from gravity compensation to servo dropped the arm (2026-12-05)."""
        try:
            ok = (self.client.switch_controller(_controller("idle"), timeout_ms=SWITCH_TIMEOUT_MS)
                  and self._confirm("idle"))
            if ok and want == "gravity":
                ok = self.client.enter_gravity_compensation_mode(timeout_ms=SWITCH_TIMEOUT_MS)
            elif ok:
                ok = self.client.switch_controller(_controller("servo_control"), timeout_ms=SWITCH_TIMEOUT_MS)
            if ok and self._confirm(want):
                if self.enabled:
                    self.mode = want
                if want == "gravity":
                    self._release_gripper()
            else:
                self._error(f"P7 切到{'重力补偿' if want == 'gravity' else '伺服控制'}没成功")
        except Exception as e:
            self._error(f"P7 切换控制模式出错：{e}")
        finally:
            self._switching = None

    def _release_gripper(self) -> None:
        """Hand guiding: the gripper goes idle too, so it can be moved by hand like before any gripper
        command. Once a command switched it to position control (prepare_gripper) it would otherwise
        hold that opening for good. The next gripper command switches back (prepare_gripper runs before
        every manual command and at the start of every trajectory). A failure only logs: the arm is fine."""
        if not self.gripper_available:
            return
        from arm_p7_sdk import EEFControlMode

        try:
            with self._gripper_rpc:
                self._gripper_idle = True
                if not self.client.switch_eef_control_mode(EEFControlMode.idle, timeout_ms=GRIPPER_TIMEOUT_MS):
                    log.warning("手推：夹爪切空闲没成功，夹爪仍保持原开度")
        except Exception as e:
            log.warning("手推：夹爪切空闲出错：%s", e)

    def _wait_switch(self) -> None:
        t = self._switching
        if t is not None:
            t.join(timeout=SWITCH_TIMEOUT_MS / 1000 + 1.0)

    def _confirm(self, want: str) -> bool:
        """Wait until the arm service reports the state of a switch that was accepted."""
        t0 = time.monotonic()
        while time.monotonic() - t0 < CONFIRM_TIMEOUT:
            if self._fsm() == MODE_FSM[want]:
                return True
            time.sleep(0.01)
        return False

    def _brake(self, errors: list[str]) -> None:
        """First error while enabled: stop driving, close the brakes, give the lease back."""
        self.enabled, self.mode, self.faulted = False, None, True
        log.error("P7 出错，抱闸：%s", "；".join(errors))
        self._braking = threading.Thread(target=self._brake_now, name="p7-brake", daemon=True)
        self._braking.start()

    def _brake_now(self) -> None:
        self._wait_switch()
        self._switch_idle_quietly()
        try:
            # Brake the arm immediately, then let any in-flight EEF RPC finish before releasing
            # the lease: SDK movement calls can auto-acquire, so none may run after this release.
            with self._gripper_rpc:
                self.client.release_control()
        except Exception as e:
            log.warning("P7 交回控制权出错：%s", e)

    def _wait_brake(self) -> None:
        t = self._braking
        if t is not None:
            t.join(timeout=SWITCH_TIMEOUT_MS / 1000 + 2.0)
            self._braking = None

    def _switch_idle_quietly(self) -> None:
        try:
            self._switch_idle()
        except Exception as e:
            log.error("P7 抱闸失败：%s", e)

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
