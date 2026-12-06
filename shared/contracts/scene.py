"""Where the arms and the turntable stand on the table (top view), for the 3D view only.

Kept on the Mac in data/computer/scene.json (not in the repository; written with the default below on
first read), returned by GET /api/scene. World frame: origin at the turntable centre on the table, Z up,
metres and radians. Nothing here reaches a board: no planning, collision check or control uses it.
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
