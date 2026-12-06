"""Records one Mac camera to MP4 with ffmpeg (AVFoundation in, VideoToolbox H.264 out).

Manual start and stop only. The file goes to data/computer/recordings/. Stopping sends "q" to
ffmpeg so it finishes the MP4; a recording that ffmpeg ends by itself is reported as an error.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from shared.contracts import RecordStatus

log = logging.getLogger("computer.recorder")

START_CHECK_S = 5.0  # the file must start growing within this, or the camera did not open
STOP_WAIT_S = 8.0


class Recorder:
    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.log_path: Path | None = None
        self.status = RecordStatus(recording=False)

    def _tail(self) -> str:
        try:
            lines = [l for l in self.log_path.read_text(errors="replace").splitlines() if l.strip()]
        except (OSError, AttributeError):
            return ""
        return lines[-1][-200:] if lines else ""

    def _check(self) -> None:
        """Notice an ffmpeg that ended by itself (camera unplugged, permission refused)."""
        if self.proc is not None and self.proc.poll() is not None:
            code, self.proc = self.proc.returncode, None
            self.status = self.status.model_copy(update={
                "recording": False, "error": f"录制意外结束（ffmpeg {code}）：{self._tail()}"})
            log.warning("recording ended by itself: %s", self.status.error)

    def get(self) -> RecordStatus:
        with self.lock:
            self._check()
            return self.status

    def start(self, camera: str) -> RecordStatus:
        with self.lock:
            self._check()
            if self.proc is not None:
                raise ValueError("已经在录制")
            ffmpeg = shutil.which("ffmpeg") or next(
                (p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg") if Path(p).exists()), None)
            if ffmpeg is None:
                raise ValueError("找不到 ffmpeg：brew install ffmpeg")
            self.folder.mkdir(parents=True, exist_ok=True)
            now = datetime.now().astimezone()
            safe = re.sub(r"[^\w.-]+", "_", camera).strip("_") or "camera"
            name = f"{now:%Y%m%d-%H%M%S}_{safe}.mp4"
            self.log_path = self.folder / f".{name}.log"
            cmd = [
                ffmpeg, "-hide_banner", "-nostats", "-loglevel", "warning",
                "-f", "avfoundation", "-pixel_format", "nv12", "-framerate", "30", "-video_size", "1920x1080",
                "-i", f"{camera}:none",
                "-c:v", "h264_videotoolbox", "-b:v", "25M", "-movflags", "+faststart",
                str(self.folder / name),
            ]
            with self.log_path.open("w") as err:
                self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err)
            out = self.folder / name
            deadline = time.monotonic() + START_CHECK_S
            while time.monotonic() < deadline and self.proc.poll() is None:
                if out.exists() and out.stat().st_size > 0:
                    break
                time.sleep(0.1)
            if self.proc.poll() is not None or not (out.exists() and out.stat().st_size > 0):
                # Exited, or hangs opening the camera (no camera permission for this process).
                hung = self.proc.poll() is None
                self._end(self.proc)
                self.proc = None
                out.unlink(missing_ok=True)
                why = "等不到画面，可能是启动本服务的程序没有摄像头权限" if hung else self._tail()
                self.status = RecordStatus(recording=False, camera=camera, error=f"打不开相机「{camera}」：{why}")
                raise ValueError(self.status.error)
            self.status = RecordStatus(recording=True, camera=camera, started_at=now, file=name)
            log.info("recording %s → %s", camera, name)
            return self.status

    def stop(self) -> RecordStatus:
        with self.lock:
            self._check()
            proc, self.proc = self.proc, None
            if proc is None:
                return self.status
            try:
                proc.stdin.write(b"q")
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(STOP_WAIT_S)
            except subprocess.TimeoutExpired:
                self._end(proc)
            error = None if proc.returncode == 0 else f"ffmpeg 结束码 {proc.returncode}：{self._tail()}"
            self.status = self.status.model_copy(update={"recording": False, "error": error})
            log.info("recording stopped: %s", self.status.file)
            return self.status

    @staticmethod
    def _end(proc: subprocess.Popen) -> None:
        proc.terminate()
        try:
            proc.wait(2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def close(self) -> None:
        self.stop()
