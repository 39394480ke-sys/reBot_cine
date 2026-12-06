"""5. Trajectory: the only motion content the Raspberry Pi executes."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .common import CameraRef, Contract, Joints


class Section(Contract):
    kind: Literal["move", "dwell"]
    start_index: int
    end_index: int
    start_node: str
    end_node: str


class GripperKey(Contract):
    """The gripper's closure at one trajectory time; between two keys it changes linearly. Before
    the first key the gripper is left alone, after the last it stays there."""

    time: float = Field(ge=0)  # s from the trajectory start
    closure: float = Field(ge=0, le=1)  # 0 open, 1 closed (as GripperClosePayload)


class Trajectory(Contract):
    id: str
    project_id: str
    robot_config_version: int  # must equal the Pi's current version
    camera: CameraRef  # must equal the Pi's current camera and version
    dt: float  # s, must equal 1 / sample_rate
    q: list[Joints] = Field(min_length=1)
    sections: list[Section] = Field(default_factory=list)
    gripper: list[GripperKey] = Field(default_factory=list)  # empty: the trajectory does not move the gripper

    @model_validator(mode="after")
    def _check(self) -> Trajectory:
        if any(b.time < a.time for a, b in zip(self.gripper, self.gripper[1:])):
            raise ValueError("gripper keys must be in time order")
        return self
