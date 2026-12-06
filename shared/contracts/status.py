"""8. RobotStatus: pushed by the Raspberry Pi to every connected web page, 50 times a second."""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from .common import CameraRef, Contract, Joints, Pose, Vec3
from .errors import ErrorCode


class RobotState(StrEnum):
    DISCONNECTED = "DISCONNECTED"
    DISABLED = "DISABLED"
    HOLD = "HOLD"
    GRAVITY_COMP = "GRAVITY_COMP"
    TELEOP = "TELEOP"
    MOVING_TO_START = "MOVING_TO_START"
    MOVING_TO_POSE = "MOVING_TO_POSE"
    PARKING = "PARKING"
    CALIBRATING = "CALIBRATING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    FAULT = "FAULT"


class Fault(Contract):
    code: ErrorCode
    message: str


class CalibProgress(Contract):
    done: int
    total: int


class CalibResult(Contract):
    """Outcome of the last payload calibration. ok False: message says why (CALIB_FAILED)."""

    camera: str
    ok: bool
    message: str = ""
    mass: float | None = None  # kg
    com: Vec3 | None = None  # relative to tool0, m
    rms: float | None = None  # N·m, fit residual


class RobotStatus(Contract):
    state: RobotState
    is_sim: bool
    gripper_available: bool = False  # driver has detected a supported gripper
    gripper_busy: bool = False  # waiting for SDK acknowledgement, not physical completion
    # Closure (0 open … 1 closed) the board last sent the gripper, by hand or from a trajectory; a
    # target, not a measured opening. None: nothing sent since the service started. New nodes record it.
    gripper_closure: float | None = Field(default=None, ge=0, le=1)
    q: Joints  # measured
    q_cmd: Joints  # commanded
    camera_pose: Pose  # from the measured joints
    owner: str | None = None  # client_id of the control owner
    traj_id: str | None = None
    traj_time: float | None = None  # trajectory time, does not advance while paused
    start_at: float | None = None  # a timed start waiting in HOLD (Unix time, board clock); None when none
    calib_progress: CalibProgress | None = None
    calib_result: CalibResult | None = None  # last payload calibration; cleared when a new one starts
    fault: Fault | None = None
    robot_config_version: int
    camera: CameraRef
