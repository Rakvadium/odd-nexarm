import json
from pathlib import Path
from typing import TypedDict

import pytest

FIXTURE = Path(__file__).parent / "fixtures" / "golden_frames.json"
SAFETY_CLASSES = {"read", "motion", "persistent", "unknown"}


class Frame(TypedDict):
    name: str
    hex: str
    safety: str


def load_frames() -> list[Frame]:
    with FIXTURE.open(encoding="utf-8") as f:
        return json.load(f)["frames"]


FRAMES = load_frames()


@pytest.mark.parametrize("frame", FRAMES, ids=[frame["name"] for frame in FRAMES])
def test_golden_frame_is_well_formed(frame: Frame) -> None:
    data = bytes.fromhex(frame["hex"])
    assert data[:2] == b"\xff\xff", "header must be FF FF"
    assert data[3] == len(data) - 4, "length byte must count every byte after it"
    assert data[-1] == ~sum(data[2:-1]) & 0xFF, "checksum must be NOT of the sum from id through the last param"
    assert frame["safety"] in SAFETY_CLASSES
