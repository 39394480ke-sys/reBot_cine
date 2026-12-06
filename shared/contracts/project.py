"""3. Project (with Node, Edge, Target) and the KeyPose asset."""

from __future__ import annotations

from datetime import datetime
from math import isfinite
from typing import Literal

from pydantic import Field, model_validator

from .common import CameraRef, Contract, Joints, Pose, Thumbnail, Vec3


class Target(Contract):
    id: str
    name: str
    pos: Vec3


class Node(Contract):
    id: str
    name: str
    q: Joints
    pose: Pose  # camera pose
    thumb: Thumbnail | None = None
    reproduce: Literal["joint", "pose"] = "joint"
    stop: bool = False  # first and last nodes are always stops (enforced by the planner)
    dwell: float = 0.0  # s, only used when stop is True
    canvas_xy: list[float] = Field(default_factory=lambda: [0.0, 0.0], min_length=2, max_length=2)


class Curve(Contract):
    # v1 has only "auto"; other presets and custom curves come later.
    kind: Literal["auto"] = "auto"


class Edge(Contract):
    id: str  # Issue.edge_id points here
    from_: str = Field(alias="from")
    to: str
    type: Literal["joint", "linear", "spline", "orbit", "blank"]
    target_id: str | None = None  # required for orbit
    duration: float  # s
    curve: Curve = Field(default_factory=Curve)

    model_config = {"extra": "forbid", "populate_by_name": True, "serialize_by_alias": True}

    @model_validator(mode="after")
    def _check(self) -> Edge:
        if self.type == "orbit" and not self.target_id:
            raise ValueError("orbit edges need target_id")
        if not isfinite(self.duration) or self.duration <= 0:
            raise ValueError("duration must be positive and finite")
        return self


class ProjectTrack(Contract):
    robot_config_version: int
    camera: CameraRef
    targets: list[Target] = Field(default_factory=list)
    nodes: list[Node] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)
    start_offset: float = Field(default=0.0, ge=0, le=3600)


class Project(ProjectTrack):
    # The root remains the first arm for compatibility with existing single-arm projects.
    schema_version: Literal[1] = 1
    id: str
    name: str
    updated_at: datetime
    arm2: ProjectTrack | None = None

    def for_arm(self, arm: int) -> Project:
        """Build one arm's planning input without touching the saved project."""
        if arm != 2:
            return self
        if self.arm2 is None:
            raise ValueError("这个工程还没有机械臂 2 的轨道")
        return self.model_copy(update={**dict(self.arm2), "arm2": None})


class KeyPose(Contract):
    id: str
    name: str
    q: Joints
    pose: Pose  # camera pose
    thumb: Thumbnail | None = None
    camera: CameraRef
