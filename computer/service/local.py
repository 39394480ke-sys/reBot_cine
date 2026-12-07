"""Mac 本地共享服务：HTTP 和 AI 使用相同的缓存、同步及编排逻辑。"""
from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from math import isfinite
from contextvars import ContextVar
from contextlib import nullcontext
from functools import wraps
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, Field, TypeAdapter

from shared.contracts import CameraProfile, ErrorCode, Issue, Joints, KeyPose, LocalEvent, PlanResult, Project, RobotConfig, Scene
from shared.library import Store
from shared.planner import plan
from shared.planner.collision import checker, pair_checker
from shared.validation import ArmModel

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data" / "computer"
ROBOT_DIR = ROOT / "shared" / "robot"
WEB_DIST = ROOT / "computer" / "web" / "dist"
SETTINGS = DATA_DIR / "settings.json"
SYNCED = DATA_DIR / "projects_synced.json"  # project id → its updated_at at the last project sync
BOARD_NAMES = {"rdk": "RDK", "pi": "树莓派", "p7": "P7"}
PI_TIMEOUT = 2.0  # s, one request to the Pi; no retries here

log = logging.getLogger("computer")


class Settings(BaseModel):
    pi_host: str = "192.168.127.10"  # RDK X5; scripts/use_board.sh rewrites the file when switching
    pi_port: int = 8000
    sim_secondary_port: int | None = Field(default=None, ge=1, le=65535)
    board: Literal["rdk", "pi", "p7"] = "rdk"  # main controller board, named in the page text


def load_settings() -> Settings:
    """Created with the defaults on first run; edit the file to point at another Pi."""
    if not SETTINGS.exists():
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(Settings().model_dump_json(indent=2) + "\n", encoding="utf-8")
    return Settings.model_validate_json(SETTINGS.read_text(encoding="utf-8"))


# P7 base: front face (+X) 50.8 mm from the base centre (base_link mesh); front face 380 mm from the
# turntable centre, so base centre 0.4308 m away. Prop arm A on the right facing -X, camera arm B in
# front facing +Y (user's top-view sketch, 2026-12-06; 420 → 380 mm on 2026-12-07 so overhead shots are not at full stretch).
P7_BASE_FRONT = 0.0508
DEFAULT_SCENE = {
    "arms": [
        {"arm": "a", "pos": [0.38 + P7_BASE_FRONT, 0.0, 0.0], "yaw": 3.141592653589793},
        {"arm": "b", "pos": [0.0, -(0.38 + P7_BASE_FRONT), 0.0], "yaw": 1.5707963267948966},
    ],
    "turntable_diameter": 0.12,
    "target": [0.0, 0.0, 0.07],
}


def load_scene() -> Scene:
    """Use the upstream desk layout unless this console has a local scene file."""
    try:
        content = (DATA_DIR / "scene.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        return Scene.model_validate(DEFAULT_SCENE)
    return Scene.model_validate_json(content)


sim_arm = ContextVar("sim_arm", default=1)


def controller_settings() -> Settings:
    s = load_settings()
    if sim_arm.get() == 2:
        if s.pi_host != "127.0.0.1" or not s.sim_secondary_port or s.sim_secondary_port == s.pi_port:
            raise HTTPException(409, "没有配置第二台本地仿真机械臂")
        return s.model_copy(update={"pi_port": s.sim_secondary_port})
    return s


event_origin = ContextVar("event_origin", default=("web", None))


def project_write(fn):
    @wraps(fn)
    def call(self, project_id, *args, **kwargs):
        source, turn_id = event_origin.get()
        source = kwargs.get("source", source)
        turn_id = kwargs.get("turn_id", turn_id)
        guard = self.conversation.project_write(project_id, source, turn_id) if self.conversation else nullcontext()
        try:
            with guard:
                return fn(self, project_id, *args, **kwargs)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    return call


def serialized(fn):
    @wraps(fn)
    def call(self, *args, **kwargs):
        with self.edit_lock:
            return fn(self, *args, **kwargs)
    return call


class LocalService:
    """HTTP 与 AI 共用的缓存、同步及编排入口。"""

    def __init__(self, emit):
        self.store = Store(DATA_DIR)
        self._sim2_store: Store | None = None
        self._emit = emit
        self.conversation = None
        self.arm_lock = threading.Lock()
        self.planned_trajectories = {}
        self.other_plans: dict[tuple[str, str, str], PlanResult] = {}
        self.arm_cache: dict[str, ArmModel] = {}
        self.edit_lock = threading.RLock()

    def secondary_store(self) -> Store:
        settings = load_settings()
        if settings.pi_host != "127.0.0.1" or not settings.sim_secondary_port or settings.sim_secondary_port == settings.pi_port:
            raise HTTPException(404, "第二台仿真机械臂未配置")
        if self._sim2_store is None:
            self._sim2_store = Store(DATA_DIR / "sim_arm_2")
        return self._sim2_store

    @property
    def arm_store(self) -> Store:
        return self.secondary_store() if sim_arm.get() == 2 else self.store

    def emit(self, event):
        source, turn_id = event_origin.get()
        if event.source in ("web", "sync"):
            event = event.model_copy(update={"source": source, "turn_id": turn_id})
        if self.conversation and event.kind in ("project_saved", "project_deleted"):
            self.conversation.record_project(event)
        self._emit(event)

    def pi_get(self, path: str):
        s = controller_settings()
        url = f"http://{s.pi_host}:{s.pi_port}{path}"
        try:
            with urllib.request.urlopen(url, timeout=PI_TIMEOUT) as r:
                return json.loads(r.read())
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise HTTPException(502, f"连不上{BOARD_NAMES[s.board]} {s.pi_host}:{s.pi_port}：{getattr(e, 'reason', e)}")

    def pi_send(self, method: str, path: str, body: dict | None = None):
        """One write request to the Pi; its HTTP errors come back to the page unchanged."""
        s = controller_settings()
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://{s.pi_host}:{s.pi_port}{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=PI_TIMEOUT) as r:
                text = r.read()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            detail = json.loads(e.read() or b"{}").get("detail", str(e))
            raise HTTPException(e.code, detail)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise HTTPException(502, f"连不上{BOARD_NAMES[s.board]} {s.pi_host}:{s.pi_port}：{getattr(e, 'reason', e)}")

    @serialized
    def sync(self) -> dict:
        """Replace the cache with the Pi's robot config, camera library and key poses."""
        config = RobotConfig.model_validate(self.pi_get("/api/robot_config"))
        cameras = TypeAdapter(list[CameraProfile]).validate_python(self.pi_get("/api/cameras"))
        keyposes = TypeAdapter(list[KeyPose]).validate_python(self.pi_get("/api/keyposes"))
        if any(len(k.q) != len(config.joint_names) for k in keyposes):
            raise HTTPException(409, "VERSION_MISMATCH：关键姿态关节数与当前配置不一致")
        store = self.arm_store
        store.save_robot_config(config, bump=False)
        for cam in cameras:
            store.save_camera(cam, bump=False)
        names = {cam.name for cam in cameras}
        for path in (store.root / "cameras").glob("*.json"):
            if path.stem not in names:
                path.unlink()
        ids = {kp.id for kp in keyposes}
        for kp in keyposes:
            store.save_keypose(kp)
        for kp in store.keyposes():
            if kp.id not in ids:
                store.delete_keypose(kp.id)
        self.emit(LocalEvent(kind="cache_changed", source="web"))
        log.info("已同步：配置 v%d，相机 %d 个，关键姿态 %d 个", config.version, len(cameras), len(keyposes))
        return {"robot_config_version": config.version, "cameras": len(cameras), "keyposes": len(keyposes)}

    def get_robot_config(self) -> RobotConfig:
        return self.arm_store.robot_config()

    def get_cameras(self) -> list[CameraProfile]:
        return self.arm_store.cameras()

    @serialized
    def put_camera(self, name: str, profile: CameraProfile) -> CameraProfile:
        saved = CameraProfile.model_validate(self.pi_send("PUT", f"/api/cameras/{name}", profile.model_dump(mode="json")))
        self.sync()
        return saved

    @serialized
    def delete_camera(self, name: str) -> None:
        self.pi_send("DELETE", f"/api/cameras/{name}")
        self.sync()

    def get_keyposes(self) -> list[KeyPose]:
        return self.arm_store.keyposes()

    def get_projects(self) -> list[Project]:
        """The current arm's projects only: those of another arm stay in the cache, hidden."""
        return [p for p in self.store.projects() if not self.other_arm(p)]

    @serialized
    @project_write
    def put_project(self, project_id: str, project: Project, source: str = "web", turn_id: str | None = None) -> Project:
        """Save to the Mac cache only; "同步工程" takes it to the Pi (data doc, section 七)."""
        if project.id != project_id:
            raise HTTPException(400, "工程 id 和地址里的不一致")
        tracks = [(project, self.store.robot_config())]
        if project.arm2 is not None:
            tracks.append((project.arm2, self.secondary_store().robot_config()))
        if any(len(n.q) != len(config.joint_names) for track, config in tracks for n in track.nodes):
            raise HTTPException(409, "VERSION_MISMATCH：工程关节数与轨道对应的机械臂配置不一致")
        version = self.arm_store.robot_config().version
        update = {"updated_at": datetime.now(timezone.utc)}
        if sim_arm.get() == 2:
            if project.arm2 is not None:
                update["arm2"] = project.arm2.model_copy(update={"robot_config_version": version})
        else:
            update["robot_config_version"] = version
        saved = self.store.save_project(project.model_copy(update=update))
        self.emit(LocalEvent(kind="project_saved", project_id=saved.id, project=saved, source=source, turn_id=turn_id))
        return saved

    def synced_stamps(self) -> dict[str, str]:
        return json.loads(SYNCED.read_text(encoding="utf-8")) if SYNCED.exists() else {}

    def write_stamps(self, stamps: dict[str, str]) -> None:
        SYNCED.write_text(json.dumps(stamps, indent=1) + "\n", encoding="utf-8")

    def project_sync_state(self) -> dict:
        """Ids of the cached projects changed since the last project sync (or never synced)."""
        stamps = self.synced_stamps()
        return {"unsynced": [p.id for p in self.store.projects()
                             if not self.other_arm(p) and stamps.get(p.id) != p.updated_at.isoformat()]}

    def other_arm(self, project: Project) -> bool:
        """Recorded on an arm with another joint count (one Mac cache serves every board): the
        board would refuse it, so project sync leaves it alone."""
        n = len(self.store.robot_config().joint_names)
        return any(len(node.q) != n for node in project.nodes)

    @project_write
    def keep_synced(self, project_id: str, project: Project) -> Project:
        if any(len(n.q) != len(self.store.robot_config().joint_names) for n in project.nodes):
            raise HTTPException(409, "VERSION_MISMATCH：工程关节数与当前配置不一致")
        kept = self.store.save_project(project)
        self.emit(LocalEvent(kind="project_saved", project_id=project_id, project=kept, source="sync"))
        return kept

    @serialized
    def sync_projects(self) -> dict:
        """Only on "同步工程": the later saved copy of each project wins on both sides; one that is
        only on one side is copied to the other. Nothing is backed up. Projects of another arm
        (other joint count) are skipped on both sides and keep their old sync stamps."""
        remote = {p.id: p for p in TypeAdapter(list[Project]).validate_python(self.pi_get("/api/projects"))}
        local = {p.id: p for p in self.store.projects()}
        pushed = pulled = skipped = 0
        old = self.synced_stamps()
        stamps: dict[str, str] = {}
        for pid in remote.keys() | local.keys():
            mine, theirs = local.get(pid), remote.get(pid)
            if any(p is not None and self.other_arm(p) for p in (mine, theirs)):
                skipped += 1
                if pid in old:
                    stamps[pid] = old[pid]
                continue
            if theirs is None or (mine is not None and mine.updated_at > theirs.updated_at):
                kept = Project.model_validate(self.pi_send("PUT", f"/api/projects/{pid}", mine.model_dump(mode="json", by_alias=True)))
                pushed += 1
                if kept.updated_at != mine.updated_at:  # the Pi had a later one after all
                    self.keep_synced(kept.id, kept)
                    pulled += 1
            elif mine is None or theirs.updated_at > mine.updated_at:
                kept = self.keep_synced(theirs.id, theirs)
                pulled += 1
            else:
                kept = mine
            stamps[pid] = kept.updated_at.isoformat()
        self.write_stamps(stamps)
        self.emit(LocalEvent(kind="cache_changed", source="sync"))
        log.info("工程已同步：推送 %d 个，拉回 %d 个，跳过其他机械臂的 %d 个", pushed, pulled, skipped)
        return {"pushed": pushed, "pulled": pulled, "skipped": skipped}

    @serialized
    @project_write
    def delete_project(self, project_id: str, source: str = "web", turn_id: str | None = None) -> None:
        """Only while the Pi answers: delete there first, then here."""
        self.pi_send("DELETE", f"/api/projects/{project_id}")
        self.store.delete_project(project_id)
        self.emit(LocalEvent(kind="project_deleted", project_id=project_id, source=source, turn_id=turn_id))
        stamps = self.synced_stamps()
        if stamps.pop(project_id, None) is not None:
            self.write_stamps(stamps)

    @serialized
    def put_keypose(self, keypose_id: str, keypose: KeyPose) -> KeyPose:
        """Rename: the Pi keeps the key pose library; the cache follows by a sync."""
        saved = KeyPose.model_validate(self.pi_send("PUT", f"/api/keyposes/{keypose_id}", keypose.model_dump(mode="json")))
        self.sync()
        return saved

    @serialized
    def delete_keypose(self, keypose_id: str) -> None:
        self.pi_send("DELETE", f"/api/keyposes/{keypose_id}")
        self.sync()

    def post_pose_clearance(self, q: Joints) -> Issue | None:
        """Read-only clearance check at one measured pose, with the planner's model and limits."""
        if not all(isfinite(angle) for angle in q):
            raise HTTPException(422, "关节角必须是有限数值")
        config = self.arm_store.robot_config()
        if len(q) != len(config.joint_names):
            raise HTTPException(422, "关节数与当前配置不一致")
        hit = checker(config).check(np.asarray([q]), [0])
        return Issue(code=ErrorCode.COLLISION, message=hit.clearance_message()) if hit else None

    @serialized
    def post_plan(self, project: Project) -> PlanResult:
        arm = sim_arm.get()
        try:
            track = project.for_arm(arm)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        with self.arm_lock:
            result = self._plan_track(track, self.arm_store)
            if result.trajectory is None:
                return result
            issue = self._pair_issue(project, arm, track, result)
            if issue is not None:
                return result.model_copy(update={"ok": False, "trajectory": None, "issues": [*result.issues, issue]})
            self.planned_trajectories[result.trajectory.id] = result.trajectory
            if len(self.planned_trajectories) > 100:
                self.planned_trajectories.pop(next(iter(self.planned_trajectories)))
        return result

    def _plan_track(self, track: Project, store: Store) -> PlanResult:
        config = store.robot_config()
        try:
            camera = store.camera(track.camera.name)
        except KeyError:
            raise HTTPException(404, f"本地缓存里没有相机 {track.camera.name}，先同步") from None
        key = config.model_dump_json()
        if key not in self.arm_cache:
            if len(self.arm_cache) >= 4:
                self.arm_cache.pop(next(iter(self.arm_cache)))
            self.arm_cache[key] = ArmModel(config)
        return plan(track, config, camera, self.arm_cache[key])

    def _pair_issue(self, project: Project, arm: int, track: Project, result: PlanResult) -> Issue | None:
        settings = load_settings()
        if (project.arm2 is None or settings.pi_host != "127.0.0.1"
                or not settings.sim_secondary_port or settings.sim_secondary_port == settings.pi_port):
            return None
        other = 2 if arm == 1 else 1
        other_track = project.for_arm(other)
        if len(other_track.nodes) < 2 or not other_track.edges:
            return None
        placed = {1 if p.arm == "a" else 2: p for p in load_scene().arms}
        if not all(k in placed for k in (arm, other)):
            return None
        other_store = self.secondary_store() if other == 2 else self.store
        try:
            other_camera = other_store.camera(other_track.camera.name)
        except KeyError:
            return Issue(code=ErrorCode.COLLISION, message=f"机械臂 {other} 的相机未同步，无法核对双臂间距")
        other_config = other_store.robot_config()
        key = (other_track.model_dump_json(), other_config.model_dump_json(), other_camera.model_dump_json())
        if key not in self.other_plans:
            if len(self.other_plans) >= 8:
                self.other_plans.pop(next(iter(self.other_plans)))
            self.other_plans[key] = self._plan_track(other_track, other_store)
        theirs = self.other_plans[key].trajectory
        if theirs is None:
            return Issue(code=ErrorCode.COLLISION, message=f"机械臂 {other} 的轨道编排未通过，无法核对双臂间距")
        mine = result.trajectory
        assert mine is not None
        arms = [
            (f"机械臂 {k}", config.mjcf, (tuple(placed[k].pos), placed[k].yaw))
            for k, config in ((arm, self.arm_store.robot_config()), (other, other_config))
        ]
        hit = pair_checker(arms).check(
            np.asarray(mine.q), np.asarray(theirs.q), mine.dt,
            start_a=track.start_offset, start_b=other_track.start_offset, dt_b=theirs.dt,
        )
        if hit is None:
            return None
        return Issue(code=ErrorCode.COLLISION, message=hit.message(mine.dt), time=hit.index * mine.dt)
