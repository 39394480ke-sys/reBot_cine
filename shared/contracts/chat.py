"""本地 AI 对话及轮次；位置、角度、时间仍使用项目统一单位。"""
from base64 import b64decode
from binascii import Error as Base64Error
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator
from .common import Contract
from .proposal import ArmProposal
from .trajectory import Trajectory


class ChatSelection(Contract):
    kind: Literal["node", "edge"]
    id: str
    name: str | None = None  # MCP 取消息时从工程解析；网页只须提供 id


class ChatContext(Contract):
    client_id: str | None = None
    page: Literal["find", "compose"]
    project_id: str | None = None
    project_name: str | None = None
    selection: list[ChatSelection] = Field(default_factory=list)
    edit_arm: Literal[1, 2] = 1
    mode: Literal["direct", "planning"] | None = None


class ChatRequest(Contract):
    text: str
    context: ChatContext
    preview_frame: str | None = Field(default=None, max_length=360_000)

    @field_validator("preview_frame")
    @classmethod
    def check_preview_frame(cls, value: str | None) -> str | None:
        if value is None:
            return None
        prefix = "data:image/jpeg;base64,"
        if not value.startswith(prefix):
            raise ValueError("预览画面必须是 JPEG")
        try:
            image = b64decode(value[len(prefix):], validate=True)
        except (Base64Error, ValueError):
            raise ValueError("预览画面编码无效") from None
        if not image.startswith(b"\xff\xd8\xff") or not image.endswith(b"\xff\xd9"):
            raise ValueError("预览画面不是完整的 JPEG")
        return value


class ChatMessage(Contract):
    id: str
    role: Literal["user", "assistant"]
    text: str
    created_at: datetime
    turn_id: str
    context: ChatContext | None = None


class ChatTurn(Contract):
    turn_id: str
    state: Literal["waiting", "processing", "replied", "stopped"]
    project_ids: list[str] = Field(default_factory=list)
    draft_project_id: str | None = None


class ChatHistory(Contract):
    proposals: list[ArmProposal] = Field(default_factory=list)
    messages: list[ChatMessage] = Field(default_factory=list)
    turn: ChatTurn | None = None


class ChatArchive(ChatHistory):
    """磁盘存储；HTTP 和事件只返回 ChatHistory，不附带整条轨迹。"""
    trajectories: dict[str, Trajectory] = Field(default_factory=dict)
