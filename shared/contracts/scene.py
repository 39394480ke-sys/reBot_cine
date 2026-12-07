"""Tabletop placement for the 3D view and the dual-arm planner.

The console reads data/computer/scene.json or uses its default layout, and serves it at GET /api/scene.
World frame: turntable centre on the table, Z up, metres and radians. The local planner uses these
placements to check the two arms' trajectories on the shared timeline.
"""

from typing import Literal

from pydantic import Field

from .common import Contract, Vec3


class ArmPlacement(Contract):
    arm: Literal["a", "b"]
    pos: Vec3  # base frame origin (base centre on the table) in the world
    yaw: float = Field(allow_inf_nan=False)  # rad about world Z: the base frame's +X (the front) in the world


class Scene(Contract):
    arms: list[ArmPlacement] = Field(max_length=2)  # an arm not listed is drawn alone, as before
    turntable_diameter: float = Field(gt=0)  # disc on the table, centre at the world origin
    target: Vec3  # the subject point above the disc
