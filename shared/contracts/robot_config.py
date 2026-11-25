"""1. RobotConfig: arm limits and behaviour settings.

The live copy is in data/pi/ on the Raspberry Pi; the factory template is in shared/robot/defaults/.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from .common import Contract, Joints


class Workspace(Contract):
    # The camera optical centre must stay above this height (e.g. the table), metres.
    z_min: float


class RobotConfig(Contract):
    version: int
    urdf: str  # relative to shared/robot/
    # The MuJoCo model of the same arm, relative to shared/robot/: simulation, teleop IK and the
    # planning collision check. Default: reBot (configs written before P7 have no such field).
    mjcf: str = "mjcf/rebotarm_dm_custom_cine.xml"
    # Which real driver --driver real starts: damiao = pi/driver/real (reBot's DM motors),
    # airbot_p7 = pi/driver/airbot_p7 (not written yet). The sim driver works for every arm.
    real_driver: Literal["damiao", "airbot_p7"] = "damiao"
    calibrated: bool  # limits measured on the real arm; False means --driver sim only
    joint_names: Annotated[list[str], Field(min_length=1)]

    q_min: Joints  # rad
    q_max: Joints  # rad
    v_max: Joints  # rad/s
    a_max: Joints  # rad/s²
    j_max: Joints  # rad/s³
    workspace: Workspace

    sample_rate: float  # trajectory sample rate, Hz
    teleop_v_scale: float = 0.5
    move_to_start_scale: float = 0.2
    parking_q: Joints
    start_tolerance: float  # rad

    teleop_timeout: float = 0.15  # s
    disconnect_pause_timeout: float = 1.0  # s
    owner_release_timeout: float = 5.0  # s
    pause_ramp: float = 0.8  # s

    payload_calib_q: Annotated[list[Joints], Field(min_length=8, max_length=12)]

    @model_validator(mode="after")
    def _check(self) -> RobotConfig:
        n = len(self.joint_names)
        for name in ("q_min", "q_max", "v_max", "a_max", "j_max", "parking_q"):
            if len(getattr(self, name)) != n:
                raise ValueError(f"{name} must have {n} joint values")
        if any(len(q) != n for q in self.payload_calib_q):
            raise ValueError(f"payload_calib_q rows must have {n} joint values")
        for i in range(n):
            if self.q_min[i] >= self.q_max[i]:
                raise ValueError(f"q_min[{i}] must be below q_max[{i}]")
        for name in ("v_max", "a_max", "j_max"):
            if any(v <= 0 for v in getattr(self, name)):
                raise ValueError(f"{name} must be positive")
        if self.sample_rate <= 0:
            raise ValueError("sample_rate must be positive")
        return self
