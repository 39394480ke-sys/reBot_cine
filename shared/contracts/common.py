"""Basic data formats shared by every contract (section 三 of the data doc).

Units are always metres, radians and seconds.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class Contract(BaseModel):
    """Base for every contract: unknown fields are rejected, so typos fail loudly."""

    model_config = ConfigDict(extra="forbid")


# [x, y, z] in metres, in the base frame unless stated otherwise.
Vec3 = Annotated[list[float], Field(min_length=3, max_length=3)]

# Joint values in joint_names order, radians (or rad/s, rad/s², rad/s³, N·m). No ±π wrapping.
Joints = Annotated[list[float], Field(min_length=1)]


Thumbnail = Annotated[str, Field(pattern=r"^data:image/jpeg;base64,", max_length=65536)]


class Quat(Contract):
    """Orientation as a quaternion with named fields, so the order cannot be mixed up."""

    w: float
    x: float
    y: float
    z: float


class Pose(Contract):
    pos: Vec3
    quat: Quat


class CameraRef(Contract):
    """Points at one camera profile in the camera library."""

    name: str
    version: int


IDENTITY_POSE = Pose(pos=[0.0, 0.0, 0.0], quat=Quat(w=1.0, x=0.0, y=0.0, z=0.0))
