"""Blocking launcher operations, run by the window's worker thread.

One ArmBackend per arm in data/computer/arms.json (computer/arms.py); Backend also runs the Mac
local service.
"""
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener

from computer import arms as arms_file
from shared.contracts import ArmList

ROOT = Path(__file__).resolve().parents[2]
SAFE = {"DISABLED", "DISCONNECTED"}
BOARD_NAMES = arms_file.BOARD_NAMES


def read_json(url):
    # Local/LAN checks should not go through the user's HTTP proxy.
    with build_opener(ProxyHandler({})).open(url, timeout=2) as response:
        return json.load(response)


class ArmBackend:
    """One arm's main controller board: service checks, start, stop, code sync."""

    def __init__(self, root, entry):
        self.root = root
        self.id = entry.id
        self.name = entry.name
        self.board = entry.board
        self.host = entry.host
        self.port = entry.port
        self.ssh_host = f"{entry.ssh_user or arms_file.BOARDS[entry.board][1]}@{entry.host}"
        self.base = entry.base  # BasePose or None
        self.board_name = BOARD_NAMES[entry.board]
        self.title = f"{self.name} 臂的{self.board_name}"

    def check(self):
        try:
            status = read_json(f"http://{self.host}:{self.port}/api/status")
            if not isinstance(status["state"], str) or type(status["is_sim"]) is not bool:
                raise ValueError("状态格式不正确")
            for key in ("fault", "robot_config_version", "code_rev"):
                status[key]
            return "running", status
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            result = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3",
                 "-o", "StrictHostKeyChecking=accept-new", self.ssh_host,
                 "pgrep -f '^python -m pi[.]service' >/dev/null"],
                capture_output=True, timeout=3,
            )
            if result.returncode == 0:
                return "unresponsive", None
            if result.returncode == 1:
                return "stopped", None
        except (OSError, subprocess.TimeoutExpired):
            pass
        return "offline", None

    def script(self, name, *args):
        result = subprocess.run(["bash", f"scripts/{name}", self.id, *args], cwd=self.root,
                                capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError((result.stderr + result.stdout).strip() or "操作失败")
        return result.stdout.strip()

    def start(self, mode):
        return self.script("pi_service.sh", "start", mode)

    def stop(self):
        return self.script("pi_service.sh", "stop")

    def sync(self, mode):
        kind, status = self.check()
        if kind == "running" and status["state"] not in SAFE:
            raise RuntimeError(f"请先在网页上确认 {self.name} 臂的故障、失能，再同步并重启。")
        if kind not in {"running", "stopped"}:
            raise RuntimeError(f"无法确认{self.title}服务状态，拒绝同步。")
        self.script("sync.sh")
        return self.start(mode)


class Backend:
    def __init__(self, root=ROOT, local_port=8001):
        self.root = Path(root)
        self.local_port = local_port
        self.local_process = None
        self.local_log = None
        self._load()

    def _load(self):
        """Read data/computer/arms.json (made from the old single-board files the first time)."""
        self.arms = [ArmBackend(self.root, a) for a in ArmList.model_validate(arms_file.load()).arms]

    def arm(self, arm_id):
        for a in self.arms:
            if a.id == arm_id:
                return a
        raise RuntimeError(f"没有 {arm_id.upper()} 臂")

    def set_address(self, arm_id, ip):
        """Save a new IP (or "default": the default of its board type) for one arm."""
        a = self.arm(arm_id)
        host = arms_file.BOARDS[a.board][0] if ip == "default" else ip
        self._change(lambda: arms_file.change(arm_id, host=host))

    def set_base(self, arm_id, base):
        """base: {"x", "y", "yaw"} in m and rad, or None (not placed)."""
        self._change(lambda: arms_file.change(arm_id, base=base))

    def set_board(self, arm_id, board):
        """Change the board type; the address becomes that type's default."""
        self._change(lambda: arms_file.change(arm_id, board=board))

    def add_arm(self, board, host):
        self._change(lambda: arms_file.add("b", board, host))

    def remove_arm(self, arm_id):
        if arm_id == "a":
            raise RuntimeError("A 臂不能移除")
        self._change(lambda: arms_file.remove(arm_id))

    def _change(self, change):
        backup = arms_file.load()
        try:
            change()
            ArmList.model_validate(arms_file.load())
        except Exception as error:
            arms_file.save(backup)
            raise RuntimeError(str(error)) from error
        self._load()

    def revision(self):
        return subprocess.check_output(["bash", "scripts/code_rev.sh"], cwd=self.root, text=True).strip()

    def local_kind(self):
        try:
            s = read_json(f"http://127.0.0.1:{self.local_port}/api/settings")
            if isinstance(s["arms"], list):
                return "ours"
        except (OSError, ValueError, KeyError, TypeError):
            pass
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", self.local_port))
            except OSError:
                return "other"
        return "free"

    def open_local(self):
        kind = self.local_kind()
        if kind == "other":
            raise RuntimeError(f"端口 {self.local_port} 被其他程序占用，请先释放该端口（也可能是旧版本的本地服务还开着）。")
        if kind == "free":
            logs = self.root / "data/computer/logs"
            logs.mkdir(parents=True, exist_ok=True)
            if self.local_log:
                self.local_log.close()
            self.local_log = (logs / "launcher-service.log").open("a")
            self.local_process = subprocess.Popen(
                [sys.executable, "-m", "computer.service", "--port", str(self.local_port)],
                cwd=self.root, stdout=self.local_log, stderr=subprocess.STDOUT,
            )
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if self.local_process.poll() is not None:
                    raise RuntimeError("Mac 本地服务启动失败，请查看 data/computer/logs/launcher-service.log。")
                if self.local_kind() == "ours":
                    break
                time.sleep(0.2)
            else:
                self.close()
                raise RuntimeError("Mac 本地服务启动超时。")
        return f"http://localhost:{self.local_port}"

    def close(self):
        if self.local_process and self.local_process.poll() is None:
            self.local_process.terminate()
            try:
                self.local_process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.local_process.kill()
                self.local_process.wait()
        if self.local_log:
            self.local_log.close()
            self.local_log = None
