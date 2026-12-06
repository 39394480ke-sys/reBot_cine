"""The arm list on the Mac, data/computer/arms.json (dual-arm design, section 三; not in the repository).

One or two arm slots, a and b, each naming its main controller board: type, address, SSH user.
The data format is shared/contracts/arms.py (ArmList); the local service and the launcher validate
with it. This file uses only the standard library, because the bash scripts run it with the
system python3 (`python3 computer/arms.py get b`).

Without arms.json, it is made from the old single-board files (data/computer/board and
ip_<board>, written by the removed scripts/use_board.sh) as arm a.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "computer"
ARMS = DATA / "arms.json"

# Default address and SSH user of each board type
BOARDS = {
    "rdk": ("192.168.127.10", "sunrise"),  # RDK X5 "BensonRDK"; factory static IP on a direct cable
    "pi": ("192.168.1.107", "bensonpi"),  # Raspberry Pi 4B "BensonPi", eth0
    "p7": ("192.168.25.201", "root"),  # the RDK X5 inside the AIRBOT P7 arm, factory IP on the base Ethernet
}
BOARD_NAMES = {"rdk": "RDK X5", "pi": "树莓派", "p7": "P7"}
IDS = ("a", "b")


def load() -> dict:
    if not ARMS.exists():
        migrate()
    return json.loads(ARMS.read_text(encoding="utf-8"))


def save(data: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = ARMS.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(ARMS)


def migrate() -> None:
    board_file = DATA / "board"
    board = board_file.read_text().strip() if board_file.exists() else "rdk"
    if board not in BOARDS:
        board = "rdk"
    ip_file = DATA / f"ip_{board}"
    host = ip_file.read_text().strip() if ip_file.exists() and ip_file.read_text().strip() else BOARDS[board][0]
    save({"arms": [entry("a", board, host)]})


def entry(arm: str, board: str, host: str | None = None) -> dict:
    return {"id": arm, "name": arm.upper(), "board": board, "host": host or BOARDS[board][0],
            "port": 8000, "ssh_user": None}


def get(arm: str) -> dict:
    for a in load()["arms"]:
        if a["id"] == arm:
            return a
    raise KeyError(arm)


def ssh_user(a: dict) -> str:
    return a.get("ssh_user") or BOARDS[a["board"]][1]


def change(arm: str, **fields) -> None:
    """Change fields of one arm; a board type change without a host takes that type's default address."""
    data = load()
    for a in data["arms"]:
        if a["id"] == arm:
            if "board" in fields and "host" not in fields and fields["board"] != a["board"]:
                fields["host"] = BOARDS[fields["board"]][0]
            a.update(fields)
            hosts = [(x["host"], x.get("port", 8000)) for x in data["arms"]]
            if len(set(hosts)) != len(hosts):
                raise ValueError(f"另一台臂已经用了地址 {a['host']}")
            save(data)
            return
    raise KeyError(arm)


def add(arm: str, board: str, host: str) -> None:
    data = load()
    if any(a["id"] == arm for a in data["arms"]):
        raise ValueError(f"已经有 {arm.upper()} 臂")
    if any(a["host"] == host for a in data["arms"]):
        raise ValueError(f"另一台臂已经用了地址 {host}")
    data["arms"] = sorted(data["arms"] + [entry(arm, board, host)], key=lambda a: a["id"])
    save(data)


def remove(arm: str) -> None:
    data = load()
    if len(data["arms"]) == 1:
        raise ValueError("至少要留一台臂")
    data["arms"] = [a for a in data["arms"] if a["id"] != arm]
    save(data)


def main(argv: list[str]) -> int:
    """ids: the arm ids, one line. get ARM: board, host, port and SSH user on one line."""
    if argv[:1] == ["ids"]:
        print(" ".join(a["id"] for a in load()["arms"]))
        return 0
    if len(argv) == 2 and argv[0] == "get":
        try:
            a = get(argv[1])
        except KeyError:
            print(f"arms.json 里没有 {argv[1]} 臂（有：{' '.join(x['id'] for x in load()['arms'])}）", file=sys.stderr)
            return 1
        print(a["board"], a["host"], a.get("port", 8000), ssh_user(a))
        return 0
    print("usage: python3 computer/arms.py ids | get ARM", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
