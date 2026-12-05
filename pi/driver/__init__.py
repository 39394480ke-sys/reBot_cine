"""Driver layer: the only code that talks to the motors (real) or the physics (sim).

Real and sim drivers have the same interface, so the executor cannot tell them apart.
Only shared.contracts may be imported here.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from shared.contracts import JointCommand, JointState


class Driver(ABC):
    is_sim: bool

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


def make_driver(name: str) -> Driver:
    if name == "sim":
        from .sim import SimDriver

        d = SimDriver()
        d._driver_name = "sim"
        return d
    if name == "real":
        from .real import RealDriver

        d = RealDriver()
        d._driver_name = "real"
        return d
    if name == "p7":
        from .p7 import P7Driver

        d = P7Driver()
        d._driver_name = "p7"
        return d
    raise ValueError(f"unknown driver {name!r}, use sim, real or p7")
