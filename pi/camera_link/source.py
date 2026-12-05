"""Packet source interface and indexed playback of probe captures."""

import asyncio
import json
import math
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TypeVar

MAX_PACKET_BYTES = 4 * 1024 * 1024
PacketSink = Callable[[bytes, float | None], None]
T = TypeVar("T")


async def finish_on_cancel(operation: Awaitable[T]) -> T:
    """Keep the caller's camera lock until an in-flight operation has finished."""
    task = asyncio.ensure_future(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            with suppress(asyncio.CancelledError, Exception):
                await asyncio.shield(task)
        if not task.cancelled():
            task.exception()
        raise


@dataclass(frozen=True)
class CameraInfo:
    model: str | None
    firmware: str | None
    battery_percent: int | None
    fov_options: tuple[str, ...]


@dataclass(frozen=True)
class CameraSettings:
    fov: str | None
    record_resolution: str | None = None
    focal_length: float | None = None


class CameraSource(Protocol):
    async def connect(self) -> CameraInfo: ...
    async def disconnect(self) -> None: ...
    async def start_preview(self, new_sink: Callable[[], PacketSink]) -> None: ...
    async def stop_preview(self) -> None: ...
    async def read_settings(self) -> CameraSettings: ...
    async def write_fov(self, fov: str) -> str | None:
        """Return a rejection reason, or None if readback should decide."""
        ...

    @property
    def ended(self) -> bool: ...


class ReplayCamera:
    """One capture, or a directory with one probe-format capture per FOV."""

    def __init__(self, path: Path, timestamp_scale: float):
        self.timestamp_scale = timestamp_scale
        self.clips = {
            raw.stem: raw for raw in sorted(path.glob("*.bin"))
        } if path.is_dir() else {path.stem: path.with_suffix(".bin")}
        if not self.clips or not all(
            raw.is_file() and raw.with_suffix(".jsonl").is_file() for raw in self.clips.values()
        ):
            raise ValueError("回放需要同名的 .bin 和 .jsonl 文件")
        self.fov = next(iter(self.clips))
        self.task: asyncio.Task | None = None

    async def connect(self) -> CameraInfo:
        return CameraInfo("Ace Pro 2（回放）", None, None, tuple(self.clips))

    async def disconnect(self) -> None:
        await self.stop_preview()

    async def start_preview(self, new_sink: Callable[[], PacketSink]) -> None:
        self.task = asyncio.create_task(self._play(self.clips[self.fov], new_sink()))

    async def stop_preview(self) -> None:
        if self.task is not None:
            task, self.task = self.task, None
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def read_settings(self) -> CameraSettings:
        return CameraSettings(self.fov)

    async def write_fov(self, fov: str) -> str | None:
        if fov not in self.clips:
            return "回放目录里没有这一档"
        self.fov = fov
        return None

    @property
    def ended(self) -> bool:
        if self.task is None or not self.task.done():
            return False
        self.task.result()  # a bad index is reported by the service
        return True

    async def _play(self, path: Path, sink: PacketSink) -> None:
        clock = asyncio.get_running_loop().time
        start = clock()
        first = previous = None
        with path.open("rb") as raw, path.with_suffix(".jsonl").open(encoding="utf-8") as index:
            for line in index:
                row = json.loads(line)
                if "packet" not in row and "length" not in row:
                    continue  # ace_probe also records start/stop marks
                t, offset, length = float(row["t_s"]), int(row["offset"]), int(row["length"])
                if not math.isfinite(t) or (previous is not None and t < previous):
                    raise ValueError("回放索引的 t_s 必须按时间递增")
                if not 0 < length <= MAX_PACKET_BYTES or offset < 0:
                    raise ValueError("回放索引的 offset 或 length 超出范围")
                if first is None:
                    first = t
                previous = t
                # Keep the original timing, even if several packets share a timestamp.
                await asyncio.sleep(max(0, start + (t - first) - clock()))
                raw.seek(offset)
                data = raw.read(length)
                if len(data) != length:
                    raise ValueError("回放索引超出码流文件")
                stamp = row.get("camera_timestamp")
                sink(data, float(stamp) * self.timestamp_scale if stamp is not None else None)
        if first is None:
            raise ValueError("回放索引没有视频包")
