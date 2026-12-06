"""Independent manual turntable channel. Positive speed means clockwise as observed."""
from pydantic import Field
from .common import Contract


class TurntableCommand(Contract):
    seq: int = Field(ge=0, strict=True)
    speed: float = Field(ge=-1, le=1, allow_inf_nan=False, strict=True)  # fraction of bench cap
    token: str = Field(min_length=1, max_length=64)  # fresh board-issued lease


class TurntableStatus(Contract):
    connected: bool
    speed: float = 0  # accepted speed fraction, not measured angular velocity
    position: float | None = None  # radians, wrapped encoder feedback
    voltage: float | None = None
    temperature: float | None = None
    token: str = ""
    error: str | None = None
    host: str = "192.168.25.201"
