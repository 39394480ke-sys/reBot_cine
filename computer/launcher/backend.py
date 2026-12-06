"""Blocking launcher operations, run by the window's worker thread."""
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[2]
SAFE = {"DISABLED", "DISCONNECTED"}
BOARD_NAMES = {"rdk": "RDK X5", "pi": "树莓派", "p7": "P7", "turn": "转盘"}  # BOARD in scripts/pi.env


def read_json(url):
    # Local/LAN checks should not go through the user's HTTP proxy.
    with build_opener(ProxyHandler({})).open(url, timeout=2) as response:
        return json.load(response)


class Backend:
    def __init__(self, root=ROOT, local_port=8001):
        self.root = Path(root)
        self.local_port = local_port
        self.local_process = None
        self.local_log = None
        self._load()

    def _load(self):
        """Read the selected board from scripts/pi.env; settings.json must point at the same one."""
        raw = subprocess.check_output(
            ["bash", "-c", 'source scripts/pi.env; printf "%s\\n" "$BOARD" "$PI_HOST" "$PI_PORT"'],
            cwd=self.root, text=True,
        ).splitlines()
        self.board, self.ssh_host, port = raw
        self.board_name = BOARD_NAMES[self.board]  # picked with scripts/use_board.sh
        self.host = self.ssh_host.split("@")[-1]
        self.port = int(port)
        settings = self.root / "data/computer/settings.json"
        if settings.exists():
            s = json.loads(settings.read_text())
            if (s["pi_host"], s["pi_port"]) != (self.host, self.port):
                raise RuntimeError("settings.json 与 scripts/pi.env 的主控板地址不一致，请运行 scripts/use_board.sh 统一。")
        else:
            settings.parent.mkdir(parents=True, exist_ok=True)
            settings.write_text(json.dumps({"pi_host": self.host, "pi_port": self.port, "board": self.board}, indent=2) + "\n")

    def switch_board(self, board):
        """Point the scripts and the web page at another board. Its service is left as it is."""
        self.script("use_board.sh", board)
        self._load()

    def set_address(self, ip):
        """Save a new IP (or "default") for the current board."""
        self.script("use_board.sh", self.board, ip)
        self._load()

    def revision(self):
        return subprocess.check_output(["bash", "scripts/code_rev.sh"], cwd=self.root, text=True).strip()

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
        result = subprocess.run(["bash", f"scripts/{name}", *args], cwd=self.root,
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
            raise RuntimeError("请先在网页上确认故障、失能，再同步并重启。")
        if kind not in {"running", "stopped"}:
            raise RuntimeError(f"无法确认{self.board_name}服务状态，拒绝同步。")
        self.script("sync.sh")
        return self.start(mode)

    def local_kind(self):
        try:
            s = read_json(f"http://127.0.0.1:{self.local_port}/api/settings")
            if isinstance(s["pi_host"], str) and type(s["pi_port"]) is int:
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
            raise RuntimeError(f"端口 {self.local_port} 被其他程序占用，请先释放该端口。")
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
