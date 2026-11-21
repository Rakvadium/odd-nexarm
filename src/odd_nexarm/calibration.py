"""Where the table lands in each camera's pictures, so a picture can carry a grid of the table in mm.

The table is flat, so one 3-by-3 mapping per camera, a homography, turns a spot on the table into a pixel, as long as
the camera stays put. `fit_table` finds it from spots known both ways: the arm's tool touched to the table at a
reported x and y, and the pixel where the camera sees the tip there. `tools/calibrate_cameras.py` collects them.

Touching the table matters. A fit from points held in the air and stretched down to the table put the same die
30 to 70 mm apart in the two cameras on 2026-11-20; one from table touches agreed within about 13 mm.

With the mapping, `draw_grid` draws lines on the table every 50 mm, labeled in the arm's own x and y, and
`draw_tool` marks the spot under the gripper. People see them in the live view. Agents get plain pictures.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from odd_nexarm.cameras import Frame

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "calibration.json"
GRID_STEP_MM = 50
GRID_X_MM = (0, 450)
GRID_Y_MM = (-250, 250)
LABEL_YS = (-200, 0, 200)
"""Where along y each x line is labeled, so every part of the table has a label close by."""
LABEL_XS = (150, 350)
"""Where along x each y line is labeled."""
LINE_COLOR = (255, 255, 0)
"""Cyan, in OpenCV's blue-green-red order."""
TOOL_COLOR = (255, 0, 255)
"""Magenta, for the ring under the gripper."""
LABEL_COLOR = (0, 255, 255)
"""Yellow."""

type Point3 = tuple[float, float, float]
type Spot = tuple[float, float]
"""x and y on the table, in mm."""
type Pixel = tuple[float, float]


@dataclass(frozen=True)
class Projection:
    """One camera's mapping to pixels, for pictures `width` by `height` pixels.

    `matrix` is 3 by 4 and takes x, y, z, 1. A table fit leaves the z column 0, so it holds only at table height."""

    matrix: tuple[tuple[float, ...], ...]
    width: int
    height: int
    error_px: float
    """The average distance between where the fitted matrix puts each calibration point and where it was seen."""

    def pixel(self, point: Point3) -> Pixel:
        x, y, w = np.array(self.matrix) @ np.array([*point, 1.0])
        return float(x / w), float(y / w)


def fit_table(spots: list[Spot], pixels: list[Pixel], width: int, height: int) -> Projection:
    """The mapping from table spots to pixels that best fits `spots` and the `pixels` where each was seen. Needs at
    least four spots, not all in a line."""
    if len(spots) < 4 or len(spots) != len(pixels):
        raise ValueError(f"need at least 4 spots with a pixel each, got {len(spots)} and {len(pixels)}")
    homography, _ = cv2.findHomography(np.array(spots, float), np.array(pixels, float))
    if getattr(homography, "shape", None) != (3, 3):
        # OpenCV returns None when no mapping fits, though its type hints say otherwise.
        raise ValueError("the spots do not fit a flat table; check that no three of them are in a line")
    h = homography / homography[2, 2]
    matrix = tuple(tuple(float(v) for v in (row[0], row[1], 0.0, row[2])) for row in h)
    fitted = Projection(matrix, width, height, 0.0)
    errors = [np.hypot(*np.subtract(fitted.pixel((x, y, 0.0)), px)) for (x, y), px in zip(spots, pixels, strict=True)]
    return Projection(matrix, width, height, round(float(np.mean(errors)), 1))


def table_spot(projection: Projection, pixel: Pixel) -> Spot:
    """Where on the table `pixel` is, by `projection`. The inverse of `Projection.pixel` at table height."""
    m = np.array(projection.matrix)[:, [0, 1, 3]]
    x, y, w = np.linalg.solve(m, np.array([pixel[0], pixel[1], 1.0]))
    return float(x / w), float(y / w)


def draw_grid(frame: Frame, projection: Projection) -> Frame:
    """A copy of `frame` with the table grid drawn on it: a line every `GRID_STEP_MM` along x and y at table height,
    labeled in mm every 100."""
    picture = frame.copy()
    width = picture.shape[1]
    scale = width / projection.width
    x_low, x_high = GRID_X_MM
    y_low, y_high = GRID_Y_MM

    def at(x: float, y: float) -> tuple[int, int]:
        u, v = projection.pixel((x, y, 0.0))
        return round(u * scale), round(v * scale)

    overlay = picture.copy()
    for x in range(x_low, x_high + 1, GRID_STEP_MM):
        cv2.line(overlay, at(x, y_low), at(x, y_high), LINE_COLOR, 1, cv2.LINE_AA)
    for y in range(y_low, y_high + 1, GRID_STEP_MM):
        cv2.line(overlay, at(x_low, y), at(x_high, y), LINE_COLOR, 1, cv2.LINE_AA)
    cv2.addWeighted(overlay, 0.6, picture, 0.4, 0, picture)
    font_scale = 0.4 * max(scale, 0.75)
    for x in range(100, x_high + 1, 100):
        for y in LABEL_YS:
            _label(picture, f"x{x}", at(x, y), font_scale)
    for y in range(-200, y_high + 1, 100):
        for x in LABEL_XS:
            _label(picture, f"y{y:+d}" if y else "y0", at(x, y), font_scale)
    return picture


def draw_tool(frame: Frame, projection: Projection, x: float, y: float, z: float) -> Frame:
    """`frame` with a ring on the table directly under the gripper's tip at `x`, `y`, labeled with its height `z`.

    From the side a raised gripper lines up with things further back on the table, so matching it to an object by
    eye goes wrong. The ring sits at table height, on the same grid as the object's base, so the two compare directly.
    """
    picture = frame.copy()
    scale = picture.shape[1] / projection.width
    u, v = projection.pixel((x, y, 0.0))
    center = (round(u * scale), round(v * scale))
    radius = max(round(9 * scale), 6)
    cv2.circle(picture, center, radius + 2, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.circle(picture, center, radius, TOOL_COLOR, 2, cv2.LINE_AA)
    cv2.drawMarker(picture, center, TOOL_COLOR, cv2.MARKER_CROSS, radius, 1, cv2.LINE_AA)
    _label(picture, f"tool z{z:.0f}", (center[0] + radius + 4, center[1] + 4), 0.4 * max(scale, 0.75))
    return picture


def _label(picture: Frame, text: str, where: tuple[int, int], font_scale: float) -> None:
    cv2.putText(picture, text, where, cv2.FONT_HERSHEY_SIMPLEX, font_scale, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(picture, text, where, cv2.FONT_HERSHEY_SIMPLEX, font_scale, LABEL_COLOR, 1, cv2.LINE_AA)


def load(path: Path = DEFAULT_PATH) -> dict[str, Projection]:
    """Each camera's projection from `path`, by camera name. Empty if the file does not exist."""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        name: Projection(
            tuple(tuple(row) for row in entry["matrix"]), entry["width"], entry["height"], entry["error_px"]
        )
        for name, entry in data.items()
    }


def save(projections: dict[str, Projection], path: Path = DEFAULT_PATH) -> None:
    data = {
        name: {"matrix": [list(row) for row in p.matrix], "width": p.width, "height": p.height, "error_px": p.error_px}
        for name, p in projections.items()
    }
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
