"""Manual recording of a camera plugged into the Mac (Mac local service, /api/record)."""

from datetime import datetime

from .common import Contract


class RecordStart(Contract):
    camera: str  # device name as macOS lists it, e.g. "Insta360 Ace Pro 2"


class RecordStatus(Contract):
    recording: bool
    camera: str | None = None
    started_at: datetime | None = None
    file: str | None = None  # name inside data/computer/recordings/, of the current or last recording
    error: str | None = None  # why the last recording failed or stopped by itself
