"""6. Command and CommandResult: web page -> Raspberry Pi over the control channel."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, model_validator

from .common import Contract, Joints, Thumbnail
from .errors import ErrorCode
from .trajectory import Trajectory


class CommandType(StrEnum):
    ACQUIRE_CONTROL = "acquire_control"
    RELEASE_CONTROL = "release_control"
    ENABLE = "enable"
    DISABLE = "disable"
    GRIPPER_OPEN = "gripper_open"
    GRIPPER_CLOSE = "gripper_close"
    GRAVITY_COMP_ON = "gravity_comp_on"
    GRAVITY_COMP_OFF = "gravity_comp_off"
    SET_CAMERA = "set_camera"
    CALIBRATE_PAYLOAD = "calibrate_payload"
    UPLOAD = "upload"
    START = "start"
    PAUSE = "pause"
    RESUME = "resume"
    ABORT = "abort"
    ACK_FAULT = "ack_fault"
    SAVE_KEYPOSE = "save_keypose"
    MOVE_TO_KEYPOSE = "move_to_keypose"
    MOVE_TO_JOINTS = "move_to_joints"
    CLOCK = "clock"  # read the board's clock (dual-arm design, 六之一); needs no control


class CameraNamePayload(Contract):
    """Payload of set_camera and calibrate_payload."""

    name: str


class SaveKeyposePayload(Contract):
    name: str
    thumb: Thumbnail | None = None


class MoveToKeyposePayload(Contract):
    id: str


class GripperClosePayload(Contract):
    """Absolute fraction of the full closing stroke: 0 is open, 1 is fully closed."""

    closure: float = Field(ge=0, le=1, allow_inf_nan=False, strict=True)


class StartPayload(Contract):
    """Optional payload of start (dual-arm design, 六之二): begin playback at this moment, Unix time in
    seconds by the board's clock, 0–2 s from now. Only when already at the start."""

    start_at: float = Field(allow_inf_nan=False)


class MoveToJointsPayload(Contract):
    q: Joints

    @model_validator(mode="after")
    def _finite(self):
        import math
        if not all(math.isfinite(v) for v in self.q):
            raise ValueError("关节角必须为有限数值，单位弧度")
        return self


# Commands that carry a payload, and its type. Every other command has no payload; the commands in
# OPTIONAL_PAYLOAD may also come without one.
PAYLOAD_TYPES: dict[CommandType, type[Contract]] = {
    CommandType.GRIPPER_CLOSE: GripperClosePayload,
    CommandType.SET_CAMERA: CameraNamePayload,
    CommandType.CALIBRATE_PAYLOAD: CameraNamePayload,
    CommandType.UPLOAD: Trajectory,
    CommandType.SAVE_KEYPOSE: SaveKeyposePayload,
    CommandType.MOVE_TO_KEYPOSE: MoveToKeyposePayload,
    CommandType.MOVE_TO_JOINTS: MoveToJointsPayload,
    CommandType.START: StartPayload,
}
OPTIONAL_PAYLOAD = {CommandType.START}


class Command(Contract):
    request_id: str  # unique per command; a repeated request_id runs only once
    type: CommandType
    payload: Any = None

    @model_validator(mode="after")
    def _parse_payload(self) -> Command:
        # Older pages sent close without a payload, meaning fully closed.
        if self.type == CommandType.GRIPPER_CLOSE and self.payload is None:
            self.payload = GripperClosePayload(closure=1.0)
        payload_type = PAYLOAD_TYPES.get(self.type)
        if self.payload is None and self.type in OPTIONAL_PAYLOAD:
            return self
        if payload_type is None:
            if self.payload is not None:
                raise ValueError(f"{self.type} takes no payload")
        elif not isinstance(self.payload, payload_type):
            self.payload = payload_type.model_validate(self.payload)
        return self


class CommandResult(Contract):
    request_id: str
    ok: bool
    error_code: ErrorCode | None = None
    message: str = ""
    data: dict[str, Any] | None = None  # extra result, e.g. save_keypose -> {"id": "<new key pose id>"}
