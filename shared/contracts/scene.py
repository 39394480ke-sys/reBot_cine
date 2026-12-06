"""Where the arms and the turntable stand on the table (top view): the 3D view and the check between the arms.

Kept on the Mac in data/computer/scene.json (not in the repository; written with the default below on
first read), returned by GET /api/scene. World frame: origin at the turntable centre on the table, Z up,
metres and radians. Besides the 3D view, the Mac planner checks the two arms' tracks against each other
with these placements (POST /api/plan, both arms listed). Nothing here reaches a board.
"""

from pydantic import Field

from .arms import ArmId
from .common import Contract, Vec3


class ArmPlacement(Contract):
    arm: ArmId
    pos: Vec3  # base frame origin (base centre on the table) in the world
    yaw: float = Field(allow_inf_nan=False)  # rad about world Z: the base frame's +X (the front) in the world


class Scene(Contract):
    arms: list[ArmPlacement] = Field(max_length=2)  # an arm not listed is drawn alone, as before
    turntable_diameter: float = Field(gt=0)  # disc on the table, centre at the world origin
    target: Vec3  # the subject point above the disc
