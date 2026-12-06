"""Headless MuJoCo simulation of the arm, run in real time.

- q, dq set: the model's position actuators track q; dq and tau are added as joint forces.
- q, dq empty (gravity compensation): actuators off, only tau plus a small joint damping
  (SIM_KD_FREE, stands in for kd_free on the real motors).
- disabled: actuators off, no force; the arm drops like the real one (reBot has no brakes).
  An arm whose model says it has brakes (MJCF <custom><numeric name="brakes" data="1"/>, P7) is
  locked where it is instead, like the real one when idle.

The simulation starts where the real arm is found after power-up: an arm with brakes where it
was parked (RobotConfig.parking_q), an arm without them at the model's zero pose (reBot rests there).
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import mujoco
import numpy as np

from shared.contracts import JointCommand, JointState, RobotConfig

from .. import Driver

ROBOT_DIR = Path(__file__).resolve().parents[3] / "shared" / "robot"  # RobotConfig.mjcf is relative to it
TOOL0_SITE = "tool0"  # the teleop IK works on this site of the same model
BRAKES = "brakes"  # MJCF custom numeric: 1 = the arm holds still when the motors are off
# N·m·s/rad, hand-guiding damping, by joint name. reBot uses joint1-joint6; joint7 is P7's last wrist joint.
SIM_KD_FREE = {"joint1": 0.5, "joint2": 0.5, "joint3": 0.5, "joint4": 0.1, "joint5": 0.1, "joint6": 0.1, "joint7": 0.1}
ACTUATION_OFF = int(mujoco.mjtDisableBit.mjDSBL_ACTUATION)
MAX_CATCH_UP = 0.02  # s, physics never jumps further than this in one read()


class SimDriver(Driver):
    is_sim = True

    def __init__(self, config: RobotConfig):
        # A pretend gripper (python -m pi.service --driver sim --sim-gripper) so the gripper channel can
        # be tried without the arm: it takes every command and moves nothing.
        self.gripper_available = os.environ.get("CINE_SIM_GRIPPER") == "1"
        self.n = len(config.joint_names)
        self.joint_names = config.joint_names
        missing = [name for name in config.joint_names if name not in SIM_KD_FREE]
        if missing:
            raise RuntimeError(f"仿真没有这些关节的手推阻尼：{missing}")
        self.kd_free = np.array([SIM_KD_FREE[name] for name in config.joint_names])
        self.mjcf = ROBOT_DIR / config.mjcf
        self.parking_q = np.asarray(config.parking_q, dtype=float)
        self.model: mujoco.MjModel | None = None

    def prepare_gripper(self) -> None:
        if not self.gripper_available:
            super().prepare_gripper()

    def set_gripper(self, closure: float) -> None:
        if not self.gripper_available:
            super().set_gripper(closure)
        time.sleep(0.01)  # an SDK call takes a while; the executor never calls this in the control loop

    def connect(self) -> None:
        self.model = mujoco.MjModel.from_xml_path(str(self.mjcf))
        self.data = mujoco.MjData(self.model)
        m = self.model
        if m.nu != self.n or m.nv != self.n or m.nq != self.n:
            raise RuntimeError(f"expected {self.n} joints and actuators, got nv={m.nv} nu={m.nu}")
        names = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_JOINT, i) for i in range(m.njnt)]
        if names != self.joint_names:
            raise RuntimeError("simulation joints must match RobotConfig.joint_names in order")
        # actuator i must be a position actuator on joint i (ctrl and the kv below are indexed by joint)
        if list(m.actuator_trntype) != [mujoco.mjtTrn.mjTRN_JOINT] * self.n or list(m.actuator_trnid[:, 0]) != list(range(self.n)):
            raise RuntimeError("simulation actuators must drive joint1..jointN in RobotConfig order")
        if mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_SITE, TOOL0_SITE) < 0:
            raise RuntimeError(f"simulation model has no {TOOL0_SITE} site")
        self.kv = -m.actuator_biasprm[:, 2].copy()  # position actuator: force = kp(ctrl-q) - kv*qdot
        brakes = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_NUMERIC, BRAKES)
        self.brakes = brakes >= 0 and m.numeric_data[m.numeric_adr[brakes]] == 1
        if self.brakes:
            self.data.qpos[:] = self.parking_q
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
        if self.brakes:
            self.data.qvel[:] = 0.0  # the brakes stop the arm at once
            mujoco.mj_forward(self.model, self.data)  # qfrc_bias of the arm at rest, for the lock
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
        elif cmd is None and self.brakes:  # motors off, brakes on: the position actuators lock the arm here
            m.opt.disableflags &= ~ACTUATION_OFF
            d.ctrl[:] = d.qpos
            d.qfrc_applied[:] = d.qfrc_bias  # gravity at this pose, so the lock does not sag
            m.dof_damping[:] = 0.0
        else:
            m.opt.disableflags |= ACTUATION_OFF
            d.qfrc_applied[:] = cmd.tau if cmd is not None else 0.0
            m.dof_damping[:] = self.kd_free if cmd is not None else 0.0
