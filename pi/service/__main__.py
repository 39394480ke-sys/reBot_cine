"""Start the Raspberry Pi service:  python -m pi.service --driver sim"""

import argparse
import logging

import uvicorn

from shared.library.store import FACTORY_CONFIGS

from .app import create_app

parser = argparse.ArgumentParser(description="reBot_cine Raspberry Pi service")
parser.add_argument("--driver", choices=["sim", "real"], required=True)
parser.add_argument("--arm", choices=sorted(FACTORY_CONFIGS), default=None,
                    help="which arm's factory config a new data/pi/ starts from; left out: the arm "
                         "data/pi/ already has, or rebot for a new one")
parser.add_argument("--host", default="0.0.0.0")
parser.add_argument("--port", type=int, default=8000)
args = parser.parse_args()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
uvicorn.run(create_app(args.driver, args.arm), host=args.host, port=args.port, log_level="warning")
