"""AI 操作提案；只有网页可以把提案转换为控制命令。"""
from datetime import datetime
from typing import Literal
from pydantic import Field
from .common import Contract, Joints, Pose
from .command import CommandType, CommandResult
from .status import RobotStatus
from .trajectory import Trajectory


class ProposalPreview(Contract):
    message: str = ""
    duration: float | None = None
    ok: bool | None = None
    issues: list[str] = Field(default_factory=list)
    start_q: Joints | None = None
    start_tolerance: float | None = None


class MovePreview(Contract):
    joint_deltas: Joints  # 各关节绝对转角，rad
    max_angle: float  # 最大转角，rad；不预计时间
    limits_ok: bool
    height_ok: bool
    collision_ok: bool
    target_pose: Pose | None = None


class ArmProposal(Contract):
    id: str
    turn_id: str | None = None
    created_at: datetime
    kind: CommandType
    camera: str | None = None
    keypose_name: str | None = None
    keypose_id: str | None = None
    target_q: Joints | None = None
    move_preview: MovePreview | None = None
    project_id: str | None = None
    title: str
    needs_confirm: bool
    preview: ProposalPreview | None = None
    snapshot: RobotStatus
    target_client_id: str
    status: Literal["pending", "executing", "executed", "failed", "cancelled", "expired"] = "pending"
    message: str = ""
    result: CommandResult | None = None
    executor_client_id: str | None = None


class ProposalClaim(Contract):
    client_id: str
    status: RobotStatus


class ProposalReport(Contract):
    client_id: str
    status: Literal["executed", "failed", "cancelled", "expired"]
    message: str = ""
    result: CommandResult | None = None


class ProposalExecution(Contract):
    proposal: ArmProposal
    trajectory: Trajectory | None = None
