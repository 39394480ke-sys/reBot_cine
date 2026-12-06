"""Upload checks in a separate process.

Checking a long trajectory takes ~0.6 s of Python on an A55 board. Run in the service's own
process it starves the control loop and the P7 driver's reader of the GIL; the P7 then sees
no joint reading for 0.2 s and brakes into POWER_LOSS. Here the check and the spline are
built in one worker process at low priority, and the service thread only waits for them.
"""

from __future__ import annotations

import logging
import multiprocessing
import os
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from shared.contracts import CameraProfile, RobotConfig, Trajectory

log = logging.getLogger("executor")

TIMEOUT = 60.0  # s, far above a long trajectory on the board
NICE = 10

_arm = None  # worker side: (config, ArmModel), rebuilt when the config changes


def _init_worker() -> None:
    try:
        os.nice(NICE)
    except OSError:
        pass
    # Import the heavy modules now, not on the first upload.
    import pi.executor.motion  # noqa: F401
    import shared.validation  # noqa: F401


def _check(traj: Trajectory, config: RobotConfig, camera: CameraProfile):
    global _arm
    from shared.validation import ArmModel, check_trajectory

    from .motion import SplinePath

    if _arm is None or _arm[0] != config:
        _arm = (config, ArmModel(config))
    problem = check_trajectory(traj, config, camera, _arm[1])
    if problem:
        return problem, None
    return None, SplinePath(traj.q, traj.dt)


def _ping() -> bool:
    return True


class UploadChecker:
    """One worker process, started with the executor and kept for the service's lifetime."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pool: ProcessPoolExecutor | None = None

    def _get_pool(self) -> ProcessPoolExecutor:
        with self._lock:
            if self._pool is None:
                # A fork of this multi-threaded process could inherit a held lock: spawn instead.
                self._pool = ProcessPoolExecutor(
                    max_workers=1, mp_context=multiprocessing.get_context("spawn"), initializer=_init_worker,
                )
            return self._pool

    def start(self) -> None:
        """Start the worker in the background so the first upload does not wait for it."""
        self._get_pool().submit(_ping)

    def check(self, traj: Trajectory, config: RobotConfig, camera: CameraProfile):
        """(Violation, None) or (None, SplinePath). Raises RuntimeError if the worker fails."""
        pool = self._get_pool()
        try:
            problem, path = pool.submit(_check, traj, config, camera).result(timeout=TIMEOUT)
        except BrokenProcessPool as exc:
            log.error("轨迹复核进程退出：%s", exc)
            with self._lock:
                if self._pool is pool:
                    self._pool = None
            raise RuntimeError("轨迹复核进程退出，请重新下发") from exc
        except TimeoutError as exc:
            raise RuntimeError(f"轨迹复核超过 {TIMEOUT:.0f} s") from exc
        if path is not None:
            path.q.flags.writeable = False  # pickling does not keep the read-only flag
        return problem, path

    def stop(self) -> None:
        with self._lock:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
