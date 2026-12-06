"""4. PlanResult: what the local service returns to the web page after planning."""

from __future__ import annotations

from pydantic import Field

from .common import Contract, Joints, Pose, Vec3
from .errors import ErrorCode
from .trajectory import Trajectory


class Interval(Contract):
    from_: str = Field(alias="from")
    to: str
    duration: float
    min_duration: float  # shortest allowed duration for this interval
    length: float  # path length, used by the even-speed split

    model_config = {"extra": "forbid", "populate_by_name": True, "serialize_by_alias": True}


class NodeTime(Contract):
    node_id: str
    time: float


class NodeSolution(Contract):
    """Recomputed q and pose for one node; the web page writes them back into the Project."""

    node_id: str
    q: Joints
    pose: Pose


class Preview(Contract):
    """Camera optical-centre path and the speed at each point."""

    points: list[Vec3] = Field(default_factory=list)
    speeds: list[float] = Field(default_factory=list)


class Issue(Contract):
    code: ErrorCode
    message: str
    node_id: str | None = None
    edge_id: str | None = None
    time: float | None = None


class PlanResult(Contract):
    ok: bool
    trajectory: Trajectory | None = None  # None when ok is False
    intervals: list[Interval] = Field(default_factory=list)
    node_times: list[NodeTime] = Field(default_factory=list)
    nodes: list[NodeSolution] = Field(default_factory=list)
    preview: Preview = Field(default_factory=Preview)
    issues: list[Issue] = Field(default_factory=list)
