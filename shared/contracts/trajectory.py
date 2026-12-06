"""5. Trajectory: the only motion content the Raspberry Pi executes."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import CameraRef, Contract, Joints


class Section(Contract):
    kind: Literal["move", "dwell"]
    start_index: int
    end_index: int
    start_node: str
    end_node: str


class Trajectory(Contract):
    id: str
    project_id: str
    robot_config_version: int  # must equal the Pi's current version
    camera: CameraRef  # must equal the Pi's current camera and version
    dt: float  # s, must equal 1 / sample_rate
    q: list[Joints] = Field(min_length=1)
    sections: list[Section] = Field(default_factory=list)
