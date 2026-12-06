"""Mac local service (FastAPI): serves the web page and the robot model, and keeps the cache.

- /                    the built web page (computer/web/dist)
- /static/robot/…      shared/robot: URDF and meshes for the 3D view
- /api/settings        the Pi address, from data/computer/settings.json
- /api/sync            pull robot config, camera library and key poses from the Pi into the cache
- /api/robot_config, /api/cameras, /api/keyposes   read the cache
- PUT / DELETE /api/cameras/{name}   change the camera library on the Pi, then sync
- /api/projects        read the project cache (stage 5: hand-written files in data/computer/projects/)
- PUT /api/projects/{id}   save a project to the Mac cache, offline too (stage 6)
- POST /api/projects/sync, GET /api/projects/sync_state, DELETE /api/projects/{id}   project sync with the Pi
- PUT / DELETE /api/keyposes/{id}   rename or delete a key pose on the Pi, then sync
- /mcp                 AI 编排工具（streamable HTTP，只读状态，不发运动命令）
- /ws/events           工程保存、删除、缓存同步、对话与轮次事件
- /api/ai/…            共享对话记录、发消息、停止和清空
- GET /api/record, POST /api/record/start|stop   manual recording of a Mac camera (ffmpeg → data/computer/recordings/)
- POST /api/plan       Project → PlanResult (shared/planner), with the cached config and camera
- POST /api/pose-clearance  measured joint angles → current clearance issue, if any

The local service never moves the arm: commands, teleop and status go straight between the
web page and the Pi. It syncs only when the web page asks, once, with a 2 s timeout.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime

from fastapi import HTTPException, FastAPI, Header, Request, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from computer.ai.mcp import create_mcp
from computer.ai.agent import Assistant
from computer.ai.registry import ToolRegistry
from computer.ai.tools import AITools
from shared.contracts import BrainInfo
from computer.ai.conversation import Conversation
from computer.ai.proposals import Proposals
from computer.service.events import EventHub
from computer.service.local import LocalService, DATA_DIR, ROBOT_DIR, WEB_DIST, Settings, load_scene, load_settings, event_origin, sim_arm
from computer.service.recorder import Recorder
from computer.tracking import TrackingSession, models
from shared.contracts import RecordStart, RecordStatus, Scene
from shared.contracts import (TrackFrame, Project, ChatRequest, ChatHistory, ProposalClaim, ProposalReport, ProposalExecution, ArmProposal)

log = logging.getLogger("computer")


def create_app() -> FastAPI:
    events = EventHub()
    service = LocalService(events.emit)
    chat = Conversation(DATA_DIR / "ai_chat.json", events.emit, service.store)
    service.conversation = chat
    proposals = Proposals(service, chat)
    service.proposals = proposals
    tools = AITools(service)
    registry = ToolRegistry(service)
    agent = Assistant(DATA_DIR, chat, registry)
    mcp = create_mcp(service, registry)
    mcp_app = mcp.streamable_http_app()
    active_track: tuple[WebSocket, TrackingSession] | None = None
    track_lock = asyncio.Lock()
    recorder = Recorder(DATA_DIR / "recordings")

    @asynccontextmanager
    async def lifespan(app):
        models.start()
        async def expire_proposals():
            while True:
                await asyncio.to_thread(proposals.expire)
                await asyncio.sleep(1)
        expiry = asyncio.create_task(expire_proposals())
        try:
            events.loop = asyncio.get_running_loop()
            agent.start()
            async with mcp.session_manager.run():
                yield
        finally:
            expiry.cancel()
            with suppress(asyncio.CancelledError):
                await expiry
            await asyncio.to_thread(recorder.close)
            agent.close()
            chat.close()
            if active_track is not None:
                socket, session = active_track
                with suppress(RuntimeError):
                    await socket.close(code=1001)
                await asyncio.to_thread(session.close)

    app = FastAPI(title="reBot_cine Mac", lifespan=lifespan)

    @app.get("/api/record")
    def record_status() -> RecordStatus:
        return recorder.get()

    @app.post("/api/record/start")
    def record_start(body: RecordStart) -> RecordStatus:
        try:
            return recorder.start(body.camera)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/record/stop")
    def record_stop() -> RecordStatus:
        return recorder.stop()

    @app.get("/api/track/status")
    def track_status():
        return {"ready": models.ready}

    @app.websocket("/ws/track")
    async def track(ws: WebSocket):
        nonlocal active_track
        await ws.accept()
        session = None
        try:
            # Serialize replacement and wait for the former inference owner to finish.
            async with track_lock:
                if active_track is not None:
                    old_ws, old_session = active_track
                    active_track = None
                    with suppress(RuntimeError):
                        await old_ws.close(code=1000, reason="Tracking connection replaced")
                    await asyncio.to_thread(old_session.close)
                if not models.ready:
                    await ws.close(code=1013, reason="Tracking models are not ready")
                    return
                session = TrackingSession()
                active_track = (ws, session)
            while active_track is not None and active_track[0] is ws:
                frame = TrackFrame.model_validate_json(await ws.receive_text())
                if active_track is None or active_track[0] is not ws:
                    break
                result = await asyncio.to_thread(session.process, frame)
                if active_track is not None and active_track[0] is ws:
                    await ws.send_text(result.model_dump_json())
        except WebSocketDisconnect:
            pass
        except ValueError:
            with suppress(RuntimeError):
                await ws.close(code=1008, reason="Invalid tracking frame")
        except Exception:
            if active_track is not None and active_track[0] is ws:
                log.exception("Tracking failed")
                with suppress(RuntimeError):
                    await ws.close(code=1011, reason="Tracking failed")
        finally:
            async with track_lock:
                if session is not None:
                    await asyncio.to_thread(session.close)
                if active_track is not None and active_track[0] is ws:
                    active_track = None

    @app.middleware("http")
    async def no_stale_page(request: Request, call_next):
        """The browser must recheck the page itself after every build, or it keeps an old copy that
        points at the old script. Built scripts have the content hash in their name and may be cached."""
        token = event_origin.set((request.headers.get("X-Client-Id", "web"), None))
        arm_token = sim_arm.set(2 if request.headers.get("X-Sim-Arm") == "2" else 1)
        try:
            response = await call_next(request)
        finally:
            sim_arm.reset(arm_token)
            event_origin.reset(token)
        if not request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache"
        return response


    @app.get("/api/settings")
    def get_settings() -> Settings:
        return load_settings()

    @app.get("/api/scene")
    def get_scene() -> Scene:
        return load_scene()

    app.post("/api/sync")(service.sync)

    app.get("/api/robot_config")(service.get_robot_config)

    app.get("/api/cameras")(service.get_cameras)

    app.put("/api/cameras/{name}")(service.put_camera)

    app.delete("/api/cameras/{name}")(service.delete_camera)

    app.get("/api/keyposes")(service.get_keyposes)

    app.get("/api/projects")(service.get_projects)

    @app.put("/api/projects/{project_id}")
    def put_project(project_id: str, project: Project) -> Project:
        return service.put_project(project_id, project)


    app.get("/api/projects/sync_state")(service.project_sync_state)

    app.post("/api/projects/sync")(service.sync_projects)

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str) -> None:
        service.delete_project(project_id)

    @app.post("/api/projects/{project_id}/nodes/{node_id}/move-preview")
    def preview_node_move(
        project_id: str, node_id: str, project_updated_at: datetime, x_client_id: str = Header(min_length=1)
    ) -> ArmProposal:
        try:
            return proposals.node_move(tools, project_id, node_id, project_updated_at, x_client_id)
        except KeyError as exc:
            raise HTTPException(409, "本机缺少机械臂配置或相机资料，请先同步") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/camera/level-preview")
    def preview_camera_level(roll_only: bool = False, x_client_id: str = Header(min_length=1)) -> ArmProposal | None:
        try:
            return proposals.level_camera(tools, x_client_id, roll_only=roll_only)
        except KeyError as exc:
            raise HTTPException(409, "本机缺少机械臂配置或相机资料，请先同步") from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    app.put("/api/keyposes/{keypose_id}")(service.put_keypose)

    app.delete("/api/keyposes/{keypose_id}")(service.delete_keypose)


    app.post("/api/plan")(service.post_plan)
    app.post("/api/pose-clearance")(service.post_pose_clearance)

    @app.get("/api/ai/brain")
    def get_brain() -> BrainInfo:
        return agent.info()

    @app.get("/api/ai/chat")
    def get_chat() -> ChatHistory:
        return chat.snapshot()

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        if request.url.path == "/api/ai/messages":
            # Validation records can contain the original input, including an entire frame.
            return JSONResponse(status_code=422, content={"detail": "AI 消息或预览图片格式不正确"})
        return await request_validation_exception_handler(request, exc)

    @app.post("/api/ai/messages")
    def send_message(message: ChatRequest) -> ChatHistory:
        try:
            result = chat.send(message)
            if result.turn:
                agent.wake(result.turn.turn_id, message.preview_frame)
            return result
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/ai/stop")
    def stop_chat() -> ChatHistory:
        return chat.stop()

    @app.delete("/api/ai/chat")
    def clear_chat() -> ChatHistory:
        try:
            return chat.clear()
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/ai/proposals/{proposal_id}/claim")
    def claim_proposal(proposal_id: str, body: ProposalClaim) -> ProposalExecution:
        try:
            return proposals.claim(proposal_id, body)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/ai/proposals/{proposal_id}/result")
    def proposal_result(proposal_id: str, body: ProposalReport) -> ArmProposal:
        try:
            return proposals.report(proposal_id, body)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    app.router.routes.extend(mcp_app.routes)

    @app.websocket("/ws/events")
    async def event_socket(ws: WebSocket):
        await events.serve(ws)

    app.mount("/static/robot", StaticFiles(directory=ROBOT_DIR), name="robot")
    if WEB_DIST.exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    else:
        @app.get("/", response_class=HTMLResponse)
        def not_built() -> str:
            return "<p>网页还没打包：<code>cd computer/web && npm run build</code>，然后重启本服务。</p>"

    return app
