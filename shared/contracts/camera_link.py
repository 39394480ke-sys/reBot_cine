"""Ace preview and field-of-view control on the board's dedicated port."""

import struct
from typing import Literal

from .common import Contract

CAMERA_LINK_PORT = 8010
CAMERA_LINK_CLOSE_RESYNC = 4000
CAMERA_LINK_CLOSE_REPLACED = 4001

# Network byte order, with no alignment padding. Missing camera time is NaN.
_FRAME_FIELDS = (("seq", "I"), ("camera_s", "d"), ("received_s", "d"), ("key", "B"))
CAMERA_FRAME_HEADER = struct.Struct("!" + "".join(code for _, code in _FRAME_FIELDS))
CAMERA_FRAME_OFFSETS = {
    name: struct.calcsize("!" + "".join(code for _, code in _FRAME_FIELDS[:index]))
    for index, (name, _) in enumerate(_FRAME_FIELDS)
}


class CameraLinkStatus(Contract):
    state: Literal["reconnecting", "streaming", "switching"]
    connected: bool
    model: str | None
    firmware: str | None
    battery_percent: int | None
    fov: str | None
    fov_options: list[str]
    fps: float
    bitrate_bps: int
    stream_id: int
    resync_count: int
    last_resync_s: float | None
    last_resync_reason: str | None
    error: str | None


class CameraFovRequest(Contract):
    fov: str


class CameraFovReply(Contract):
    ok: bool
    fov: str | None  # readback, including on failure when available
    error: str | None


class CameraStreamConfig(Contract):
    stream_id: int
    codec: str
    width: int
    height: int
    # Base64-encoded Annex B parameter sets, in decoding order. No WebCodecs description.
    parameter_sets: list[str]


class CameraFrameHeader(Contract):
    seq: int
    camera_s: float | None
    received_s: float  # board Unix time when the first VCL NAL began arriving
    key: bool

    def pack(self) -> bytes:
        camera_s = float("nan") if self.camera_s is None else self.camera_s
        return CAMERA_FRAME_HEADER.pack(self.seq, camera_s, self.received_s, self.key)


class CameraFrameAck(Contract):
    seq: int
