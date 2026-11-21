"""Calibrate the cameras: learn where the table lands in each camera's pictures.

Run it with the web server already running on the real arm, after the cameras are where they will stay, and again
whenever a camera moves. It works in two steps.

    uv run python tools/calibrate_cameras.py capture
    uv run python tools/calibrate_cameras.py fit

`capture` touches the gripper's tip to the table at each spot in `SPOTS`, jaws shut and pointing down, and saves a
picture from every camera at each, under logs/calibration/. Clear those spots of objects first, or pass your own
with `--spot X,Y`, at least four, spread over the table and not in a line. Each picture carries a pixel ruler.
Then it writes logs/calibration/pixels.json with a blank for each spot and camera: open each picture, find where
the tip touches the table, and fill in its pixel as [x, y], or leave it null if the tip cannot be seen.

With a small piece of brightly colored tape around the jaws' tip, `capture --marker green` finds the tape by its
color and fills pixels.json in by itself. Check it anyway.

`fit` reads pixels.json, fits each camera that has at least four pixels, and prints how far each spot is from the
fit. If both cameras see a spot, it also prints how far apart the two cameras put it. Then it saves
calibration.json and a picture from each camera with the grid drawn on it, logs/calibration/grid-NAME.jpg, to
check by eye that the lines lie flat on the table. Restart the web server to load the calibration.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from odd_nexarm.agent.api import ArmApi
from odd_nexarm.calibration import Pixel, Projection, Spot, draw_grid, fit_table, save, table_spot
from odd_nexarm.cameras import Frame

FOLDER = Path(__file__).resolve().parents[1] / "logs" / "calibration"
SPOTS: list[Spot] = [(250, 0), (200, -150), (320, -160), (320, 150), (210, 170), (290, 60)]
"""Table spots to touch, in mm. Clear of the dice in the owner's layout on 2026-11-20."""
HOVER_Z = 60
TOUCH_Z = 14
"""The height asked for at each spot. The arm sags 10 to 20 mm when reaching out, so it lands on the table."""
SETTLE_S = 0.8
MARKERS: dict[str, list[tuple[tuple[int, int, int], tuple[int, int, int]]]] = {
    "green": [((40, 90, 90), (85, 255, 255))],
    "pink": [((140, 80, 110), (175, 255, 255))],
    "blue": [((95, 120, 90), (125, 255, 255))],
    "orange": [((5, 140, 140), (20, 255, 255))],
    "red": [((0, 140, 110), (6, 255, 255)), ((172, 140, 110), (180, 255, 255))],
}
"""Each tape color's ranges in OpenCV's HSV, where hue runs 0 to 180."""
MIN_MARKER_PX = 12


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = parser.add_subparsers(dest="step", required=True)
    capture = steps.add_parser("capture", help="touch the table at each spot and save pictures")
    capture.add_argument("--spot", action="append", metavar="X,Y", help="a table spot in mm; repeat for each")
    capture.add_argument("--marker", choices=sorted(MARKERS), help="the color of tape on the jaws, to find the tip")
    steps.add_parser("fit", help="fit each camera from pixels.json and save calibration.json")
    args = parser.parse_args()
    if args.step == "capture":
        spots = [_spot(text) for text in args.spot] if args.spot else SPOTS
        capture_spots(ArmApi(), spots, args.marker)
        return 0
    return fit_cameras()


def capture_spots(arm: ArmApi, spots: list[Spot], marker: str | None) -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    cameras = [c["name"] for c in arm.cameras() if c["problem"] is None]
    touched: list[dict[str, object]] = []
    for i, (x, y) in enumerate(spots):
        pitch = -90 if x < 300 else -80
        arm.trajectory(
            [
                {"at_s": 1.5, "tool": {"x": x, "y": y, "z": HOVER_Z, "pitch": pitch, "roll": 0, "claw": 40}},
                {"at_s": 2.5, "tool": {"z": TOUCH_Z}},
            ]
        )
        time.sleep(SETTLE_S)
        tool = arm.state()["tool"]
        pixels: dict[str, Pixel | None] = {}
        for name in cameras:
            frame = _grab(arm, name)
            cv2.imwrite(str(FOLDER / f"spot{i}-{name}.png"), frame)
            cv2.imwrite(str(FOLDER / f"spot{i}-{name}-ruler.jpg"), _ruler(frame))
            pixels[name] = _marker(frame, marker) if marker else None
        touched.append({"spot": [tool["x"], tool["y"]], "z": tool["z"], "pixels": pixels})
        print(f"spot {i}: tool at x {tool['x']}, y {tool['y']}, z {tool['z']}")
        arm.trajectory([{"at_s": 0.8, "tool": {"z": HOVER_Z}}])
    arm.trajectory([{"at_s": 1.5, "joints": arm.pose("ready")}])
    (FOLDER / "pixels.json").write_text(json.dumps(touched, indent=1) + "\n", encoding="utf-8")
    print(f"Saved pictures and {FOLDER / 'pixels.json'}.")
    if marker is None:
        print("Fill in each pixel where the tip touches the table, then run: calibrate_cameras.py fit")


def fit_cameras() -> int:
    touched = json.loads((FOLDER / "pixels.json").read_text(encoding="utf-8"))
    names = sorted({name for entry in touched for name in entry["pixels"]})
    projections: dict[str, Projection] = {}
    for name in names:
        seen = [(tuple(e["spot"]), tuple(e["pixels"][name])) for e in touched if e["pixels"].get(name)]
        if len(seen) < 4:
            print(f"{name}: only {len(seen)} pixels, need 4")
            continue
        frame = cv2.imread(str(FOLDER / f"spot0-{name}.png"))
        if frame is None:
            print(f"{name}: spot0-{name}.png is missing, so the picture size is unknown")
            continue
        projection = fit_table([s for s, _ in seen], [p for _, p in seen], frame.shape[1], frame.shape[0])
        projections[name] = projection
        print(f"{name}: fitted from {len(seen)} spots, off by {projection.error_px} px on average")
        cv2.imwrite(str(FOLDER / f"grid-{name}.jpg"), draw_grid(frame, projection))
    if len(projections) == 2:
        first, second = projections.values()
        for entry in touched:
            pixels = [entry["pixels"].get(name) for name in projections]
            if all(pixels):
                a, b = table_spot(first, tuple(pixels[0])), table_spot(second, tuple(pixels[1]))
                print(f"spot {entry['spot']}: the cameras put it {np.hypot(a[0] - b[0], a[1] - b[1]):.0f} mm apart")
    if not projections:
        return 1
    save(projections)
    print(f"Saved calibration.json. Check the grid pictures in {FOLDER}, then restart the web server.")
    return 0


def _spot(text: str) -> Spot:
    x, sep, y = text.partition(",")
    if not sep:
        raise SystemExit(f"expected X,Y in mm, such as 250,0, not {text!r}")
    return float(x), float(y)


def _grab(arm: ArmApi, camera: str) -> Frame:
    frame = cv2.imdecode(np.frombuffer(arm.look(camera).jpeg, np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError(f"camera {camera} sent a picture that would not decode")
    return frame


def _ruler(frame: Frame) -> Frame:
    """`frame` with a pixel ruler: a line every 50 px, labeled every 100, to read the tip's pixel off."""
    picture = frame.copy()
    height, width = picture.shape[:2]
    for x in range(50, width, 50):
        cv2.line(picture, (x, 0), (x, height), (0, 255, 255) if x % 100 == 0 else (0, 120, 120), 1)
        if x % 100 == 0:
            cv2.putText(picture, str(x), (x + 2, 14), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
    for y in range(50, height, 50):
        cv2.line(picture, (0, y), (width, y), (0, 255, 255) if y % 100 == 0 else (0, 120, 120), 1)
        if y % 100 == 0:
            cv2.putText(picture, str(y), (2, y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)
    return picture


def _marker(frame: Frame, color: str) -> Pixel | None:
    """The middle of the biggest patch of the marker's color, or None if there is none big enough."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    masks = [cv2.inRange(hsv, np.array(low, np.uint8), np.array(high, np.uint8)) for low, high in MARKERS[color]]
    mask = masks[0] if len(masks) == 1 else cv2.bitwise_or(masks[0], masks[1])
    count, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return None
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[biggest, cv2.CC_STAT_AREA] < MIN_MARKER_PX:
        return None
    return float(centers[biggest][0]), float(centers[biggest][1])


if __name__ == "__main__":
    sys.exit(main())
