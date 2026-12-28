"""Start the web server: `python -m odd_nexarm.web --fake` or `--port COM3`. It listens on 127.0.0.1 only.

Only a person at the arm, or the agent session they are working in directly, starts it with `--port`. Nothing an
agent reaches through a tool, such as the MCP server or the `nexarm` command, starts it. See AGENTS.md.
"""

import argparse
import os
from pathlib import Path

import uvicorn

from odd_nexarm import calibration
from odd_nexarm.cameras import Camera, CameraSpec, FakeCamera, Webcam
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.transport import SerialTransport, Transport

from .app import make_app
from .session import Session

REST = [2029, 2078, 2032, 2113, 2048, 2048]
"""The counts the real arm reported at rest on 2026-10-26."""
ELBOW_SAG = 17
"""How far short of its goal the real elbow rests. See "What the hold check measured" in docs/protocol.md."""
CAMERAS = ["LongSide=7&31c36fd9", "ShortSide=6&13e9af92"]
"""The owner's webcams: one Logitech C920 along the table's long side, and another at its short side, facing the arm.
They are the same model, so each is found by its part of the Windows device path. Windows may change that part if a
webcam moves to another USB port. Then `/api/cameras` says so and lists the paths that are connected."""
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
    parser.add_argument(
        "--camera",
        action="append",
        metavar="NAME=MATCH",
        help="a webcam to serve, by USB id or part of its name or device path. Repeat for more (default: "
        + ", ".join(CAMERAS)
        + ")",
    )
    parser.add_argument("--fake-cameras", action="store_true", help="serve gray pictures instead of webcams")
    args = parser.parse_args()
    specs = [CameraSpec.parse(text) for text in args.camera or CAMERAS]
    cameras: list[Camera] = [FakeCamera(spec.name) if args.fake_cameras else Webcam(spec) for spec in specs]
    transport: Transport = fake_arm() if args.fake else SerialTransport(args.port)
    projections = calibration.load()
    app = make_app(Session(transport, Library()), odd_design=args.odd_design, cameras=cameras, projections=projections)
    uvicorn.run(app, host="127.0.0.1", port=args.http_port)


if __name__ == "__main__":
    main()
