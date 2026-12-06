"""JSON file storage for the robot config, camera library, projects and key poses.

The same code serves both sides:
- Raspberry Pi, root = data/pi/: the authoritative copy. Saving a config or camera bumps its version.
- Mac, root = data/computer/: a read-only cache. Cached copies are written with bump=False.

Layout under root:
    robot_config.json
    active_camera.json      {"name": "..."}  which camera is mounted now
    cameras/<name>.json
    projects/<id>.json
    keyposes/<id>.json
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from shared.contracts import NO_CAMERA, CameraProfile, KeyPose, Project, RobotConfig

ROBOT_DIR = Path(__file__).resolve().parents[1] / "robot"
FACTORY_DIR = ROBOT_DIR / "defaults"
# Factory RobotConfig of each arm, picked with `python -m pi.service --arm ...` the first time a data
# folder is used. Each arm keeps its own data folder (one checkout per arm), so nothing is mixed.
FACTORY_CONFIGS = {
    "rebot": FACTORY_DIR / "robot_config.json",
    "p7": ROBOT_DIR / "p7" / "defaults" / "robot_config.json",
    "turntable": ROBOT_DIR / "turntable" / "defaults" / "robot_config.json",
}

_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
M = TypeVar("M", bound=BaseModel)


class Store:
    def __init__(self, root: Path | str, factory_config: Path = FACTORY_CONFIGS["rebot"]):
        self.root = Path(root)
        self.factory_config = factory_config
        for sub in ("cameras", "projects", "keyposes"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)

    # ── robot config ────────────────────────────────────────────────────

    def robot_config(self) -> RobotConfig:
        """The current config; the factory template on first use."""
        path = self.root / "robot_config.json"
        if not path.exists():
            _write(path, _read(self.factory_config, RobotConfig))
        return _read(path, RobotConfig)

    def save_robot_config(self, config: RobotConfig, bump: bool = True) -> RobotConfig:
        if bump:
            config = config.model_copy(update={"version": self.robot_config().version + 1})
        _write(self.root / "robot_config.json", config)
        return config

    # ── camera library ──────────────────────────────────────────────────

    def cameras(self) -> list[CameraProfile]:
        self.camera(NO_CAMERA)  # make sure the built-in profile exists
        return [_read(p, CameraProfile) for p in sorted((self.root / "cameras").glob("*.json"))]

    def camera(self, name: str) -> CameraProfile:
        """Raises KeyError when there is no such camera."""
        path = self._camera_path(name)
        if not path.exists():
            if name != NO_CAMERA:
                raise KeyError(name)
            _write(path, _read(FACTORY_DIR / "cameras" / f"{NO_CAMERA}.json", CameraProfile))
        return _read(path, CameraProfile)

    def save_camera(self, profile: CameraProfile, bump: bool = True) -> CameraProfile:
        path = self._camera_path(profile.name)
        if bump:
            old = _read(path, CameraProfile).version if path.exists() else 0
            profile = profile.model_copy(update={"version": old + 1})
        _write(path, profile)
        return profile

    def delete_camera(self, name: str) -> None:
        if name == NO_CAMERA:
            raise ValueError("the built-in 'none' camera cannot be deleted")
        if name == self.active_camera_name():
            raise ValueError("the mounted camera cannot be deleted")
        self._camera_path(name).unlink(missing_ok=True)

    def active_camera_name(self) -> str:
        path = self.root / "active_camera.json"
        if not path.exists():
            return NO_CAMERA
        return json.loads(path.read_text(encoding="utf-8"))["name"]

    def set_active_camera(self, name: str) -> CameraProfile:
        """Raises KeyError when there is no such camera."""
        profile = self.camera(name)
        _write_json(self.root / "active_camera.json", {"name": name})
        return profile

    def _camera_path(self, name: str) -> Path:
        return self.root / "cameras" / f"{_check_name(name)}.json"

    # ── projects ────────────────────────────────────────────────────────

    def projects(self) -> list[Project]:
        return _read_all(self.root / "projects", Project)

    def project(self, project_id: str) -> Project:
        return _read_existing(self.root / "projects" / f"{_check_name(project_id)}.json", Project)

    def save_project(self, project: Project) -> Project:
        _write(self.root / "projects" / f"{_check_name(project.id)}.json", project)
        return project

    def delete_project(self, project_id: str) -> None:
        (self.root / "projects" / f"{_check_name(project_id)}.json").unlink(missing_ok=True)

    # ── key poses ───────────────────────────────────────────────────────

    def keyposes(self) -> list[KeyPose]:
        return _read_all(self.root / "keyposes", KeyPose)

    def keypose(self, keypose_id: str) -> KeyPose:
        return _read_existing(self.root / "keyposes" / f"{_check_name(keypose_id)}.json", KeyPose)

    def save_keypose(self, keypose: KeyPose) -> KeyPose:
        _write(self.root / "keyposes" / f"{_check_name(keypose.id)}.json", keypose)
        return keypose

    def rename_keypose(self, keypose_id: str, name: str) -> KeyPose:
        return self.save_keypose(self.keypose(keypose_id).model_copy(update={"name": name}))

    def delete_keypose(self, keypose_id: str) -> None:
        (self.root / "keyposes" / f"{_check_name(keypose_id)}.json").unlink(missing_ok=True)


def _check_name(name: str) -> str:
    """Names and ids become file names, so only letters, digits, '-' and '_' are allowed."""
    if not _NAME.match(name):
        raise ValueError(f"invalid name or id: {name!r}")
    return name


def _read(path: Path, model: type[M]) -> M:
    return model.model_validate_json(path.read_text(encoding="utf-8"))


def _read_existing(path: Path, model: type[M]) -> M:
    if not path.exists():
        raise KeyError(path.stem)
    return _read(path, model)


def _read_all(folder: Path, model: type[M]) -> list[M]:
    return [_read(p, model) for p in sorted(folder.glob("*.json"))]


def _write(path: Path, obj: BaseModel) -> None:
    _write_text(path, obj.model_dump_json(indent=2, by_alias=True))


def _write_json(path: Path, obj: dict) -> None:
    _write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def _write_text(path: Path, text: str) -> None:
    """Write to a temporary file, then rename, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
