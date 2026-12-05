"""Small Annex B parser for single-layer AVC and HEVC preview streams.

It reads parameter sets and the slice header fields needed to find picture
boundaries. Encoded picture data is forwarded without decoding or rewriting it.
"""

import re
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

START_CODE = re.compile(rb"\x00\x00\x00?\x01")
PREFIX = b"\x00\x00\x00\x01"
MAX_UNIT_BYTES = 16 * 1024 * 1024
MAX_PARAMETER_BYTES = 64 * 1024
CRA_WAIT_S = 2.0
AVC_HIGH_PROFILES = {44, 83, 86, 100, 110, 118, 122, 128, 134, 135, 138, 139, 144, 244}


class Bits:
    def __init__(self, escaped: bytes):
        self.data = escaped.replace(b"\x00\x00\x03", b"\x00\x00")
        self.pos = 0

    def take(self, n: int) -> int:
        end = self.pos + n
        if end > len(self.data) * 8:
            raise ValueError("NAL 头被截断")
        first, last = self.pos // 8, (end + 7) // 8
        value = int.from_bytes(self.data[first:last], "big")
        self.pos = end
        return (value >> (last * 8 - end)) & ((1 << n) - 1)

    def ue(self) -> int:
        zeros = 0
        while not self.take(1):
            zeros += 1
            if zeros > 31:
                raise ValueError("无效的 Exp-Golomb 值")
        return (1 << zeros) - 1 + self.take(zeros)

    def se(self) -> int:
        code = self.ue()
        return (code + 1) // 2 if code % 2 else -(code // 2)


@dataclass(frozen=True)
class AvcSps:
    data: bytes
    codec: str
    width: int
    height: int
    separate_colour_plane: bool
    frame_num_bits: int
    poc_type: int
    poc_bits: int
    delta_poc_always_zero: bool
    frame_only: bool


@dataclass(frozen=True)
class HevcSps:
    data: bytes
    codec: str
    width: int
    height: int
    vps_id: int


@dataclass(frozen=True)
class PictureConfig:
    codec: str
    width: int
    height: int
    parameter_sets: tuple[bytes, ...]


@dataclass(frozen=True)
class AccessUnit:
    data: bytes
    config: PictureConfig
    key: bool
    camera_s: float | None
    received_s: float
    cra: bool = False
    leading: Literal["radl", "rasl"] | None = None


def _avc_sps(nal: bytes) -> tuple[int, AvcSps]:
    b = Bits(nal[1:])
    profile, constraints, level = b.take(8), b.take(8), b.take(8)
    ident = b.ue()
    chroma, separate = 1, False
    if profile in AVC_HIGH_PROFILES:
        chroma = b.ue()
        separate = chroma == 3 and bool(b.take(1))
        b.ue()  # bit_depth_luma_minus8
        b.ue()  # bit_depth_chroma_minus8
        b.take(1)
        if b.take(1):
            for i in range(12 if chroma == 3 else 8):
                if b.take(1):
                    last = next_scale = 8
                    for _ in range(16 if i < 6 else 64):
                        if next_scale:
                            next_scale = (last + b.se()) % 256
                        last = next_scale or last
    frame_num_bits = b.ue() + 4
    poc_type, poc_bits, delta_zero = b.ue(), 0, False
    if poc_type == 0:
        poc_bits = b.ue() + 4
    elif poc_type == 1:
        delta_zero = bool(b.take(1))
        b.se()
        b.se()
        count = b.ue()
        if count > 255:
            raise ValueError("无效的 AVC POC 周期")
        for _ in range(count):
            b.se()
    b.ue()  # max_num_ref_frames
    b.take(1)
    width, height = (b.ue() + 1) * 16, (b.ue() + 1) * 16
    frame_only = bool(b.take(1))
    if not frame_only:
        b.take(1)
        height *= 2
    b.take(1)  # direct_8x8_inference_flag
    if b.take(1):
        left, right, top, bottom = (b.ue() for _ in range(4))
        sub_w, sub_h = _chroma_size(0 if separate else chroma)
        width -= sub_w * (left + right)
        height -= sub_h * (2 - int(frame_only)) * (top + bottom)
    if ident > 31 or frame_num_bits > 16 or poc_type > 2 or poc_bits > 16 or min(width, height) <= 0:
        raise ValueError("无效的 AVC SPS")
    return ident, AvcSps(nal, f"avc1.{profile:02X}{constraints:02X}{level:02X}", width, height,
                         separate, frame_num_bits, poc_type, poc_bits, delta_zero, frame_only)


def _chroma_size(chroma: int) -> tuple[int, int]:
    if chroma > 3:
        raise ValueError("无效的色度格式")
    return (2 if chroma in (1, 2) else 1, 2 if chroma == 1 else 1)


def _hevc_sps(nal: bytes) -> tuple[int, HevcSps]:
    b = Bits(nal[2:])
    vps_id, sub_layers = b.take(4), b.take(3)
    b.take(1)
    space, tier, profile = b.take(2), b.take(1), b.take(5)
    compatibility = int(f"{b.take(32):032b}"[::-1], 2)
    constraints = b.take(48).to_bytes(6, "big").rstrip(b"\x00")
    level = b.take(8)
    codec = f"hev1.{('', 'A', 'B', 'C')[space]}{profile}.{compatibility:X}.{'H' if tier else 'L'}{level}"
    if constraints:
        codec += "".join(f".{value:02X}" for value in constraints)
    flags = [(b.take(1), b.take(1)) for _ in range(sub_layers)]
    if sub_layers:
        b.take(2 * (8 - sub_layers))
    for has_profile, has_level in flags:
        if has_profile:
            b.take(88)
        if has_level:
            b.take(8)
    ident, chroma = b.ue(), b.ue()
    separate = chroma == 3 and bool(b.take(1))
    width, height = b.ue(), b.ue()
    if b.take(1):
        left, right, top, bottom = (b.ue() for _ in range(4))
        sub_w, sub_h = _chroma_size(0 if separate else chroma)
        width -= sub_w * (left + right)
        height -= sub_h * (top + bottom)
    if ident > 15 or min(width, height) <= 0:
        raise ValueError("无效的 HEVC SPS")
    return ident, HevcSps(nal, codec, width, height, vps_id)


class AnnexB:
    def __init__(self, codec: str = "auto"):
        self.auto_codec = codec == "auto"
        self.codec = None if self.auto_codec else codec
        self.buffer = bytearray()
        self.base = self.scan = 0
        self.payload: int | None = None
        self.stamps: deque[tuple[int, float | None, float]] = deque()
        self.avc_sps: dict[int, AvcSps] = {}
        self.hevc_sps: dict[int, HevcSps] = {}
        self.pps: dict[int, tuple[bytes, int, bool]] = {}
        self.vps: dict[int, bytes] = {}
        self.parts: list[bytes] = []
        self.parts_bytes = 0
        self.picture: tuple | None = None
        self.config: PictureConfig | None = None
        self.stamp: tuple[float | None, float] = (None, 0)
        self.last_idr_s: float | None = None
        self.key = self.cra = False
        self.leading: Literal["radl", "rasl"] | None = None

    def feed(self, data: bytes, camera_s: float | None, received_s: float) -> Iterator[AccessUnit]:
        """Yield complete access units. Keep the final NAL until its next start code."""
        if not data:
            return
        self.buffer.extend(data)
        self.stamps.append((self.base + len(self.buffer), camera_s, received_s))
        for match in START_CODE.finditer(self.buffer, self.scan):
            if (unit := self._read_nal(match.start())) is not None:
                yield unit
            self.payload = match.end()
            self.scan = match.end()
        # Keep the last three unscanned bytes for a split 4-byte start code.
        self.scan = max(self.scan, len(self.buffer) - 3)
        cut = self.scan if self.payload is None else self.payload
        if cut:
            del self.buffer[:cut]
            self.base += cut
            self.scan -= cut
            if self.payload is not None:
                self.payload = 0
        while self.stamps and self.stamps[0][0] <= self.base:
            self.stamps.popleft()
        if self.payload is not None and self.scan > 0 and self.stamps:
            # Only the stamp at the current NAL header and stamps near the
            # unscanned tail can be used by a later packet.
            stamp = self.stamps.popleft()
            while self.stamps and self.stamps[0][0] <= self.base + self.scan:
                self.stamps.popleft()
            self.stamps.appendleft(stamp)
        if len(self.buffer) > MAX_UNIT_BYTES:
            raise ValueError("NAL 超出长度上限")

    def finish(self) -> Iterator[AccessUnit]:
        """Finish the final NAL and picture at the verified end of a source."""
        if (unit := self._read_nal(len(self.buffer))) is not None:
            yield unit
        self.buffer.clear()
        self.stamps.clear()
        self.base = self.scan = 0
        self.payload = None
        if (unit := self._finish()) is not None:
            yield unit

    def _read_nal(self, end: int) -> AccessUnit | None:
        if self.payload is None or end <= self.payload:
            return None
        while self.stamps[0][0] <= self.base + self.payload:
            self.stamps.popleft()
        _, ts, arrived = self.stamps[0]
        nal = bytes(self.buffer[self.payload:end]).rstrip(b"\x00")
        return self._nal(nal, ts, arrived) if nal else None

    def _append(self, nal: bytes) -> None:
        self.parts_bytes += len(PREFIX) + len(nal)
        if self.parts_bytes > MAX_UNIT_BYTES:
            raise ValueError("画面帧超出长度上限")
        self.parts.append(nal)

    def _finish(self) -> AccessUnit | None:
        unit = None
        if self.config is not None:
            nals = self.parts
            if self.key or self.cra:
                # Some cameras send parameter sets only once per connection.
                active = self.config.parameter_sets
                aud_type = 9 if self.codec == "h264" else 35
                first = 1 if nals and self._type(nals[0]) == aud_type else 0
                parameter_types = (7, 8) if self.codec == "h264" else (32, 33, 34)
                nals = nals[:first] + list(active) + [nal for nal in nals[first:] if self._type(nal) not in parameter_types]
            unit = AccessUnit(PREFIX + PREFIX.join(nals), self.config, self.key, *self.stamp, self.cra, self.leading)
        self.parts.clear()
        self.parts_bytes = 0
        self.picture = self.config = None
        self.key = self.cra = False
        self.leading = None
        return unit

    def _type(self, nal: bytes) -> int:
        return nal[0] & 31 if self.codec == "h264" else (nal[0] >> 1) & 63

    def _nal(self, nal: bytes, ts: float | None, arrived: float) -> AccessUnit | None:
        previous = None
        if self.auto_codec:
            codec = self.codec
            if nal[0] & 31 == 7:
                # An AVC SPS has an odd first byte. Single-layer HEVC headers are even.
                codec = "h264"
            elif nal.startswith(b"\x40\x01") or (codec is None and nal.startswith(b"\x42\x01")):
                # A single-layer HEVC VPS cannot be an AVC picture NAL (type 0).
                codec = "hevc"
            if codec != self.codec:
                previous = self._finish()
                self.avc_sps.clear()
                self.hevc_sps.clear()
                self.pps.clear()
                self.vps.clear()
                self.last_idr_s = None
                self.codec = codec
        if self.codec is None:
            return None
        if self.codec == "h264":
            return self._avc(nal, ts, arrived) or previous
        if len(nal) < 3 or nal[0] & 0x81 or nal[1] >> 3 or not nal[1] & 7:
            raise ValueError("HEVC NAL 头无效或不是单层码流")
        return self._hevc(nal, ts, arrived) or previous

    def _avc(self, nal: bytes, ts: float | None, arrived: float) -> AccessUnit | None:
        kind = self._type(nal)
        if nal[0] & 0x80:
            raise ValueError("AVC NAL 头无效")
        if kind in (7, 8) and len(nal) > MAX_PARAMETER_BYTES:
            raise ValueError("AVC 参数集超出长度上限")
        boundary = kind in {6, 7, 8, 9, 14, 15, 16, 17, 18}
        unit = self._finish() if boundary and self.config is not None else None
        if kind == 7:
            ident, sps = _avc_sps(nal)
            self.avc_sps[ident] = sps
        elif kind == 8:
            b = Bits(nal[1:])
            pps_id, sps_id = b.ue(), b.ue()
            b.take(1)
            if pps_id > 255 or sps_id > 31:
                raise ValueError("无效的 AVC PPS")
            self.pps[pps_id] = (nal, sps_id, bool(b.take(1)))
        elif kind in (1, 2, 5):
            # AVC starts a new primary coded picture when these header fields
            # change. first_mb_in_slice alone cannot identify every boundary.
            b = Bits(nal[1:257])
            b.ue()  # first_mb_in_slice
            b.ue()  # slice_type
            pps_id = b.ue()
            pps, sps_id, bottom_poc = self.pps.get(pps_id, (b"", -1, False))
            sps = self.avc_sps.get(sps_id)
            if sps is None:
                if self.config is not None or self.avc_sps:
                    raise ValueError("AVC slice 引用了缺失的参数集")
                self._finish()
                return None
            if sps.separate_colour_plane:
                b.take(2)
            frame_num = b.take(sps.frame_num_bits)
            field = not sps.frame_only and bool(b.take(1))
            bottom = field and bool(b.take(1))
            idr_id = b.ue() if kind == 5 else None
            poc = delta0 = delta1 = 0
            if sps.poc_type == 0:
                poc = b.take(sps.poc_bits)
                if bottom_poc and not field:
                    delta1 = b.se()
            elif sps.poc_type == 1 and not sps.delta_poc_always_zero:
                delta0 = b.se()
                if bottom_poc and not field:
                    delta1 = b.se()
            picture = (pps_id, frame_num, field, bottom, bool(nal[0] & 0x60), idr_id, poc, delta0, delta1)
            if self.picture is not None and self.picture != picture:
                unit = self._finish()
            if self.config is None:
                self.config = PictureConfig(sps.codec, sps.width, sps.height, (sps.data, pps))
                self.picture, self.stamp, self.key = picture, (ts, arrived), kind == 5
        self._append(nal)
        return unit

    def _hevc(self, nal: bytes, ts: float | None, arrived: float) -> AccessUnit | None:
        kind = self._type(nal)
        if kind in (32, 33, 34) and len(nal) > MAX_PARAMETER_BYTES:
            raise ValueError("HEVC 参数集超出长度上限")
        first_slice = kind < 32 and bool(nal[2] & 0x80)
        prefix = kind in (32, 33, 34, 35, 39) or 41 <= kind <= 44 or 48 <= kind <= 55
        unit = self._finish() if (first_slice or prefix) and self.config is not None else None
        if kind == 32:
            self.vps[nal[2] >> 4] = nal
        elif kind == 33:
            ident, sps = _hevc_sps(nal)
            self.hevc_sps[ident] = sps
        elif kind == 34:
            b = Bits(nal[2:])
            pps_id, sps_id = b.ue(), b.ue()
            if pps_id > 63 or sps_id > 15:
                raise ValueError("无效的 HEVC PPS")
            self.pps[pps_id] = (nal, sps_id, False)
        elif first_slice:
            b = Bits(nal[2:258])
            b.take(1)
            if 16 <= kind <= 23:
                b.take(1)
            pps, sps_id, _ = self.pps.get(b.ue(), (b"", -1, False))
            sps = self.hevc_sps.get(sps_id)
            vps = self.vps.get(sps.vps_id) if sps else None
            if sps is None or vps is None:
                if self.hevc_sps:
                    raise ValueError("HEVC slice 引用了缺失的参数集")
                self._finish()
                return unit
            idr = kind in (19, 20)
            if idr or self.last_idr_s is None:
                self.last_idr_s = arrived
            # Live viewers cannot go back to an IDR that has already passed.
            self.cra = kind == 21 and arrived - self.last_idr_s >= CRA_WAIT_S
            if kind in (6, 7):
                self.leading = "radl"
            elif kind in (8, 9):
                self.leading = "rasl"
            self.config = PictureConfig(sps.codec, sps.width, sps.height, (vps, sps.data, pps))
            self.stamp, self.key = (ts, arrived), idr
        elif kind < 32 and self.config is None:
            return unit  # entered the stream in the middle of a picture
        self._append(nal)
        return unit
