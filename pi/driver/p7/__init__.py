"""P7 real arm through arm_p7_sdk (gRPC to the arm service at 192.168.25.201).

The driver is the translator between cine and P7:

- send(): while enabled and tracking, the executor's 5 ms joint targets go out as
  servo move_joint frames (q, dq, MIT-style effort). Hand guiding (q, dq None) is not
  translated here: the executor's GRAVITY_COMP state asks the arm itself via
  enter_gravity_compensation_mode, so no load calibration is needed.
- read(): a background thread polls get_arm_joint_state so the control loop never
  blocks on the network; read() only copies the latest snapshot.
- Faults: any P7 error shows up as JointState.errors; the executor turns that into
  a FAULT, the web page confirms it, then the driver re-enables (clear + servo).
- Not calibrated: the executor already refuses ENABLE with calibrated False; the
  driver double-checks the serial number against p7.yaml and refuses otherwise.
"""

from __future__ import annotations

import math
import threading
import time
from pathlib import Path

import numpy as np
import yaml

from shared.contracts import JointCommand, JointState

from .. import Driver

CONF = Path(__file__).resolve().parent / "p7.yaml"

P7_DOF = 7
CINE_DOF = 6  # cine drives joints 1-6; joint 7 (wrist roll) is held at 0
FIRST_READ_TIMEOUT = 3.0  # s, connect() gives up if no joint state by then
POLL_HZ = 200.0  # background read rate, one snapshot every 5 ms
TAU_MAX = 7.0  # N·m, P7 joint torque limit from the SDK models

# P7 fsm_state values that mean the arm cannot take commands (see ServiceState).
BAD_FSM = {"UNKNOWN_ERROR", "ESTOP", "MOTOR_ERR"}


class P7Driver(Driver):
    is_sim = False

    def __init__(self, conf: Path = CONF):
        cfg = yaml.safe_load(conf.read_text(encoding="utf-8"))
        self.host = cfg["host"]
        self.port = int(cfg["port"])
        self.arm_sn = cfg.get("arm_sn")  # None: not checked yet, set on connect
        self.expected_sn = cfg.get("expected_sn")
        self.source_name = cfg.get("source_name", "default")
        # gravity feed-forward is not used on P7 (servo MIT frame takes raw effort)
        self.effort_scale = np.array(cfg.get("effort_scale", [1.0] * P7_DOF), dtype=float)
        self.client = None
        self.enabled = False
        self.controller_on = False
        self._state_lock = threading.Lock()
        self._last: JointState | None = None
        self._stop = threading.Event()
        self._reader: threading.Thread | None = None

    # ── lifecycle ───────────────────────────────────────────────────────

    def connect(self) -> None:
        from arm_p7_sdk import AirbotClient

        self.client = AirbotClient(host=self.host, port=self.port, backend="grpc",
                                   source_name=self.source_name)
        fw = self.client.get_firmware_info()
        if fw is None:
            self.close()
            raise RuntimeError(f"P7 固件信息读不到（{self.host}:{self.port}），检查网线和 IP")
        self.arm_sn = fw.arm_sn
        if self.expected_sn and self.arm_sn != self.expected_sn:
            self.close()
            raise RuntimeError(
                f"序列号不匹配：这台是 {self.arm_sn}，配置里是 {self.expected_sn}，不让使能")
        self._stop.clear()
        self._reader = threading.Thread(target=self._read_loop, name="p7-read", daemon=True)
        self._reader.start()
        t0 = time.monotonic()
        while self._last is None:
            if time.monotonic() - t0 > FIRST_READ_TIMEOUT:
                self.close()
                raise RuntimeError("P7 关节状态没有回报，读取线程拿不到数据")
            time.sleep(0.02)

    def enable(self) -> None:
        if not self.client.acquire_control():
            raise RuntimeError("P7 控制权获取失败（RESOURCE_EXHAUSTED：先急停再清错）")
        if not self.client.switch_controller(_servo()):
            raise RuntimeError("P7 切换 servo_control 失败")
        self.client.set_arm_speed([math.pi / 3] * P7_DOF)
        self.controller_on = True
        self.enabled = True

    def disable(self) -> None:
        self.enabled = False
        if self.client is not None and self.controller_on:
            try:
                self.client.switch_controller(_idle())
            finally:
                self.controller_on = False

    def close(self) -> None:
        self.enabled = False
        self._stop.set()
        if self._reader is not None:
            self._reader.join(timeout=1.0)
            self._reader = None
        if self.client is not None:
            try:
                if self.controller_on:
                    self.client.switch_controller(_idle())
                self.client.release_control()
            except Exception:
                pass
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
            self.controller_on = False

    # ── control cycle ───────────────────────────────────────────────────

    def send(self, cmd: JointCommand) -> None:
        if not self.enabled:
            return
        from arm_p7_sdk import JointMoveOptions

        tau = np.clip(np.asarray(cmd.tau) * self.effort_scale[:CINE_DOF], -TAU_MAX, TAU_MAX)
        if cmd.q is None:  # hand guiding: the arm's own gravity compensation runs
            if not self._gravity_on:
                self.client.enter_gravity_compensation_mode()
                self._gravity_on = True
            return
        if self._gravity_on:  # back to holding: re-enter servo tracking
            if not self.client.switch_controller(_servo()):
                self.enabled = False
                return
            self._gravity_on = False
        q7 = list(np.asarray(cmd.q)) + [0.0]  # joint7 held at 0
        dq7 = list(np.asarray(cmd.dq)) + [0.0]
        tau7 = list(tau) + [0.0]
        opts = JointMoveOptions(
            tau=tau7, kp=[800.0] * P7_DOF, kd=[8.0] * P7_DOF, blocking=False)
        ok = self.client.move_joint(q7, opts, timeout_ms=5)
        if ok is False:
            with self._state_lock:
                if self._last is not None:
                    self._last = self._last.model_copy(
                        update={"errors": self._last.errors + ["P7 move_joint 被拒绝"]})

    def read(self) -> JointState:
        with self._state_lock:
            if self._last is None:
                return JointState(stamp=time.monotonic(),
                                  q=[0.0] * P7_DOF, dq=[0.0] * P7_DOF, tau=[0.0] * P7_DOF,
                                  errors=["P7 还没有读到数据"])
            return self._last

    def power_lost(self) -> bool:
        return self._power_lost

    # ── internals ───────────────────────────────────────────────────────

    _gravity_on = False
    _power_lost = False

    def _read_loop(self) -> None:
        period = 1.0 / POLL_HZ
        while not self._stop.is_set():
            t0 = time.monotonic()
            errors = []
            js = None
            try:
                js = self.client.get_arm_joint_state()
                st = self.client.get_service_state()
            except Exception as e:
                errors.append(f"P7 读取异常：{e}")
                st = None
            else:
                if st is not None and getattr(st, "fsm_state", None):
                    name = _fsm_name(st.fsm_state)
                    if name in BAD_FSM:
                        errors.append(f"P7 状态异常：{name}")
            if js is not None and js.angles is not None and len(js.angles) >= CINE_DOF:
                q = list(js.angles[:CINE_DOF])  # cine drives joints 1-6; joint 7 stays 0
                dq = list(js.velocities[:CINE_DOF]) if js.velocities else [0.0] * CINE_DOF
                tau = list(js.efforts[:CINE_DOF]) if js.efforts else [0.0] * CINE_DOF
                with self._state_lock:
                    self._last = JointState(stamp=t0, q=q, dq=dq, tau=tau, errors=errors)
            elif not errors:
                errors.append("P7 关节状态读不到")
            if errors:
                with self._state_lock:
                    base = self._last or JointState(stamp=t0, q=[0.0] * CINE_DOF,
                                                    dq=[0.0] * CINE_DOF, tau=[0.0] * CINE_DOF, errors=[])
                    self._last = base.model_copy(
                        update={"stamp": t0, "errors": base.errors + errors})
            time.sleep(max(0.0, period - (time.monotonic() - t0)))


def _servo():
    from arm_p7_sdk import Controller
    return Controller.servo_control


def _idle():
    from arm_p7_sdk import Controller
    return Controller.idle


def _fsm_name(fsm) -> str:
    try:
        return fsm.name if hasattr(fsm, "name") else str(fsm)
    except Exception:
        return str(fsm)
