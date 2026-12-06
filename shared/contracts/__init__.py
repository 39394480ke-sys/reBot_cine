"""The 9 data contracts. This package is the only definition; the web types are generated from it."""

from .camera import NO_CAMERA, CameraProfile
from .command import (
    PAYLOAD_TYPES,
    CameraNamePayload,
    Command,
    CommandResult,
    CommandType,
    GripperClosePayload,
    SaveKeyposePayload,
    MoveToKeyposePayload,
)
from .common import IDENTITY_POSE, CameraRef, Contract, Joints, Pose, Quat, Vec3
from .driver import JointCommand, JointState
from .errors import ErrorCode
from .plan import Interval, Issue, NodeSolution, NodeTime, PlanResult, Preview
from .project import Curve, Edge, KeyPose, Node, Project, Target, Track
from .robot_config import RobotConfig, Workspace
from .status import CalibProgress, CalibResult, Fault, RobotState, RobotStatus
from .teleop import TeleopCmd
from .trajectory import GripperKey, Section, Trajectory

from .tracking import TrackFrame, TrackResult

from .events import LocalEvent

from .chat import ChatContext, ChatSelection, ChatRequest, ChatMessage, ChatTurn, ChatHistory

from .proposal import ArmProposal, ProposalPreview, ProposalClaim, ProposalReport, ProposalExecution
from .chat import ChatArchive

from .agent import AISettings, BrainInfo

from .command import MoveToJointsPayload, StartPayload
from .proposal import MovePreview

from .record import RecordStart, RecordStatus

from .arms import ArmId, ArmEntry, ArmList
from .turntable import TurntableCommand, TurntableStatus
from .scene import ArmPlacement, Scene
