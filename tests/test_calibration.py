"""Fitting the table to a camera, drawing the grid, and saving the calibration. No camera or arm."""

from pathlib import Path

import numpy as np
import pytest

from odd_nexarm.calibration import Projection, draw_grid, fit_table, load, save, table_spot

CAMERA = Projection(
    ((800.0, -300.0, 0.0, 400000.0), (0.0, -100.0, -800.0, 300000.0), (0.0, -1.0, 0.0, 1000.0)), 1280, 720, 0
)
"""A made-up camera 1 m from the arm along -y, looking at it."""


SPOTS = [(250.0, 0.0), (200.0, -150.0), (320.0, -160.0), (320.0, 150.0), (210.0, 170.0), (290.0, 60.0)]


def test_the_table_fit_recovers_where_the_camera_sees_the_table() -> None:
    fitted = fit_table(SPOTS, [CAMERA.pixel((x, y, 0.0)) for x, y in SPOTS], 1280, 720)
    assert fitted.error_px == pytest.approx(0, abs=0.1)
    assert fitted.pixel((400.0, 200.0, 0.0)) == pytest.approx(CAMERA.pixel((400.0, 200.0, 0.0)))


def test_a_pixel_maps_back_to_its_spot_on_the_table() -> None:
    fitted = fit_table(SPOTS, [CAMERA.pixel((x, y, 0.0)) for x, y in SPOTS], 1280, 720)
    assert table_spot(fitted, CAMERA.pixel((330.0, -95.0, 0.0))) == pytest.approx((330.0, -95.0))


def test_the_table_fit_needs_four_spots() -> None:
    with pytest.raises(ValueError, match="need at least 4 spots"):
        fit_table(SPOTS[:3], [CAMERA.pixel((x, y, 0.0)) for x, y in SPOTS[:3]], 1280, 720)


def test_the_grid_draws_on_a_copy_of_the_same_size() -> None:
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    picture = draw_grid(frame, CAMERA)
    assert picture.shape == frame.shape and picture.any() and not frame.any()


def test_a_saved_calibration_loads_back(tmp_path: Path) -> None:
    save({"LongSide": CAMERA}, tmp_path / "calibration.json")
    assert load(tmp_path / "calibration.json") == {"LongSide": CAMERA}
    assert load(tmp_path / "missing.json") == {}


def test_the_tool_ring_draws_on_a_copy_where_the_tip_is_over_the_table() -> None:
    from odd_nexarm.calibration import draw_tool

    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    picture = draw_tool(frame, CAMERA, 250.0, 0.0, 40.0)
    u, v = (round(c) for c in CAMERA.pixel((250.0, 0.0, 0.0)))
    assert picture[v - 20 : v + 20, u - 20 : u + 20].any() and not frame.any()
