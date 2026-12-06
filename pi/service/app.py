"""Raspberry Pi network service (FastAPI).

- /ws/control?client_id=…  commands and replies (CommandResult), plus RobotStatus 50 times a second
- /ws/teleop?client_id=…   TeleopCmd, kept apart so it never waits behind a command
- /api/…                   the main storage: robot config, cameras, projects, key poses

The executor owns the arm; this layer only routes messages and reads/writes the library.
Messages on /ws/control from the Pi are RobotStatus (has "state") or CommandResult (has "request_id").
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from collections import OrderedDict
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError

from pi.executor import Executor, Rejected
from shared.contracts import (
    CameraProfile,
    Command,
    CommandResult,
    CommandType,
    ErrorCode,
    KeyPose,
    Project,
    RobotConfig,
    TeleopCmd,
)
from shared.library import Store
from shared.library.store import FACTORY_CONFIGS

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "pi"
STATUS_HZ = 25  # RobotStatus pushes a second (data doc, section 8); the page only shows it, never at the control loop's cost
SEND_TIMEOUT = 0.5  # s, a page that cannot take a status message in time misses it
SEEN_REQUESTS = 1000  # replies kept for repeated request_ids
QUEUED_COMMANDS = 32  # per page; a page with more waiting is disconnected

log = logging.getLogger("service")


class Conn:
    """One WebSocket; sends are serialised so status pushes and replies never interleave."""

    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.lock = asyncio.Lock()
        self.closed = False  # set as soon as it is gone or replaced: no more commands of it are committed

    async def send(self, text: str) -> None:
        async with self.lock:
            await asyncio.wait_for(self.ws.send_text(text), SEND_TIMEOUT)


def create_app(driver_name: str, arm: str | None = None) -> FastAPI:
    revision_path = Path(__file__).resolve().parents[2] / ".code_rev"
    code_rev = revision_path.read_text(encoding="utf-8").strip() if revision_path.exists() else None
    # --arm picks the factory config of a new data/pi/; an existing one keeps its own arm, and an
    # explicit --arm that does not match it is refused (one checkout, one data/pi/ per arm)
    store = Store(DATA_DIR, FACTORY_CONFIGS[arm or "rebot"])
    config = store.robot_config()
    if arm is not None:
        factory = RobotConfig.model_validate_json(FACTORY_CONFIGS[arm].read_text(encoding="utf-8"))
        model = lambda c: (c.joint_names, c.urdf, c.mjcf, c.real_driver)
        if model(config) != model(factory):
            raise SystemExit(f"{DATA_DIR} 里的机械臂配置（{config.mjcf}，{config.real_driver}）和 --arm {arm} 对不上。"
                             "每台臂用自己的工作目录")
    if driver_name == "real" and not config.calibrated:
        log.warning("机械臂配置还没标定（calibrated=false）：真机只能读数，不能使能")
    executor = Executor(driver_name, config, store.camera(store.active_camera_name()))

    def on_payload(name, samples, mass, com, rms, status) -> str:
        """A payload fit (executor thread): keep the raw data; nothing is saved to the camera yet."""
        logs = DATA_DIR / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        raw = {"camera": name, "driver": driver_name, "samples": samples, "mass": mass, "com": com, "rms": rms,
               "status": status}
        path = logs / f"payload_calib_{time.strftime('%Y%m%d_%H%M%S')}.json"
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
        return str(path)

    def save_payload(name, mass, com) -> CameraProfile:
        """Back at rest after a calibration: the candidate becomes the camera's profile (version + 1)."""
        profile = store.camera(name).model_copy(
            update={"mass": mass, "com": com, "calibrated_at": datetime.now(timezone.utc)})
        return store.save_camera(profile)

    def note_payload(path, status) -> None:
        p = Path(path)
        raw = json.loads(p.read_text(encoding="utf-8"))
        raw["status"] = status
        p.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")

    executor.on_payload = on_payload
    executor.save_payload = save_payload
    executor.note_payload = note_payload

    control: dict[str, Conn] = {}  # client_id -> current control connection
    teleop: dict[str, WebSocket] = {}  # client_id -> current teleop connection
    viewers: set[Conn] = set()  # every open control connection gets the status
    replies: OrderedDict[str, CommandResult] = OrderedDict()

    async def push_status() -> None:
        loop = asyncio.get_running_loop()
        period = 1.0 / STATUS_HZ
        tick = loop.time()
        while True:
            # fixed beat: the time spent sending does not add up and lower the rate
            tick += period
            delay = tick - loop.time()
            if delay < -period:  # fell more than a period behind: start the beat again from now
                tick = loop.time()
                delay = 0.0
            await asyncio.sleep(max(0.0, delay))
            if not viewers:
                continue
            text = executor.status().model_dump_json()
            targets = list(viewers)
            results = await asyncio.gather(*(c.send(text) for c in targets), return_exceptions=True)
            for c, r in zip(targets, results):
                if isinstance(r, Exception) and not isinstance(r, asyncio.TimeoutError):
                    viewers.discard(c)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        executor.start()
        task = asyncio.create_task(push_status())
        log.info("树莓派服务已启动，驱动 %s，数据目录 %s", driver_name, DATA_DIR)
        yield
        task.cancel()
        executor.stop()

    app = FastAPI(title="reBot_cine Pi", lifespan=lifespan)

    @app.get("/api/status")
    def get_status() -> dict:
        status = executor.status().model_dump(mode="json")
        return {**{key: status[key] for key in (
            "state", "is_sim", "fault", "robot_config_version",
        )}, "code_rev": code_rev}

    # ── control channel ─────────────────────────────────────────────────

    def clock_reply(text: str) -> CommandResult | None:
        """The board's clock, for the Mac to measure its offset. None: not a clock command."""
        if '"clock"' not in text:
            return None
        try:
            cmd = Command.model_validate_json(text)
        except ValidationError:
            return None
        if cmd.type != CommandType.CLOCK:
            return None
        return CommandResult(request_id=cmd.request_id, ok=True, data={"time": time.time()})

    def run_command(client_id: str, conn: Conn, text: str) -> CommandResult:
        try:
            cmd = Command.model_validate_json(text)
        except ValidationError as e:
            try:
                rid = str(json.loads(text).get("request_id", ""))
            except Exception:
                rid = ""
            return CommandResult(request_id=rid, ok=False, message=f"命令格式不对：{e.errors()[0]['msg']}")
        if cmd.request_id in replies:
            return replies[cmd.request_id]
        result = dispatch(client_id, conn, cmd)
        if not result.ok and conn.closed:
            return result  # refused only because the connection is gone: a retry may still run
        replies[cmd.request_id] = result
        while len(replies) > SEEN_REQUESTS:
            replies.popitem(last=False)
        return result

    def dispatch(client_id: str, conn: Conn, cmd: Command) -> CommandResult:
        def fail(code, message):
            return CommandResult(request_id=cmd.request_id, ok=False, error_code=code, message=message)

        try:
            if cmd.type == CommandType.SET_CAMERA:
                try:
                    profile = store.camera(cmd.payload.name)
                except (KeyError, ValueError):
                    return fail(ErrorCode.UNKNOWN_CAMERA, f"相机库里没有 {cmd.payload.name}")
                executor.set_camera(client_id, conn, profile)
                store.set_active_camera(profile.name)
                return CommandResult(request_id=cmd.request_id, ok=True)
            if cmd.type == CommandType.MOVE_TO_JOINTS:
                executor.move_to(client_id, conn, cmd.payload.q)
                return CommandResult(request_id=cmd.request_id, ok=True)
            if cmd.type == CommandType.MOVE_TO_KEYPOSE:
                executor.check_owner(client_id, conn)
                try:
                    keypose = store.keypose(cmd.payload.id)
                except (KeyError, ValueError):
                    return fail(None, f"关键姿态库里没有 {cmd.payload.id}")
                executor.move_to(client_id, conn, keypose.q)
                return CommandResult(request_id=cmd.request_id, ok=True)
            if cmd.type == CommandType.SAVE_KEYPOSE:
                q, pose, camera = executor.keypose_snapshot(client_id, conn)
                kp = KeyPose(
                    id=str(uuid.uuid4()), name=cmd.payload.name, q=q, pose=pose,
                    camera=camera, thumb=cmd.payload.thumb,
                )
                store.save_keypose(kp)
                return CommandResult(request_id=cmd.request_id, ok=True, data={"id": kp.id})
            if cmd.type == CommandType.CALIBRATE_PAYLOAD:
                executor.check_owner(client_id, conn)
                if cmd.payload.name != store.active_camera_name():
                    return fail(ErrorCode.UNKNOWN_CAMERA, f"{cmd.payload.name} 不是当前挂载的相机")
            return executor.handle(client_id, conn, cmd)
        except Rejected as r:
            return fail(r.code, r.message)

    @app.websocket("/ws/control")
    async def control_ws(ws: WebSocket, client_id: str):
        await ws.accept()
        conn = Conn(ws)
        if replaced := control.get(client_id):
            replaced.closed = True
        control[client_id] = conn  # a newer connection of the same client takes over
        viewers.add(conn)
        executor.client_connected(client_id)
        log.info("控制通道连上：%s", client_id)
        inbox: asyncio.Queue[str] = asyncio.Queue(QUEUED_COMMANDS)

        async def read() -> None:
            try:
                while True:
                    text = await ws.receive_text()
                    if inbox.full():
                        log.warning("排队的命令太多，断开：%s", client_id)
                        return  # never wait here: a disconnect has to be seen behind it
                    inbox.put_nowait(text)
            finally:
                conn.closed = True  # at once, before the cleanup below gets to run

        async def work() -> None:
            while True:
                text = await inbox.get()
                if clock := clock_reply(text):  # answered at once, no control needed (dual-arm design, 六之一)
                    await conn.send(clock.model_dump_json())
                    continue
                if control.get(client_id) is not conn:
                    rid = ""
                    with contextlib.suppress(Exception):
                        rid = str(json.loads(text).get("request_id", ""))
                    result = CommandResult(request_id=rid, ok=False, error_code=ErrorCode.NOT_OWNER,
                                           message="同一身份的新页面已经接管，这个页面只能查看")
                else:
                    result = await run_in_threadpool(run_command, client_id, conn, text)
                await conn.send(result.model_dump_json())

        # Reading never waits for a command: a disconnect counts at once, and what is still queued is dropped.
        tasks = [asyncio.create_task(read()), asyncio.create_task(work())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, asyncio.TimeoutError, RuntimeError):
            pass
        finally:
            conn.closed = True
            for task in tasks:
                task.cancel()
                task.add_done_callback(lambda t: t.cancelled() or t.exception())  # collect how it ended
            viewers.discard(conn)
            if control.get(client_id) is conn:  # a late close of a replaced connection is ignored
                del control[client_id]
                executor.client_disconnected(client_id)
                log.info("控制通道断开：%s", client_id)

    # ── teleop channel ──────────────────────────────────────────────────

    @app.websocket("/ws/teleop")
    async def teleop_ws(ws: WebSocket, client_id: str):
        await ws.accept()
        teleop[client_id] = ws
        page = control.get(client_id)  # this teleop channel belongs to that control connection
        last_seq: int | None = None  # per connection: a reloaded page starts counting again
        try:
            while True:
                text = await ws.receive_text()
                if teleop.get(client_id) is not ws or page is None or page.closed:
                    continue
                try:
                    cmd = TeleopCmd.model_validate_json(text)
                except ValidationError:
                    continue
                if last_seq is not None and cmd.seq <= last_seq:
                    continue
                if executor.teleop(client_id, cmd):
                    last_seq = cmd.seq
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if teleop.get(client_id) is ws:
                del teleop[client_id]

    # ── storage API ─────────────────────────────────────────────────────

    def conflict(r: Rejected) -> HTTPException:
        return HTTPException(409, {"code": r.code, "message": r.message})

    @app.get("/api/robot_config")
    def get_robot_config() -> RobotConfig:
        return store.robot_config()

    @app.put("/api/robot_config")
    def put_robot_config(config: RobotConfig) -> RobotConfig:
        new = config.model_copy(update={"version": store.robot_config().version + 1})
        try:
            executor.update_config(config=new)
        except Rejected as r:
            raise conflict(r)
        except Exception as e:
            raise HTTPException(400, f"配置不能用：{e}")
        return store.save_robot_config(new, bump=False)

    @app.get("/api/cameras")
    def get_cameras() -> list[CameraProfile]:
        return store.cameras()

    @app.get("/api/cameras/{name}")
    def get_camera(name: str) -> CameraProfile:
        return _get(store.camera, name)

    @app.put("/api/cameras/{name}")
    def put_camera(name: str, profile: CameraProfile) -> CameraProfile:
        if profile.name != name:
            raise HTTPException(400, "名字和地址不一致")
        try:
            old = store.camera(name).version
        except KeyError:
            old = 0
        except ValueError as e:
            raise HTTPException(400, str(e))
        new = profile.model_copy(update={"version": old + 1})
        if name == store.active_camera_name():
            try:
                executor.update_config(camera=new)
            except Rejected as r:
                raise conflict(r)
        return store.save_camera(new, bump=False)

    @app.delete("/api/cameras/{name}")
    def delete_camera(name: str) -> None:
        try:
            store.delete_camera(name)
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.get("/api/projects")
    def get_projects() -> list[Project]:
        return store.projects()

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> Project:
        return _get(store.project, project_id)

    @app.put("/api/projects/{project_id}")
    def put_project(project_id: str, project: Project) -> Project:
        """The later updated_at wins; the copy that was kept is returned."""
        if project.id != project_id:
            raise HTTPException(400, "id 和地址不一致")
        # Each board keeps the whole project (dual-arm design, 七之三). A track with another joint count
        # is the other arm's (another model) and is kept as it is; a track must not mix joint counts.
        if any(len({len(n.q) for n in t.nodes}) > 1 for t in project.tracks.values()):
            raise HTTPException(409, "VERSION_MISMATCH：同一轨里的节点关节数不一致")
        with contextlib.suppress(KeyError):
            stored = store.project(project_id)
            if stored.updated_at > project.updated_at:
                return stored
        return _call(store.save_project, project)

    @app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str) -> None:
        _call(store.delete_project, project_id)

    @app.get("/api/keyposes")
    def get_keyposes() -> list[KeyPose]:
        return store.keyposes()

    @app.get("/api/keyposes/{keypose_id}")
    def get_keypose(keypose_id: str) -> KeyPose:
        return _get(store.keypose, keypose_id)

    @app.put("/api/keyposes/{keypose_id}")
    def put_keypose(keypose_id: str, keypose: KeyPose = Body()) -> KeyPose:
        """Used for renaming: send the key pose back with the new name."""
        if keypose.id != keypose_id:
            raise HTTPException(400, "id 和地址不一致")
        if len(keypose.q) != len(store.robot_config().joint_names):
            raise HTTPException(409, "VERSION_MISMATCH：关键姿态关节数与当前配置不一致")
        return _call(store.save_keypose, keypose)

    @app.delete("/api/keyposes/{keypose_id}")
    def delete_keypose(keypose_id: str) -> None:
        _call(store.delete_keypose, keypose_id)

    return app


def _get(fn, key):
    try:
        return fn(key)
    except KeyError:
        raise HTTPException(404, f"没有 {key}")
    except ValueError as e:
        raise HTTPException(400, str(e))


def _call(fn, arg):
    try:
        return fn(arg)
    except ValueError as e:
        raise HTTPException(400, str(e))
