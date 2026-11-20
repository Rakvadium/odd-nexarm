"""Calibrate the cameras: learn where the arm's millimeters land in each camera's pictures.

Run it with the web server already running on the real arm, after the cameras are where they will stay, and again
whenever a camera moves:

    uv run python tools/calibrate_cameras.py --marker green

It needs a small piece of brightly colored tape around the tip of the gripper's jaws, in a color nothing else on
the table has. `--marker` names it. It moves the tool to each point in `POINTS`, jaws shut and pointing straight
down, all high enough to clear small objects on the table, and finds the tape in each camera's picture by its color.
With a dozen such points it fits each camera's projection and saves it to calibration.json. Restart the web server
to load it, and then each calibrated camera's pictures can carry a millimeter grid of the table.

It also saves each camera's picture with the grid drawn on it under logs/, to check by eye that the grid lines up
with the table.
"""

import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from odd_nexarm.agent.api import ArmApi
from odd_nexarm.calibration import Pixel, Point3, Projection, draw_grid, fit_projection, save
from odd_nexarm.cameras import Frame

LOGS = Path(__file__).resolve().parents[1] / "logs"
POINTS: list[tuple[float, float, float]] = [
    (150, -110, 50),
    (150, 0, 110),
    (150, 110, 50),
    (220, -110, 110),
    (220, 0, 50),
    (220, 110, 110),
    (290, -100, 50),
    (290, 0, 110),
    (290, 100, 50),
    (180, -60, 170),
    (180, 60, 170),
    (260, 0, 170),
]
"""x, y, z in mm for each calibration point. Mixed heights, so the fit is unique."""
MARKERS: dict[str, list[tuple[tuple[int, int, int], tuple[int, int, int]]]] = {
    "green": [((40, 90, 90), (85, 255, 255))],
    "pink": [((140, 80, 110), (175, 255, 255))],
    "blue": [((95, 120, 90), (125, 255, 255))],
    "orange": [((5, 140, 140), (20, 255, 255))],
    "red": [((0, 140, 110), (6, 255, 255)), ((172, 140, 110), (180, 255, 255))],
}
"""Each tape color's ranges in OpenCV's HSV, where hue runs 0 to 180."""
SETTLE_S = 0.6
"""How long to wait after a move for the arm and the camera's exposure to settle."""
MIN_AREA = 12
"""The fewest pixels of the marker's color that count as finding it."""


def grab(arm: ArmApi, camera: str) -> Frame:
    """The average of two pictures a moment apart, which halves the camera's noise."""
    frames: list[Frame] = []
    for _ in range(2):
        frame = cv2.imdecode(np.frombuffer(arm.look(camera).jpeg, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError(f"camera {camera} sent a picture that would not decode")
        frames.append(frame)
        time.sleep(0.05)
    return cv2.addWeighted(frames[0], 0.5, frames[1], 0.5, 0)


def marker(frame: Frame, color: str) -> Pixel | None:
    """The middle of the biggest patch of the marker's color, or None if there is none big enough."""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    masks = [cv2.inRange(hsv, np.array(low, np.uint8), np.array(high, np.uint8)) for low, high in MARKERS[color]]
    mask = masks[0] if len(masks) == 1 else cv2.bitwise_or(masks[0], masks[1])
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        return None
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[biggest, cv2.CC_STAT_AREA] < MIN_AREA:
        return None
    u, v = centers[biggest]
    return float(u), float(v)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--marker", choices=sorted(MARKERS), required=True, help="the color of the tape on the jaws")
    color = parser.parse_args().marker
    arm = ArmApi()
    cameras = [c["name"] for c in arm.cameras() if c["problem"] is None]
    seen: dict[str, tuple[list[Point3], list[Pixel]]] = {name: ([], []) for name in cameras}
    size: dict[str, tuple[int, int]] = {}
    for x, y, z in POINTS:
        arm.trajectory([{"at_s": 1.5, "tool": {"x": x, "y": y, "z": z, "pitch": -90, "roll": 0, "claw": 40}}])
        time.sleep(SETTLE_S)
        tool = arm.state()["tool"]
        frames = {name: grab(arm, name) for name in cameras}
        point = (float(tool["x"]), float(tool["y"]), float(tool["z"]))
        for name in cameras:
            found = marker(frames[name], color)
            size[name] = (frames[name].shape[1], frames[name].shape[0])
            print(f"{name:10} tool at {point} -> {'not found' if found is None else f'pixel {found}'}")
            if found is not None:
                seen[name][0].append(point)
                seen[name][1].append(found)
    arm.trajectory([{"at_s": 1.5, "joints": arm.pose("ready")}])
    projections: dict[str, Projection] = {}
    for name, (points, pixels) in seen.items():
        if len(points) < 6:
            print(f"{name}: only {len(points)} points found, too few to calibrate")
            continue
        projections[name] = fit_projection(points, pixels, *size[name])
        print(f"{name}: fitted from {len(points)} points, off by {projections[name].error_px:.1f} px on average")
        LOGS.mkdir(exist_ok=True)
        check = LOGS / f"calibration-{name}.jpg"
        cv2.imwrite(str(check), draw_grid(grab(arm, name), projections[name]))
        print(f"{name}: grid drawn on a fresh picture at {check}")
    if not projections:
        return 1
    save(projections)
    print("Saved calibration.json. Restart the web server to draw the grid on pictures.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
