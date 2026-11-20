"""7. TeleopCmd: web page -> Raspberry Pi over the teleop channel, 30–50 per second."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import Contract, Vec3


class TeleopCmd(Contract):
    seq: int  # increasing; anything not larger than the last one is dropped
    deadman: bool  # False: the arm slows to a stop
    mode: Literal["joint", "cartesian", "target_lock"]
    frame: Literal["base", "camera"] = "base"  # cartesian only
    target_pos: Vec3 | None = None  # target_lock only, in base
    # Joint-count values in joint mode, otherwise 6 values in [-1, 1]. For target_lock the first 4 are radius, azimuth, elevation, roll rates.
    axes: list[float] = Field(min_length=1)
    speed_scale: float = Field(ge=0.0, le=1.0)
