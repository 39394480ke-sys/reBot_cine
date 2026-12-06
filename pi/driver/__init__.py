"""Driver layer: the only code that talks to the motors (real) or the physics (sim).

Real and sim drivers have the same interface, so the executor cannot tell them apart.
Only shared.contracts may be imported here.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from shared.contracts import JointCommand, JointState, RobotConfig


class Driver(ABC):
    is_sim: bool
    gripper_available: bool = False

    def prepare_gripper(self) -> None:
        """Prepare position control without moving the gripper. May block; never in the control loop."""
        raise RuntimeError("当前驱动不支持夹爪控制")

    def set_gripper(self, closure: float) -> None:
        """Send absolute closure (0=open, 1=closed). Wait for acceptance outside the control loop."""
        raise RuntimeError("当前驱动不支持夹爪控制")

    @abstractmethod
    def connect(self) -> None:
        """Open the connection. Raises when it fails."""

    @abstractmethod
    def enable(self) -> None:
        """Power the motors. The next command must hold the measured position."""

    @abstractmethod
    def disable(self) -> None:
        """Cut motor torque. The arm has no brakes and will drop."""

    @abstractmethod
    def send(self, cmd: JointCommand) -> None:
        """One command per control cycle while enabled."""

    @abstractmethod
    def read(self) -> JointState:
        """Latest measured state."""

    @abstractmethod
    def close(self) -> None: ...

    def power_lost(self) -> bool:
        """The motors lost power while enabled (E-stop, supply cut). Cleared by enable()."""
        return False


def make_driver(name: str, config: RobotConfig) -> Driver:
    if name == "sim":
        from .sim import SimDriver

        return SimDriver(config)
    if name == "real":
        # RobotConfig.real_driver says which arm's motors are on the bus
        if config.real_driver == "airbot_p7":
            from .airbot_p7 import AirbotP7Driver

            return AirbotP7Driver(config)
        from .real import RealDriver

        return RealDriver(config)
    raise ValueError(f"unknown driver {name!r}, use sim or real")
