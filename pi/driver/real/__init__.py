"""Real arm: Damiao motors over the Damiao USB2CAN serial bridge, through motorbridge.

Ported from Rebot/reBotArm_control_py (actuator/rebotarm.py, tools/gravity_calibration). All
hardware values are in a YAML file next to this file, one per model on Damiao motors (HARDWARE,
keyed by RobotConfig.mjcf): hardware.yaml for reBot, turntable.yaml for the turntable.

- read(): every motor reports position, velocity and torque, also while disabled.
- send(): MIT frames only while enabled. q, dq set: track with kp, kd. q, dq empty (hand
  guiding): kp = 0, kd = kd_free. tau is multiplied by each joint's gravity_scale.
- zero_offset: the motor reading at the joint's zero; subtracted on read, added on send, so the
  zero stored in the motors is never changed.
- Power loss while enabled (E-stop): motorbridge keeps returning the last reading, so it only
  shows once power is back: a motor that answered as enabled now answers as disabled. Frozen
  readings are not a sign: a still arm (hand guiding, hold) reads exactly the same for seconds.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import yaml

from shared.contracts import JointCommand, JointState, RobotConfig

from .. import Driver

HERE = Path(__file__).resolve().parent
HARDWARE = {  # by RobotConfig.mjcf
    "mjcf/rebotarm_dm_custom_cine.xml": HERE / "hardware.yaml",
    "turntable/mjcf/turntable.xml": HERE / "turntable.yaml",
}
FIRST_READ_TIMEOUT = 1.0  # s, every motor must have answered once by then
ENABLED, DISABLED_STATUS = 0x1, 0x0

# Damiao status codes in the feedback frame (0 disabled, 1 enabled are normal)
STATUS = {
    0x8: "过压", 0x9: "欠压", 0xA: "过流", 0xB: "MOS 过温",
    0xC: "线圈过温", 0xD: "通讯丢失", 0xE: "过载",
}


class RealDriver(Driver):
    is_sim = False

    def __init__(self, config: RobotConfig):
        if config.mjcf not in HARDWARE:
            raise ValueError(f"没有 {config.mjcf} 的达妙电机配置（pi/driver/real/）")
        hw = yaml.safe_load(HARDWARE[config.mjcf].read_text(encoding="utf-8"))
        self.port = hw["port"]
        self.baud = int(hw["baud"])
        self.joints = hw["joints"]
        self.n = len(self.joints)
        if [j["name"] for j in self.joints] != config.joint_names:
            raise ValueError("hardware joints must match RobotConfig.joint_names in order")
        self.kp = np.array([j["kp"] for j in self.joints], dtype=float)
        self.kd = np.array([j["kd"] for j in self.joints], dtype=float)
        self.kd_free = np.array([j["kd_free"] for j in self.joints], dtype=float)
        self.gravity_scale = np.array([j["gravity_scale"] for j in self.joints], dtype=float)
        self.zero_offset = np.array([j["zero_offset"] for j in self.joints], dtype=float)
        self.ctrl = None
        self.motors: list = []
        self.enabled = False
        self.send_errors: list[str] = []
        self._reset_power_watch()

    def connect(self) -> None:
        from motorbridge import Controller  # only on the Pi

        self.ctrl = Controller.from_dm_serial(self.port, self.baud)
        self.motors = [self.ctrl.add_damiao_motor(j["motor_id"], j["feedback_id"], j["model"]) for j in self.joints]
        self.enabled = False
        t0 = time.monotonic()
        while True:
            self._request()
            time.sleep(0.02)
            self._poll()
            missing = [j["name"] for j, m in zip(self.joints, self.motors) if m.get_state() is None]
            if not missing:
                return
            if time.monotonic() - t0 > FIRST_READ_TIMEOUT:
                self.close()
                raise RuntimeError(f"电机没有回报：{'、'.join(missing)}（检查电源和 USB2CAN）")

    def enable(self) -> None:
        from motorbridge import Mode

        for m in self.motors:
            m.ensure_mode(Mode.MIT, 1000)
            time.sleep(0.02)
        self.ctrl.enable_all()
        self.enabled = True
        self._reset_power_watch()

    def disable(self) -> None:
        self.enabled = False
        if self.ctrl is not None:
            self.ctrl.disable_all()

    def send(self, cmd: JointCommand) -> None:
        if not self.enabled:
            return
        tau = np.asarray(cmd.tau) * self.gravity_scale
        if cmd.q is None:  # hand guiding: no position control, a little damping
            q, dq, kp, kd = np.zeros(self.n), np.zeros(self.n), np.zeros(self.n), self.kd_free
        else:
            q, dq, kp, kd = np.asarray(cmd.q) + self.zero_offset, np.asarray(cmd.dq), self.kp, self.kd
        for i, m in enumerate(self.motors):
            try:
                m.send_mit(float(q[i]), float(dq[i]), float(kp[i]), float(kd[i]), float(tau[i]))
            except Exception as e:  # motorbridge.CallError
                self.send_errors.append(f"{self.joints[i]['name']} 发送失败：{e}")

    def read(self) -> JointState:
        if not self.enabled:  # an enabled motor answers every MIT frame; a disabled one must be asked
            self._request()
        self._poll()
        q, dq, tau = np.zeros(self.n), np.zeros(self.n), np.zeros(self.n)
        errors, self.send_errors = self.send_errors, []
        states = [m.get_state() for m in self.motors]
        for i, st in enumerate(states):
            name = self.joints[i]["name"]
            if st is None:
                errors.append(f"{name} 没有反馈")
                continue
            # torque in the executor's model units: sent torque was multiplied by gravity_scale
            q[i], dq[i], tau[i] = st.pos - self.zero_offset[i], st.vel, st.torq / self.gravity_scale[i]
            if st.status_code in STATUS:
                errors.append(f"{name} {STATUS[st.status_code]}")
        if self.enabled:
            self._watch_power(states, errors)
        return JointState(stamp=time.monotonic(), q=q.tolist(), dq=dq.tolist(), tau=tau.tolist(), errors=errors)

    def power_lost(self) -> bool:
        return self._power_lost

    def _reset_power_watch(self) -> None:
        self._power_lost = False
        self._seen_enabled = [False] * self.n

    def _watch_power(self, states: list, errors: list[str]) -> None:
        for i, st in enumerate(states):
            if st is None:
                continue
            if st.status_code == ENABLED:
                self._seen_enabled[i] = True
            elif st.status_code == DISABLED_STATUS and self._seen_enabled[i]:
                self._power_lost = True
                errors.append(f"{self.joints[i]['name']} 断过电，电机已失能")

    def close(self) -> None:
        if self.ctrl is None:
            return
        try:
            self.ctrl.disable_all()
            time.sleep(0.2)
            self.ctrl.shutdown()
            self.ctrl.close()
        finally:
            self.ctrl = None
            self.enabled = False

    def _request(self) -> None:
        for m in self.motors:
            try:
                m.request_feedback()
            except Exception:
                pass

    def _poll(self) -> None:
        try:
            self.ctrl.poll_feedback_once()
        except Exception:
            pass
