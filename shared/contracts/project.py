"""3. Project (with Track, Node, Edge, Target) and the KeyPose asset."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from .arms import ArmId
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
    # Gripper closure at this node, 0 open … 1 closed (as GripperClosePayload); None: this node does
    # not set the gripper. Between two nodes that set it, it changes linearly in time: during the
    # dwell when the later node is a stop with a dwell, else along the edge to it.
    gripper: float | None = Field(default=None, ge=0, le=1)
    canvas_xy: list[float] = Field(default_factory=lambda: [0.0, 0.0], min_length=2, max_length=2)


class Curve(Contract):
    # v1 has only "auto"; other presets and custom curves come later.
    kind: Literal["auto"] = "auto"


class Edge(Contract):
    id: str  # Issue.edge_id points here
    from_: str = Field(alias="from")
    to: str
    type: Literal["joint", "linear", "spline", "orbit"]
    target_id: str | None = None  # required for orbit
    duration: float  # s
    curve: Curve = Field(default_factory=Curve)

    model_config = {"extra": "forbid", "populate_by_name": True, "serialize_by_alias": True}

    @model_validator(mode="after")
    def _check(self) -> Edge:
        if self.type == "orbit" and not self.target_id:
            raise ValueError("orbit edges need target_id")
        if self.duration <= 0:
            raise ValueError("duration must be positive")
        return self


class Track(Contract):
    """One arm's part of a project (dual-arm design, 七): what a whole project was before v2. Targets
    are in this arm's base frame. The planner, the collision check and the canvas work on one track."""

    robot_config_version: int
    camera: CameraRef
    targets: list[Target] = Field(default_factory=list)
    nodes: list[Node] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)


class Project(Contract):
    schema_version: Literal[2] = 2
    id: str
    name: str
    tracks: dict[ArmId, Track] = Field(min_length=1)  # an arm the shot does not use has no key
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def _from_v1(cls, data):
        """A v1 project (one arm, no tracks) is read as a project with only track A."""
        if isinstance(data, dict) and data.get("schema_version", 1) == 1 and "tracks" not in data:
            data = dict(data)
            track = {k: data.pop(k) for k in ("robot_config_version", "camera", "targets", "nodes", "edges") if k in data}
            data["schema_version"] = 2
            data["tracks"] = {"a": track}
        return data


class KeyPose(Contract):
    id: str
    name: str
    q: Joints
    pose: Pose  # camera pose
    thumb: Thumbnail | None = None
    camera: CameraRef
