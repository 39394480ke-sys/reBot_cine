"""The arm list (dual-arm design, section 三): which main controller board each arm slot uses.

Kept on the Mac in data/computer/arms.json (not in the repository), returned by GET /api/settings,
and read by the launcher and the scripts. One or two arms; with one the page looks as before.
"""

from typing import Literal

from pydantic import Field, field_validator

from .common import Contract

ArmId = Literal["a", "b"]
Board = Literal["rdk", "pi", "p7"]  # main controller board type, named in the page text


class ArmEntry(Contract):
    id: ArmId  # fixed slot, used to mark which arm data belongs to
    name: str = Field(min_length=1, max_length=8)  # shown in the page, can be changed
    board: Board
    host: str = Field(min_length=1)  # IP or host name of the board
    port: int = 8000  # board service port
    ssh_user: str | None = None  # None: the default user for this board type in scripts/pi.env


class ArmList(Contract):
    arms: list[ArmEntry] = Field(min_length=1, max_length=2)

    @field_validator("arms")
    @classmethod
    def _unique(cls, arms: list[ArmEntry]) -> list[ArmEntry]:
        if len({a.id for a in arms}) != len(arms):
            raise ValueError("arms.json：臂位 id 重复")
        if len({(a.host, a.port) for a in arms}) != len(arms):
            raise ValueError("arms.json：两台臂的地址相同")
        return arms

    def get(self, arm: str) -> ArmEntry:
        """Raises KeyError for an arm slot that is not in the list."""
        for a in self.arms:
            if a.id == arm:
                return a
        raise KeyError(arm)
