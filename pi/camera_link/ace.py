"""All Ace Pro 2 firmware assumptions live in this adapter."""

import argparse
import asyncio
import json
import logging
import math
import socket
from collections.abc import Callable
from contextlib import suppress

from .source import CameraInfo, CameraSettings, PacketSink, finish_on_cancel

HOST = "192.168.42.1"
PORT = 6666
COMMAND_TIMEOUT = 3.0
FIRST_PACKET_S = 5.0
TIMESTAMP_SCALE = 0.001  # pinned library documents milliseconds; verify with the probe
PREVIEW_RESOLUTIONS = ("RES_1920_1080P30", "RES_1280_720P30", "RES_1440_720P30")
STUDIO_FIELDS = {"audioSampleRate": 48000, "enableGyro": False, "resolution1": "RES_424_240P15"}
VIDEO_MODE = "FUNCTION_MODE_NORMAL_VIDEO"
log = logging.getLogger("camera_link")


def preview_request(value: str) -> dict:
    request = json.loads(value)
    if not isinstance(request, dict):
        raise argparse.ArgumentTypeError("--preview-request 必须是 JSON 对象")
    return request


def add_camera_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--camera-host", default=HOST)
    parser.add_argument("--camera-port", type=int, default=PORT)
    parser.add_argument("--handshake", choices=("tcp", "osc"), default="tcp")
    parser.add_argument("--sync-camera-time", action="store_true")
    parser.add_argument("--preview-request", type=preview_request, metavar="JSON")
    parser.add_argument("--codec", choices=("auto", "h264", "hevc"), default="auto")
    parser.add_argument("--timestamp-scale", type=float, default=TIMESTAMP_SCALE, metavar="SECONDS_PER_TICK")
    parser.add_argument("--fov", action="append", metavar="ENUM_NAME", help="只显示指定档，可重复")
    parser.add_argument("--fov-mode", default=VIDEO_MODE)


class AceCamera:
    def __init__(self, args: argparse.Namespace):
        # The optional GPL camera library is loaded only for --source ace.
        from insta360.rtmp import Client
        from lib_one_proto import photography_options_pb2

        class AceClient(Client):
            def ensure_camera_connected(self):
                if args.handshake == "osc":
                    return super().ensure_camera_connected()
                with socket.create_connection((args.camera_host, args.camera_port), timeout=2):
                    pass

            def sync_local_time_to_camera(self, **kwargs):
                if args.sync_camera_time:
                    return super().sync_local_time_to_camera(**kwargs)
                return -1

            def _on_should_reconnect(self):
                # The service serializes reconnects and FOV changes.
                pass

        self.args = args
        self.client_type = AceClient
        self.client = None
        self.maybe_streaming = False
        self.preview_requested = False
        self.preview_requests = (args.preview_request,) if args.preview_request is not None else tuple(
            {"enableVideo": True, "resolution": resolution, **fields}
            for resolution in PREVIEW_RESOLUTIONS for fields in (STUDIO_FIELDS, {})
        )
        self.option_fields = photography_options_pb2.PhotographyOptions.DESCRIPTOR.fields_by_name
        fov_enum = self.option_fields["fov_type"].enum_type
        fovs = tuple(v.name for v in fov_enum.values if v.name.startswith("FOV_"))
        if args.fov and any(fov not in fovs for fov in args.fov):
            raise ValueError("视角档必须是库里的枚举：" + "、".join(fovs))
        self.fovs = tuple(dict.fromkeys(args.fov or fovs))

    @property
    def ended(self) -> bool:
        if self.client is not None and not self.client.is_connected:
            raise ConnectionError("相机 TCP 会话断开")
        return False

    async def _call(self, operation, *args, **kwargs):
        # Command timeouts belong to the library. Cancelling the await must
        # still wait for the worker before the service can release its lock.
        return await finish_on_cancel(asyncio.to_thread(operation, *args, **kwargs))

    @staticmethod
    def _response(reply, code):
        if not isinstance(reply, dict) or reply.get("response_code") != 200 or reply.get("message_code") != code:
            raise RuntimeError(f"相机回复无法确认（命令 {code}，回复 {reply!r}）")
        return reply

    def _command(self, code, message):
        return self._response(self.client._send_message_sync(message, code, wait_for_seconds=COMMAND_TIMEOUT), code)

    async def connect(self) -> CameraInfo:
        return await self._call(self._connect)

    def _connect(self) -> CameraInfo:
        client = self.client = self.client_type(
            self.args.camera_host, port=self.args.camera_port, enable_hwaccel=False,
        )

        if not client.open():
            raise RuntimeError("TCP 会话未打开")
        info = self._command(client.PHONE_COMMAND_GET_OPTIONS, {
            "optionTypes": ["CAMERA_TYPE", "FIRMWAREREVISION", "BATTERY_STATUS"],
        }).get("value") or {}
        status = info.get("batteryStatus") or {}
        level, scale = status.get("batteryLevel"), status.get("batteryScale")
        battery = round(100 * level / scale) if scale and level is not None and 0 <= level <= scale else None
        return CameraInfo(info.get("cameraType"), info.get("firmwareRevision"), battery, self.fovs)

    async def disconnect(self) -> None:
        if self.client is None:
            return
        try:
            if self.client.is_connected:
                with suppress(Exception):
                    await self.stop_preview()
        finally:
            client, self.client = self.client, None
            self.maybe_streaming = False
            self.preview_requested = False
            await self._call(client.close)

    async def start_preview(self, new_sink: Callable[[], PacketSink]) -> None:
        if self.preview_requested:
            # STOP acknowledgement does not identify the last video packet.
            # Give every START its own TCP session and packet queue.
            await self.disconnect()
            await self.connect()
        for index, request in enumerate(self.preview_requests):
            try:
                await self._start(request, new_sink())
            except Exception as exc:
                if index + 1 == len(self.preview_requests):
                    raise
                log.info("预览请求 %r 未通过：%s", request, exc)
                await self.disconnect()
                await self.connect()
            else:
                self.preview_requests = (request,)
                return

    async def _start(self, request: dict, sink: PacketSink) -> None:
        client = self.client
        loop = asyncio.get_running_loop()
        first_packet = asyncio.Event()
        received = False

        @client.on_video_stream(wait=True)
        async def video(data, timestamp, **_):
            nonlocal received
            if self.client is not client or not self.maybe_streaming or not data:
                return
            # Keep packet boundaries. Adapt other framing here if the probe finds it.
            stamp = timestamp * self.args.timestamp_scale if timestamp is not None else None
            sink(data, stamp if stamp is not None and math.isfinite(stamp) else None)
            if not received:
                received = True
                loop.call_soon_threadsafe(first_packet.set)

        self.preview_requested = self.maybe_streaming = True  # a timeout can still mean the camera started
        await self._call(self._command, client.PHONE_COMMAND_START_LIVE_STREAM, request)
        try:
            await asyncio.wait_for(first_packet.wait(), FIRST_PACKET_S)
        except TimeoutError as exc:
            raise TimeoutError("相机确认开流，但没收到视频包") from exc

    async def stop_preview(self) -> None:
        if self.maybe_streaming:
            await self._call(self._command, self.client.PHONE_COMMAND_STOP_LIVE_STREAM, {})
            self.maybe_streaming = False

    def _enum_name(self, field: str, value) -> str | None:
        if type(value) is int:
            enum_value = self.option_fields[field].enum_type.values_by_number.get(value)
            return enum_value.name if enum_value else None
        return value if isinstance(value, str) else None

    async def read_settings(self) -> CameraSettings:
        code = self.client.PHONE_COMMAND_GET_PHOTOGRAPHY_OPTIONS
        if self.args.fov_mode == VIDEO_MODE:
            response = self._response(
                await self._call(self.client.get_normal_video_options, wait_for_seconds=COMMAND_TIMEOUT), code,
            )
        else:
            response = await self._call(self._command, code, {
                "optionTypes": ["FOV_TYPE", "RECORD_RESOLUTION", "FOCAL_LENGTH_VALUE"],
                "function_mode": self.args.fov_mode,
            })
        values = response.get("value") or {}
        focal_length = values.get("focalLengthValue")
        return CameraSettings(
            self._enum_name("fov_type", values.get("fovType")),
            self._enum_name("record_resolution", values.get("recordResolution")),
            focal_length if type(focal_length) in (int, float) and math.isfinite(focal_length) else None,
        )

    async def write_fov(self, fov: str) -> str | None:
        reply = await self._call(
            self.client.set_normal_video_options,
            fov_type=fov, function_mode=self.args.fov_mode, wait_for_seconds=COMMAND_TIMEOUT,
        )
        reply = self._response(reply, self.client.PHONE_COMMAND_SET_PHOTOGRAPHY_OPTIONS)
        return None if "FOV_TYPE" in (reply.get("successTypes") or ()) else "相机未确认写入 FOV_TYPE"
