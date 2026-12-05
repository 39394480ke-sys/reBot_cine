"""Start the dedicated camera service on the board's wired IP."""

import argparse
import ipaddress
import logging
import math
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from shared.contracts.camera_link import CAMERA_LINK_PORT

from .ace import AceCamera, add_camera_args
from .app import create_app
from .source import ReplayCamera

DEFAULT_ORIGINS = [
    f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (8001, 5173)
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Ace Pro 2 预览服务")
    parser.add_argument("--host", required=True, type=ipaddress.ip_address, help="主控板网线 IP，本机回放用 127.0.0.1")
    parser.add_argument("--source", required=True, help="ace 或 replay:样本目录/文件")
    parser.add_argument("--origin", action="append", help="控制网页的完整 Origin，可重复，覆盖默认的本机地址")
    parser.add_argument("--log-file", type=Path, default=Path("data/pi/ace_link.log"))
    add_camera_args(parser)
    args = parser.parse_args()
    if args.host.is_unspecified or args.host.is_multicast:
        parser.error("--host 必须是具体的监听 IP")
    if not math.isfinite(args.timestamp_scale) or args.timestamp_scale <= 0:
        parser.error("--timestamp-scale 必须是有限正数")
    origins = args.origin or DEFAULT_ORIGINS
    for origin in origins:
        url = urlsplit(origin)
        if url.scheme not in ("http", "https") or not url.hostname or origin != f"{url.scheme}://{url.netloc}" or url.username:
            parser.error("--origin 要写成 http://localhost:8001 这一类的完整来源")
    args.log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(args.log_file, maxBytes=2 * 1024**2, backupCount=2, encoding="utf-8")],
    )
    try:
        os.nice(5)
    except OSError as exc:
        logging.getLogger("camera_link").warning("未能降低进程优先级：%s", exc)
    try:
        if args.source == "ace":
            source = AceCamera(args)
        elif args.source.startswith("replay:") and len(args.source) > len("replay:"):
            source = ReplayCamera(Path(args.source.removeprefix("replay:")), args.timestamp_scale)
        else:
            parser.error("--source 请输入 ace 或 replay:样本目录/文件")
    except (ImportError, ValueError) as exc:
        parser.error(str(exc))
    uvicorn.run(
        create_app(source, args.codec, origins), host=str(args.host), port=CAMERA_LINK_PORT,
        ws="websockets-sansio", ws_max_size=1024, ws_max_queue=4, ws_per_message_deflate=False,
        ws_ping_interval=2, ws_ping_timeout=2, log_level="warning", access_log=False, timeout_graceful_shutdown=5,
    )


if __name__ == "__main__":
    main()
