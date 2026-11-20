"""Headless MuJoCo simulation of the arm, run in real time.

- q, dq set: the model's position actuators track q; dq and tau are added as joint forces.
- q, dq empty (gravity compensation): actuators off, only tau plus a small joint damping
  (SIM_KD_FREE, stands in for kd_free on the real motors).
- disabled: actuators off, no force; the arm drops like the real one.
"""

from __future__ import annotations

import time
from pathlib import Path

import mujoco
import numpy as np

from shared.contracts import JointCommand, JointState, RobotConfig

from .. import Driver

MJCF = Path(__file__).resolve().parents[3] / "shared" / "robot" / "mjcf" / "rebotarm_dm_custom_cine.xml"
SIM_KD_FREE = {"joint1": 0.5, "joint2": 0.5, "joint3": 0.5, "joint4": 0.1, "joint5": 0.1, "joint6": 0.1}  # N·m·s/rad, hand-guiding damping
ACTUATION_OFF = int(mujoco.mjtDisableBit.mjDSBL_ACTUATION)
MAX_CATCH_UP = 0.02  # s, physics never jumps further than this in one read()


class SimDriver(Driver):
    is_sim = True

    def __init__(self, config: RobotConfig, mjcf: Path = MJCF):
        self.n = len(config.joint_names)
        self.joint_names = config.joint_names
        self.kd_free = np.array([SIM_KD_FREE[name] for name in config.joint_names])
        self.mjcf = mjcf
        self.model: mujoco.MjModel | None = None

    def connect(self) -> None:
        self.model = mujoco.MjModel.from_xml_path(str(self.mjcf))
        self.data = mujoco.MjData(self.model)
        m = self.model
        if m.nu != self.n or m.nv != self.n or m.nq != self.n:
            raise RuntimeError(f"expected {self.n} joints and actuators, got nv={m.nv} nu={m.nu}")
        names = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_JOINT, i) for i in range(m.njnt)]
        if names != self.joint_names:
            raise RuntimeError("simulation joints must match RobotConfig.joint_names in order")
        self.kv = -m.actuator_biasprm[:, 2].copy()  # position actuator: force = kp(ctrl-q) - kv*qdot
        mujoco.mj_forward(m, self.data)
        self.enabled = False
        self.cmd: JointCommand | None = None
        self._apply()
        self.t_last = time.monotonic()

    def enable(self) -> None:
        self.enabled = True
        self.cmd = None
        self._apply()

    def disable(self) -> None:
        self.enabled = False
        self.cmd = None
        self._apply()

    def send(self, cmd: JointCommand) -> None:
        if self.enabled:
            self.cmd = cmd
            self._apply()

    def read(self) -> JointState:
        now = time.monotonic()
        steps = int(min(now - self.t_last, MAX_CATCH_UP) / self.model.opt.timestep)
        if steps > 0:
            mujoco.mj_step(self.model, self.data, nstep=steps)
            self.t_last += steps * self.model.opt.timestep
        if now - self.t_last > MAX_CATCH_UP:
            self.t_last = now  # fell behind (slow cycle): drop the gap instead of racing
        d = self.data
        errors = []
        if not np.all(np.isfinite(d.qpos)):
            errors.append("仿真发散")
        tau = d.qfrc_actuator + d.qfrc_applied
        return JointState(stamp=now, q=d.qpos.tolist(), dq=d.qvel.tolist(), tau=tau.tolist(), errors=errors)

    def close(self) -> None:
        self.model = None

    def _apply(self) -> None:
        m, d = self.model, self.data
        cmd = self.cmd if self.enabled else None
        tracking = cmd is not None and cmd.q is not None
        if tracking:
            m.opt.disableflags &= ~ACTUATION_OFF
            d.ctrl[:] = cmd.q
            d.qfrc_applied[:] = np.asarray(cmd.tau) + self.kv * np.asarray(cmd.dq)
            m.dof_damping[:] = 0.0
        else:
            m.opt.disableflags |= ACTUATION_OFF
            d.qfrc_applied[:] = cmd.tau if cmd is not None else 0.0
            m.dof_damping[:] = self.kd_free if cmd is not None else 0.0
