"""Start the web server: `python -m odd_nexarm.web --fake` or `--port COM3`. It listens on 127.0.0.1 only."""

import argparse
import os
from pathlib import Path

import uvicorn

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.transport import SerialTransport, Transport

from .app import make_app
from .session import Session

REST = [2029, 2078, 2032, 2113, 2048, 2048]
"""The counts the real arm reported at rest on 2026-10-26."""
ELBOW_SAG = 17
"""How far short of its goal the real elbow rests. See "What the hold check measured" in docs/protocol.md."""
ODD_DESIGN = Path(__file__).resolve().parents[4] / "odd-design"
"""Where odd-design lives when it is checked out next to this repo."""


def fake_arm() -> FakeArm:
    """A fake that behaves like the real arm: servos travel at their speed, and the elbow sags."""
    arm = FakeArm(speed_scale=1.0)
    arm.positions = list(REST)
    arm.sag[2] = ELBOW_SAG
    return arm


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m odd_nexarm.web", description=__doc__)
    arm = parser.add_mutually_exclusive_group(required=True)
    arm.add_argument("--fake", action="store_true", help="drive a fake arm")
    arm.add_argument("--port", help="drive the real arm on this serial port, such as COM3")
    parser.add_argument("--http-port", type=int, default=8000, help="the web server's port (default 8000)")
    parser.add_argument(
        "--odd-design",
        type=Path,
        default=Path(os.environ.get("ODD_DESIGN_DIR", ODD_DESIGN)),
        help="the odd-design checkout the page loads its styles from (default $ODD_DESIGN_DIR, else ../odd-design)",
    )
    args = parser.parse_args()
    transport: Transport = fake_arm() if args.fake else SerialTransport(args.port)
    app = make_app(Session(transport, Library()), odd_design=args.odd_design)
    uvicorn.run(app, host="127.0.0.1", port=args.http_port)


if __name__ == "__main__":
    main()
