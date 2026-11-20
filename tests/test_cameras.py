"""Camera specs and JPEG encoding. No webcam is opened."""

import cv2
import numpy as np
import pytest

from odd_nexarm.cameras import CameraSpec, jpeg


def test_a_spec_reads_name_equals_match() -> None:
    assert CameraSpec.parse("ShortSide=046D:08E5") == CameraSpec("ShortSide", "046D:08E5")


@pytest.mark.parametrize("text", ["ShortSide", "=046D:08E5", "ShortSide="])
def test_a_spec_without_both_halves_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="expected NAME=MATCH"):
        CameraSpec.parse(text)


def test_jpeg_scales_down_to_the_width_and_keeps_the_shape() -> None:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    picture = cv2.imdecode(np.frombuffer(jpeg(frame, 640), dtype=np.uint8), cv2.IMREAD_COLOR)
    assert picture is not None and picture.shape == (360, 640, 3)


def test_jpeg_never_scales_up() -> None:
    frame = np.zeros((90, 160, 3), dtype=np.uint8)
    picture = cv2.imdecode(np.frombuffer(jpeg(frame, 640), dtype=np.uint8), cv2.IMREAD_COLOR)
    assert picture is not None and picture.shape == (90, 160, 3)
