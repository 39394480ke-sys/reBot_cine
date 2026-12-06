"""Start the Raspberry Pi service:  python -m pi.service --driver sim"""

import argparse
import logging

import uvicorn
from uvicorn.protocols.websockets.websockets_sansio_impl import WebSocketsSansIOProtocol

from shared.library.store import FACTORY_CONFIGS

from .app import DATA_DIR, create_app

# A page that goes away without closing (cable pulled, Mac asleep) sends no FIN. Only the WebSocket
# keepalive notices it, and the executor's disconnect timers start from there.
PING_INTERVAL = 0.5  # s
PING_TIMEOUT = 1.5  # s with nothing at all received after a ping


class LinkProtocol(WebSocketsSansIOProtocol):
    """uvicorn's WebSocket protocol, with a short keepalive on the control channel."""

    def connection_made(self, transport) -> None:
        self.heard = self.loop.time()
        super().connection_made(transport)

    def start_keepalive(self) -> None:
        # Not for teleop: it has its own timeout, and the page only reopens it along with control.
        if self.scope["path"] == "/ws/control":
            self.ping_interval, self.ping_timeout = PING_INTERVAL, PING_TIMEOUT
        super().start_keepalive()

    def data_received(self, data: bytes) -> None:
        self.heard = self.loop.time()
        super().data_received(data)

    def eof_received(self) -> None:
        self.loop.call_soon(self.transport.abort)  # close() would wait for status the page will not take

    def keepalive_timeout(self) -> None:
        if self.loop.time() - self.heard < self.ping_timeout:  # a long upload is in front of the pong
            self.pong_timer = self.loop.call_later(self.ping_timeout, self.keepalive_timeout)
            return
        super().keepalive_timeout()
        self.transport.abort()  # close() waits for unsent status, which a dead page never takes


parser = argparse.ArgumentParser(description="reBot_cine Raspberry Pi service")
parser.add_argument("--driver", choices=["sim", "real"], required=True)
parser.add_argument("--arm", choices=sorted(FACTORY_CONFIGS), default=None,
                    help="which arm's factory config a new data/pi/ starts from; left out: the arm "
                         "data/pi/ already has, or rebot for a new one")
parser.add_argument("--host", default="0.0.0.0")
parser.add_argument("--port", type=int, default=8000)
parser.add_argument("--secondary-sim", action="store_true", help="use the second local simulator's isolated data")
args = parser.parse_args()
if args.secondary_sim and (args.driver != "sim" or args.host != "127.0.0.1"):
    parser.error("--secondary-sim requires --driver sim --host 127.0.0.1")
data_dir = DATA_DIR.with_name("pi_sim_2") if args.secondary_sim else DATA_DIR

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
uvicorn.run(create_app(args.driver, args.arm, data_dir=data_dir), host=args.host, port=args.port, log_level="warning", ws=LinkProtocol)
