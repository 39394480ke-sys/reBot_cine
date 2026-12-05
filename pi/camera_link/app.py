"""Serve one camera preview and serialize every operation on its source."""

import asyncio
import base64
import logging
import time
from collections import deque
from contextlib import asynccontextmanager, suppress
from threading import Lock

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from shared.contracts import CameraFovReply, CameraFovRequest, CameraFrameAck, CameraFrameHeader, CameraLinkStatus, CameraStreamConfig
from shared.contracts.camera_link import CAMERA_LINK_CLOSE_REPLACED, CAMERA_LINK_CLOSE_RESYNC

from .annexb import AccessUnit, AnnexB, PictureConfig, PREFIX
from .source import MAX_PACKET_BYTES, CameraInfo, CameraSource, finish_on_cancel

log = logging.getLogger("camera_link")
NO_FRAME_S = 6
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_VIEWER_BYTES = 8 * 1024 * 1024
MAX_VIEWER_FRAMES = 16
SEND_TIMEOUT_S = 0.75


class Packets:
    """Bounded handoff from the camera's receive callback to the event loop."""

    def __init__(self):
        self.lock = Lock()
        self.queue: deque[tuple[bytes, float | None, float]] = deque()
        self.size = 0
        self.overflow = False

    def put(self, data: bytes, camera_s: float | None) -> None:
        arrived = time.time()
        with self.lock:
            if self.overflow:
                return
            if len(data) > MAX_PACKET_BYTES or len(self.queue) >= 64 or self.size + len(data) > MAX_INPUT_BYTES:
                self.overflow = True
                return
            self.queue.append((data, camera_s, arrived))
            self.size += len(data)

    def take(self) -> list[tuple[bytes, float | None, float]]:
        with self.lock:
            if self.overflow:
                raise BufferError("input backlog")
            packets = [self.queue.popleft() for _ in range(min(len(self.queue), 8))]
            self.size -= sum(len(data) for data, _, _ in packets)
            return packets


class Viewer:
    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.ready = asyncio.Event()
        self.closed = asyncio.Event()
        self.drained = asyncio.Event()
        self.drained.set()
        self.close_code, self.reason = 1000, ""
        self.queue: deque[tuple[int, bytes]] = deque()
        self.queued_bytes = 0
        self.config: CameraStreamConfig | None = None
        self.skip_cra_rasl = False
        self.awaiting_seq: int | None = None
        self.acked = asyncio.Event()

    def close(self, code: int, reason: str) -> None:
        if self.closed.is_set():
            return
        self.close_code, self.reason = code, reason
        self.queue.clear()
        self.queued_bytes = 0
        self.closed.set()
        self.ready.set()
        self.acked.set()
        self.drained.set()

    def offer(self, unit: AccessUnit, seq: int, stream_id: int) -> bool:
        if self.closed.is_set():
            return True
        key = unit.key
        if self.config is None:
            if not (key or unit.cra):
                return True
            key = True
            self.skip_cra_rasl = unit.cra
            self.config = CameraStreamConfig(
                stream_id=stream_id, codec=unit.config.codec, width=unit.config.width, height=unit.config.height,
                parameter_sets=[base64.b64encode(PREFIX + nal).decode("ascii") for nal in unit.config.parameter_sets],
            )
        elif self.skip_cra_rasl:
            if unit.leading == "rasl":
                return True
            if unit.leading != "radl":
                self.skip_cra_rasl = False
        if len(self.queue) >= MAX_VIEWER_FRAMES or self.queued_bytes + len(unit.data) > MAX_VIEWER_BYTES:
            return False
        header = CameraFrameHeader(seq=seq, camera_s=unit.camera_s, received_s=unit.received_s, key=key)
        message = header.pack() + unit.data
        self.queue.append((seq, message))
        self.queued_bytes += len(message)
        self.drained.clear()
        self.ready.set()
        return True

    async def send(self) -> None:
        await self.ready.wait()
        if self.closed.is_set():
            return
        assert self.config is not None
        await asyncio.wait_for(self.ws.send_text(self.config.model_dump_json()), SEND_TIMEOUT_S)
        while True:
            await self.ready.wait()
            if self.closed.is_set():
                return
            seq, message = self.queue.popleft()
            self.queued_bytes -= len(message)
            if not self.queue:
                self.ready.clear()
            self.awaiting_seq = seq
            self.acked.clear()
            # TCP can buffer old video invisibly. Allow just one unacknowledged frame.
            async with asyncio.timeout(SEND_TIMEOUT_S):
                await self.ws.send_bytes(message)
                await self.acked.wait()
            if not self.queue:
                self.drained.set()

    async def receive(self) -> None:
        while True:
            ack = CameraFrameAck.model_validate_json(await self.ws.receive_text())
            if ack.seq != self.awaiting_seq:
                raise ValueError("unexpected frame acknowledgement")
            self.awaiting_seq = None
            self.acked.set()


class CameraLink:
    def __init__(self, source: CameraSource, codec: str):
        self.source, self.codec = source, codec
        self.commands = asyncio.Lock()
        self.stop = asyncio.Event()
        self.viewer: Viewer | None = None
        self.input = Packets()
        self.parser = AnnexB(codec)
        self.config: PictureConfig | None = None
        self.info = CameraInfo(None, None, None, ())
        self.connected = False
        self.fov: str | None = None
        self.state = "reconnecting"
        self.error: str | None = None
        self.stream_id = self.seq = self.resync_count = 0
        self.last_resync_s: float | None = None
        self.last_resync_reason: str | None = None
        self.last_frame = 0.0
        self.started = 0.0
        self.rates: deque[tuple[float, int]] = deque()

    def status(self) -> CameraLinkStatus:
        now = time.monotonic()
        recent = [size for t, size in self.rates if t >= now - 1]
        return CameraLinkStatus(
            state=self.state, connected=self.connected, model=self.info.model, firmware=self.info.firmware,
            battery_percent=self.info.battery_percent, fov=self.fov, fov_options=list(self.info.fov_options),
            fps=len(recent), bitrate_bps=sum(recent) * 8, stream_id=self.stream_id, resync_count=self.resync_count,
            last_resync_s=self.last_resync_s, last_resync_reason=self.last_resync_reason, error=self.error,
        )

    def _resync(self, reason: str) -> None:
        self.resync_count += 1
        self.last_resync_s, self.last_resync_reason = time.time(), reason
        log.info("stream=%d seq=%d resync=%d reason=%s", self.stream_id, self.seq, self.resync_count, reason)
        if self.viewer is not None:
            self.viewer.close(CAMERA_LINK_CLOSE_RESYNC, reason)
            self.viewer = None

    async def _start_preview(self) -> None:
        self.parser = AnnexB(self.codec)
        self.config = None
        self.rates.clear()
        self.last_frame = 0

        def new_sink():
            self.input = Packets()
            return self.input.put

        await self.source.start_preview(new_sink)
        self.started = time.monotonic()
        self.stream_id += 1

    async def _disconnect(self) -> None:
        self.connected = False
        self.state = "reconnecting"
        self.rates.clear()
        self.input = Packets()
        self.parser = AnnexB(self.codec)
        self.config = None
        try:
            await self.source.disconnect()
        except Exception as exc:
            log.warning("相机断开时出错：%s", exc)

    def _publish(self, unit: AccessUnit) -> None:
        if self.config is not None and unit.config != self.config:
            self._resync("video configuration changed")
            self.stream_id += 1
        self.config = unit.config
        self.seq = (self.seq + 1) & 0xFFFFFFFF
        self.state = "streaming"
        now = self.last_frame = time.monotonic()
        self.rates.append((now, len(unit.data)))
        while self.rates[0][0] < now - 1:
            self.rates.popleft()
        if self.viewer and not self.viewer.offer(unit, self.seq, self.stream_id):
            self._resync("viewer backlog")

    async def run(self) -> None:
        try:
            while not self.stop.is_set():
                delay = 0.01
                async with self.commands:
                    try:
                        if not self.connected:
                            self.info = await self.source.connect()
                            self.connected = True
                            try:
                                self.fov = (await self.source.read_settings()).fov
                                self.error = None
                            except Exception as exc:
                                self.fov = None
                                self.error = f"读取视角失败：{exc}"
                            await self._start_preview()
                        packets = self.input.take()
                        for packet in packets:
                            for unit in self.parser.feed(*packet):
                                self._publish(unit)
                        if not packets and self.source.ended:
                            for unit in self.parser.finish():
                                self._publish(unit)
                            if self.viewer is not None:
                                # Let the final picture reach the decoder before clearing the queue.
                                with suppress(TimeoutError):
                                    await asyncio.wait_for(self.viewer.drained.wait(), SEND_TIMEOUT_S)
                            self._resync("source ended")
                            await self._disconnect()
                            delay = 0.25
                        elif time.monotonic() - (self.last_frame or self.started) > NO_FRAME_S:
                            raise TimeoutError("没有收到可组帧的预览数据")
                    except Exception as exc:
                        self.error = str(exc) or type(exc).__name__
                        log.warning("相机预览中断：%s", self.error)
                        self._resync(str(exc) if isinstance(exc, BufferError) else "camera reconnect")
                        await self._disconnect()
                        delay = 1.0
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.stop.wait(), delay)
        finally:
            async with self.commands:
                await self._disconnect()

    async def switch(self, fov: str) -> CameraFovReply:
        async with self.commands:
            if not self.connected or self.state != "streaming":
                return CameraFovReply(ok=False, fov=self.fov, error="预览还没连上")
            if fov not in self.info.fov_options:
                return CameraFovReply(ok=False, fov=self.fov, error="相机没有这一档")
            # Keep the lock through readback and restart even if HTTP is cancelled.
            return await finish_on_cancel(self._switch(fov))

    async def _switch(self, fov: str) -> CameraFovReply:
        self.state = "switching"
        self._resync("field of view changed")
        actual = None
        issues: list[str] = []
        try:
            await self.source.stop_preview()
            before = None
            try:
                before = await self.source.read_settings()
            except Exception as exc:
                issues.append(f"切档前读取相机设置失败：{exc}")

            write_error = None
            try:
                write_error = await self.source.write_fov(fov)
            except Exception as exc:
                write_error = f"写入未确认：{str(exc) or type(exc).__name__}"

            try:
                after = await self.source.read_settings()
            except Exception as exc:
                self.fov = None
                error = f"无法读回相机设置：{exc}"
            else:
                actual = self.fov = after.fov
                error = None if actual == fov else (f"相机读回 {actual}" if actual else "相机未返回视角档")
                if before is not None:
                    for label, old, new in (
                        ("录像分辨率", before.record_resolution, after.record_resolution),
                        ("焦距", before.focal_length, after.focal_length),
                    ):
                        if old is not None and new is not None and old != new:
                            issues.append(f"{label}随切档变化：{old} → {new}")
            if error is not None:
                if write_error is not None:
                    error = f"{write_error}，{error}"
                issues.insert(0, error)

            await self._start_preview()
            self.state = "reconnecting"
            self.error = "；".join(issues) or None
            return CameraFovReply(ok=error is None, fov=actual, error=error)
        except Exception as exc:
            issues.append(f"切档期间启停预览失败：{exc}")
            self.error = "；".join(issues)
            await self._disconnect()
            return CameraFovReply(ok=False, fov=actual, error=self.error)

    async def watch(self, ws: WebSocket) -> None:
        await ws.accept()
        viewer = Viewer(ws)
        if self.viewer is not None:
            self.viewer.close(CAMERA_LINK_CLOSE_REPLACED, "another viewer connected")
        self.viewer = viewer
        tasks = [asyncio.create_task(coro) for coro in (viewer.send(), viewer.receive(), viewer.closed.wait())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if not viewer.closed.is_set():
                for task in tasks:
                    if task in done:
                        task.result()
        except TimeoutError:
            if self.viewer is viewer:
                self._resync("frame delivery timeout")
        except (ValueError, KeyError, TypeError):
            if not viewer.closed.is_set():
                viewer.close(1008, "invalid frame acknowledgement")
        except (WebSocketDisconnect, OSError, RuntimeError):
            pass
        finally:
            viewer.close(1000, "")
            if self.viewer is viewer:
                self.viewer = None
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            with suppress(WebSocketDisconnect, OSError, RuntimeError, TimeoutError):
                await asyncio.wait_for(ws.close(viewer.close_code, viewer.reason), SEND_TIMEOUT_S)


def create_app(source: CameraSource, codec: str, origins: list[str]) -> FastAPI:
    link = CameraLink(source, codec)

    @asynccontextmanager
    async def lifespan(_app):
        task = asyncio.create_task(link.run())
        try:
            yield
        finally:
            link.stop.set()
            await task

    app = FastAPI(title="reBot_cine Ace preview", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def check_origin(request: Request, call_next):
        if request.headers.get("origin") not in origins:
            return JSONResponse({"detail": "控制网页来源未获准"}, status_code=403)
        return await call_next(request)

    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET", "POST"], allow_headers=["Content-Type"])

    @app.get("/api/status")
    async def status() -> CameraLinkStatus:
        return link.status()

    @app.post("/api/fov")
    async def switch(request: CameraFovRequest) -> CameraFovReply:
        return await link.switch(request.fov)

    @app.websocket("/ws/video")
    async def video(ws: WebSocket):
        if ws.headers.get("origin") not in origins:
            await ws.close(code=1008)
            return
        await link.watch(ws)

    return app
