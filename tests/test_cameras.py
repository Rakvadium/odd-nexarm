"""Camera specs and JPEG encoding. No webcam is opened."""

from dataclasses import dataclass

import cv2
import numpy as np
import pytest

from odd_nexarm.cameras import CameraSpec, find_webcam, is_black, jpeg


@dataclass
class Info:
    index: int
    name: str
    path: str | None
    vid: int | None
    pid: int | None


C920 = "HD Pro Webcam C920"
LONG = Info(0, C920, r"\\?\usb#vid_046d&pid_08e5&mi_00#7&31c36fd9&0&0000#{65e8773d}\global", 0x046D, 0x08E5)
SHORT = Info(1, C920, r"\\?\usb#vid_046d&pid_08e5&mi_00#6&13e9af92&0&0000#{65e8773d}\global", 0x046D, 0x08E5)
OBS = Info(2, "OBS Virtual Camera", None, None, None)


def test_a_spec_reads_name_equals_match() -> None:
    assert CameraSpec.parse("ShortSide=046D:08E5") == CameraSpec("ShortSide", "046D:08E5")


@pytest.mark.parametrize("text", ["ShortSide", "=046D:08E5", "ShortSide="])
def test_a_spec_without_both_halves_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="expected NAME=MATCH"):
        CameraSpec.parse(text)


@pytest.mark.parametrize("webcams", [[LONG, SHORT, OBS], [SHORT, OBS, LONG]])
def test_two_webcams_of_one_model_are_told_apart_by_path(webcams: list[Info]) -> None:
    assert find_webcam("7&31C36FD9", webcams) == LONG.index
    assert find_webcam("6&13e9af92", webcams) == SHORT.index


@pytest.mark.parametrize("match", ["046D:08E5", "c920"])
def test_a_match_that_fits_two_webcams_is_refused(match: str) -> None:
    assert find_webcam(match, [LONG, OBS]) == LONG.index
    with pytest.raises(LookupError, match="2 webcams match") as error:
        find_webcam(match, [LONG, SHORT, OBS])
    assert "7&31c36fd9" in str(error.value) and "6&13e9af92" in str(error.value)


def test_a_missing_webcam_lists_what_is_connected() -> None:
    with pytest.raises(LookupError, match="no webcam matches 1532:0E05") as error:
        find_webcam("1532:0E05", [LONG])
    assert "7&31c36fd9" in str(error.value)
    with pytest.raises(LookupError, match="Connected: none"):
        find_webcam("1532:0E05", [])


def test_black_is_told_from_a_dark_room() -> None:
    dark = np.zeros((90, 160, 3), dtype=np.uint8)
    assert is_black(dark)
    dark[40, 80] = 60
    assert not is_black(dark)


def test_jpeg_scales_down_to_the_width_and_keeps_the_shape() -> None:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    picture = cv2.imdecode(np.frombuffer(jpeg(frame, 640), dtype=np.uint8), cv2.IMREAD_COLOR)
    assert picture is not None and picture.shape == (360, 640, 3)


def test_jpeg_never_scales_up() -> None:
    frame = np.zeros((90, 160, 3), dtype=np.uint8)
    picture = cv2.imdecode(np.frombuffer(jpeg(frame, 640), dtype=np.uint8), cv2.IMREAD_COLOR)
    assert picture is not None and picture.shape == (90, 160, 3)
