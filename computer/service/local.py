"""Mac 本地共享服务：HTTP 和 AI 使用相同的缓存、同步及编排逻辑。

Two arm slots (dual-arm design): each arm has its own cache of robot config, camera library and key
poses in data/computer/arms/<arm>/, and its own project sync stamps there. A project has one track per
arm it uses (Project v2); the project cache (data/computer/projects/) is one for both arms, and both
boards keep a whole copy. An arm sees the projects whose track of it is missing or has its joint
count, and syncs them with its own board. Calls without an arm are for arm A.
"""
from __future__ import annotations

import json
import logging
import shutil
import threading
import urllib.error
import urllib.request
from contextvars import ContextVar
from contextlib import nullcontext
from functools import wraps
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from fastapi import HTTPException
from pydantic import TypeAdapter

from computer import arms as arms_file
from shared.contracts import (ArmEntry, ArmId, ArmList, ErrorCode, Issue, Scene, LocalEvent, CameraProfile, KeyPose,
                              PlanResult, Project, RobotConfig)
from shared.library import Store
from shared.planner import plan
from shared.planner.collision import pair_checker
from shared.validation import ArmModel

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data" / "computer"
ROBOT_DIR = ROOT / "shared" / "robot"
WEB_DIST = ROOT / "computer" / "web" / "dist"
BOARD_NAMES = {"rdk": "RDK", "pi": "树莓派", "p7": "P7"}
PI_TIMEOUT = 2.0  # s, one request to the Pi; no retries here
AI_ARM: ArmId = "a"  # dual-arm step 1: the AI tools read and propose for arm A only (step 4 adds an arm parameter)

log = logging.getLogger("computer")


def load_arm_list() -> ArmList:
    """data/computer/arms.json (computer/arms.py); made from the old single-board files on first run."""
    return ArmList.model_validate(arms_file.load())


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
    """data/computer/scene.json (shared/contracts/scene.py); written with DEFAULT_SCENE on first read."""
    path = DATA_DIR / "scene.json"
    if not path.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(DEFAULT_SCENE, indent=2) + "\n", encoding="utf-8")
    return Scene.model_validate_json(path.read_text(encoding="utf-8"))


def arm_entry(arm: str) -> ArmEntry:
    try:
        return load_arm_list().get(arm)
    except KeyError:
        raise HTTPException(404, f"arms.json 里没有 {arm.upper()} 臂")


def move_old_cache() -> None:
    """The single-board cache (data/computer/robot_config.json, cameras/, keyposes/,
    projects_synced.json) becomes arm A's, once. Copied, not moved: older code still reads it."""
    a = DATA_DIR / "arms" / "a"
    if a.exists():
        return
    a.mkdir(parents=True)
    for name in ("robot_config.json", "cameras", "keyposes", "projects_synced.json"):
        old = DATA_DIR / name
        if old.is_dir():
            shutil.copytree(old, a / name)
        elif old.exists():
            shutil.copy2(old, a / name)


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
        move_old_cache()
        self.store = Store(DATA_DIR)  # the project cache; robot config, cameras and key poses are per arm (cache())
        self.caches: dict[str, Store] = {}
        self._emit = emit
        self.conversation = None
        self.arm_lock = threading.Lock()
        self.planned_trajectories = {}
        self.other_plans: dict[tuple, PlanResult] = {}  # the other arm's track, for the check between the arms
        self.arm_cache: dict[str, ArmModel] = {}
        self.edit_lock = threading.RLock()

    def cache(self, arm: str) -> Store:
        """This arm's cache of robot config, camera library and key poses."""
        if arm not in self.caches:
            self.caches[arm] = Store(DATA_DIR / "arms" / arm)
        return self.caches[arm]

    def emit(self, event):
        source, turn_id = event_origin.get()
        if event.source in ("web", "sync"):
            event = event.model_copy(update={"source": source, "turn_id": turn_id})
        if self.conversation and event.kind in ("project_saved", "project_deleted"):
            self.conversation.record_project(event)
        self._emit(event)

    def _url(self, arm: str, path: str) -> tuple[str, str]:
        a = arm_entry(arm)
        return f"http://{a.host}:{a.port}{path}", f"{a.name} 臂的{BOARD_NAMES[a.board]} {a.host}:{a.port}"

    def pi_get(self, path: str, arm: str = AI_ARM):
        url, where = self._url(arm, path)
        try:
            with urllib.request.urlopen(url, timeout=PI_TIMEOUT) as r:
                return json.loads(r.read())
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise HTTPException(502, f"连不上{where}：{getattr(e, 'reason', e)}")

    def pi_send(self, method: str, path: str, body: dict | None = None, arm: str = AI_ARM):
        """One write request to the Pi; its HTTP errors come back to the page unchanged."""
        url, where = self._url(arm, path)
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=PI_TIMEOUT) as r:
                text = r.read()
                return json.loads(text) if text else None
        except urllib.error.HTTPError as e:
            detail = json.loads(e.read() or b"{}").get("detail", str(e))
            raise HTTPException(e.code, detail)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise HTTPException(502, f"连不上{where}：{getattr(e, 'reason', e)}")

    @serialized
    def sync(self, arm: ArmId = AI_ARM) -> dict:
        """Replace this arm's cache with its board's robot config, camera library and key poses."""
        config = RobotConfig.model_validate(self.pi_get("/api/robot_config", arm))
        cameras = TypeAdapter(list[CameraProfile]).validate_python(self.pi_get("/api/cameras", arm))
        keyposes = TypeAdapter(list[KeyPose]).validate_python(self.pi_get("/api/keyposes", arm))
        if any(len(k.q) != len(config.joint_names) for k in keyposes):
            raise HTTPException(409, "VERSION_MISMATCH：关键姿态关节数与当前配置不一致")
        store = self.cache(arm)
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
        log.info("%s 臂已同步：配置 v%d，相机 %d 个，关键姿态 %d 个", arm.upper(), config.version, len(cameras), len(keyposes))
        return {"robot_config_version": config.version, "cameras": len(cameras), "keyposes": len(keyposes)}

    def get_robot_config(self, arm: ArmId = AI_ARM) -> RobotConfig:
        return self.cache(arm).robot_config()

    def get_cameras(self, arm: ArmId = AI_ARM) -> list[CameraProfile]:
        return self.cache(arm).cameras()

    @serialized
    def put_camera(self, name: str, profile: CameraProfile, arm: ArmId = AI_ARM) -> CameraProfile:
        saved = CameraProfile.model_validate(self.pi_send("PUT", f"/api/cameras/{name}", profile.model_dump(mode="json"), arm))
        self.sync(arm)
        return saved

    @serialized
    def delete_camera(self, name: str, arm: ArmId = AI_ARM) -> None:
        self.pi_send("DELETE", f"/api/cameras/{name}", arm=arm)
        self.sync(arm)

    def get_keyposes(self, arm: ArmId = AI_ARM) -> list[KeyPose]:
        return self.cache(arm).keyposes()

    def get_projects(self, arm: ArmId = AI_ARM) -> list[Project]:
        """The projects this arm can open: one with a track of another joint count than its arm has
        now (an old project of another arm model) stays in the cache, hidden."""
        return [p for p in self.store.projects() if not self.other_arm(p, arm)]

    @serialized
    @project_write
    def put_project(self, project_id: str, project: Project, source: str = "web", turn_id: str | None = None,
                    arm: ArmId = AI_ARM) -> Project:
        """Save to the Mac cache only; "同步工程" takes it to the Pi (data doc, section 七)."""
        if project.id != project_id:
            raise HTTPException(400, "工程 id 和地址里的不一致")
        config = self.cache(arm).robot_config()
        if self.other_arm(project, arm):
            raise HTTPException(409, "VERSION_MISMATCH：工程关节数与当前配置不一致")
        tracks = dict(project.tracks)
        if arm in tracks:  # edited on this arm: its track is for this arm's config now
            tracks[arm] = tracks[arm].model_copy(update={"robot_config_version": config.version})
        saved = self.store.save_project(project.model_copy(update={
            "updated_at": datetime.now(timezone.utc), "tracks": tracks}))
        self.emit(LocalEvent(kind="project_saved", project_id=saved.id, project=saved, source=source, turn_id=turn_id))
        return saved

    def _stamps_path(self, arm: str) -> Path:
        return self.cache(arm).root / "projects_synced.json"  # project id → its updated_at at the last project sync

    def synced_stamps(self, arm: ArmId = AI_ARM) -> dict[str, str]:
        path = self._stamps_path(arm)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def write_stamps(self, stamps: dict[str, str], arm: ArmId = AI_ARM) -> None:
        self._stamps_path(arm).write_text(json.dumps(stamps, indent=1) + "\n", encoding="utf-8")

    def project_sync_state(self, arm: ArmId = AI_ARM) -> dict:
        """Ids of this arm's cached projects changed since its last project sync (or never synced)."""
        stamps = self.synced_stamps(arm)
        return {"unsynced": [p.id for p in self.store.projects()
                             if not self.other_arm(p, arm) and stamps.get(p.id) != p.updated_at.isoformat()]}

    def other_arm(self, project: Project, arm: ArmId = AI_ARM) -> bool:
        """A track was recorded with another joint count than its arm has now (an older project of
        another arm model): no arm opens or syncs it. Tracks of an arm not in arms.json do not count."""
        slots = {a.id for a in load_arm_list().arms}
        for k, track in project.tracks.items():
            if k in slots:
                n = len(self.cache(k).robot_config().joint_names)
                if any(len(node.q) != n for node in track.nodes):
                    return True
        return False

    @project_write
    def keep_synced(self, project_id: str, project: Project, arm: ArmId = AI_ARM) -> Project:
        if self.other_arm(project, arm):
            raise HTTPException(409, "VERSION_MISMATCH：工程关节数与当前配置不一致")
        kept = self.store.save_project(project)
        self.emit(LocalEvent(kind="project_saved", project_id=project_id, project=kept, source="sync"))
        return kept

    @serialized
    def sync_projects(self, arm: ArmId = AI_ARM) -> dict:
        """Only on "同步工程", with this arm's board: the later saved copy of each project wins on both
        sides; one that is only on one side is copied to the other. Nothing is backed up. Projects of
        another joint count are skipped on both sides and keep their old sync stamps."""
        remote = {p.id: p for p in TypeAdapter(list[Project]).validate_python(self.pi_get("/api/projects", arm))}
        local = {p.id: p for p in self.store.projects()}
        pushed = pulled = skipped = 0
        old = self.synced_stamps(arm)
        stamps: dict[str, str] = {}
        for pid in remote.keys() | local.keys():
            mine, theirs = local.get(pid), remote.get(pid)
            if any(p is not None and self.other_arm(p, arm) for p in (mine, theirs)):
                skipped += 1
                if pid in old:
                    stamps[pid] = old[pid]
                continue
            if theirs is None or (mine is not None and mine.updated_at > theirs.updated_at):
                kept = Project.model_validate(self.pi_send("PUT", f"/api/projects/{pid}", mine.model_dump(mode="json", by_alias=True), arm))
                pushed += 1
                if kept.updated_at != mine.updated_at:  # the Pi had a later one after all
                    self.keep_synced(kept.id, kept, arm=arm)
                    pulled += 1
            elif mine is None or theirs.updated_at > mine.updated_at:
                kept = self.keep_synced(theirs.id, theirs, arm=arm)
                pulled += 1
            else:
                kept = mine
            stamps[pid] = kept.updated_at.isoformat()
        self.write_stamps(stamps, arm)
        self.emit(LocalEvent(kind="cache_changed", source="sync"))
        log.info("%s 臂工程已同步：推送 %d 个，拉回 %d 个，跳过其他机械臂的 %d 个", arm.upper(), pushed, pulled, skipped)
        return {"pushed": pushed, "pulled": pulled, "skipped": skipped}

    @serialized
    @project_write
    def delete_project(self, project_id: str, source: str = "web", turn_id: str | None = None, arm: ArmId = AI_ARM) -> None:
        """Only while every arm's board answers (each keeps a whole copy): delete there first, then here."""
        arms = [a.id for a in load_arm_list().arms]
        for other in arms:
            self.pi_get("/api/status", other)  # all reachable before anything is deleted
        for other in arms:
            self.pi_send("DELETE", f"/api/projects/{project_id}", arm=other)
        self.store.delete_project(project_id)
        self.emit(LocalEvent(kind="project_deleted", project_id=project_id, source=source, turn_id=turn_id))
        for other in {a.id for a in load_arm_list().arms}:
            stamps = self.synced_stamps(other)
            if stamps.pop(project_id, None) is not None:
                self.write_stamps(stamps, other)

    @serialized
    def put_keypose(self, keypose_id: str, keypose: KeyPose, arm: ArmId = AI_ARM) -> KeyPose:
        """Rename: the Pi keeps the key pose library; the cache follows by a sync."""
        saved = KeyPose.model_validate(self.pi_send("PUT", f"/api/keyposes/{keypose_id}", keypose.model_dump(mode="json"), arm))
        self.sync(arm)
        return saved

    @serialized
    def delete_keypose(self, keypose_id: str, arm: ArmId = AI_ARM) -> None:
        self.pi_send("DELETE", f"/api/keyposes/{keypose_id}", arm=arm)
        self.sync(arm)

    @serialized
    def post_plan(self, project: Project, arm: ArmId = AI_ARM) -> PlanResult:
        """Plan the project's track of this arm, with this arm's cached config and camera. With both
        arms placed in the scene (data/computer/scene.json) and a track for each, the other track is
        planned too and the two trajectories are checked against each other: too close is a COLLISION
        issue of this track."""
        track = project.tracks.get(arm)
        if track is None:
            raise HTTPException(409, f"工程「{project.name}」没有 {arm_entry(arm).name} 臂的轨")
        result = self._plan_track(project, arm)
        arms = {a.id: a for a in load_arm_list().arms}
        placed = {p.arm: p for p in load_scene().arms}
        other = next((k for k in project.tracks if k != arm), None)
        if (not result.ok or other is None or other not in arms or arm not in placed or other not in placed
                or len(project.tracks[other].nodes) < 2):
            return result
        key = (other, project.tracks[other].model_dump_json(), self.cache(other).robot_config().model_dump_json())
        other_result = self.other_plans.get(key)
        if other_result is None:
            other_result = self._plan_track(project, other, keep=False)
            self.other_plans[key] = other_result
            if len(self.other_plans) > 8:
                self.other_plans.pop(next(iter(self.other_plans)))
        if not other_result.ok:
            issue = Issue(code=ErrorCode.COLLISION,
                          message=f"{arms[other].name} 臂那条轨编排没通过，两台之间的碰撞查不了，先把它改好")
        else:
            pair = [(arms[k].name, self.cache(k).robot_config().mjcf, (tuple(placed[k].pos), placed[k].yaw))
                    for k in (arm, other)]
            mine, theirs = result.trajectory, other_result.trajectory
            hit = pair_checker(pair).check(np.asarray(mine.q), np.asarray(theirs.q), mine.dt)
            if hit is None:
                return result
            issue = Issue(code=ErrorCode.COLLISION, message=hit.message(mine.dt), time=hit.index * mine.dt)
        self.planned_trajectories.pop(result.trajectory.id, None)
        return result.model_copy(update={"ok": False, "trajectory": None, "issues": [*result.issues, issue]})

    def _plan_track(self, project: Project, arm: ArmId, keep: bool = True) -> PlanResult:
        """keep: remember the trajectory for the run proposals (only the arm being planned)."""
        track = project.tracks[arm]
        store = self.cache(arm)
        config = store.robot_config()
        try:
            camera = store.camera(track.camera.name)
        except KeyError:
            raise HTTPException(404, f"本地缓存里没有相机 {track.camera.name}，先同步")
        with self.arm_lock:
            key = config.model_dump_json()
            if key not in self.arm_cache:
                if len(self.arm_cache) >= 2:  # one model per arm
                    self.arm_cache.pop(next(iter(self.arm_cache)))
                self.arm_cache[key] = ArmModel(config)
            result = plan(project, arm, config, camera, self.arm_cache[key])
            if keep and result.trajectory is not None:
                self.planned_trajectories[result.trajectory.id] = result.trajectory
                if len(self.planned_trajectories) > 100:
                    self.planned_trajectories.pop(next(iter(self.planned_trajectories)))
            return result
