"""9. JointCommand / JointState: between the executor and the driver (real or sim)."""

from __future__ import annotations

from pydantic import Field, model_validator

from .common import Contract, Joints


class JointCommand(Contract):
    """One per control cycle, executor -> driver.

    q and dq are both set (tracking or hold) or both None (gravity compensation, hand guiding).
    tau is the gravity feed-forward (including the camera) and is always set.
    """

    q: Joints | None
    dq: Joints | None
    tau: Joints

    @model_validator(mode="after")
    def _both_or_none(self) -> JointCommand:
        if (self.q is None) != (self.dq is None):
            raise ValueError("q and dq must both be set or both be None")
        return self


class JointState(Contract):
    """Driver -> executor."""

    stamp: float  # s
    q: Joints
    dq: Joints
    tau: Joints
    errors: list[str] = Field(default_factory=list)
