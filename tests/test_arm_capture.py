"""Replays bytes captured from the real arm on 2026-10-26 by tools/hardware_check_read.py."""

from collections import Counter
from pathlib import Path

from odd_nexarm.protocol import (
    Battery,
    FirmwareVersion,
    Inbound,
    JointPositions,
    Pose,
    ReplyReader,
    TextLine,
    Version,
)

CAPTURE = Path(__file__).parent / "fixtures" / "hardware_check_read_2026-10-26.txt"


def replay(log: Path) -> list[Inbound]:
    """Feed every `rx` line of a hardware check log to one `ReplyReader`, one line per chunk, in logged order."""
    reader = ReplyReader()
    items: list[Inbound] = []
    for line in log.read_text(encoding="utf-8").splitlines():
        label, _, hex_bytes = line.split(" ms  ", 1)[1].partition("  ")
        if label == "rx":
            items += reader.feed(bytes.fromhex(hex_bytes))
    return items


def test_the_capture_parses_into_streamed_poses_replies_and_debug_text() -> None:
    items = replay(CAPTURE)
    assert Counter(type(item).__name__ for item in items) == {
        "Pose": 23,
        "TextLine": 6,
        "FirmwareVersion": 1,
        "Battery": 1,
        "JointPositions": 1,
    }
    assert [item for item in items if not isinstance(item, Pose)] == [
        TextLine("[CB] id=0xFF cmd=1 len=2"),
        FirmwareVersion(esp32=Version(1, 0, 1), at32=Version(1, 0, 2)),
        TextLine("[FW] ESP32=1.0.1 AT32=1.0.2"),
        TextLine("[CB] id=0xFF cmd=2 len=2"),
        Battery(millivolts=12318),
        TextLine("[CB] id=0xFF cmd=65 len=2"),
        JointPositions(positions=(2029, 2078, 2032, 2113, 2047, 2048), angles=(-1.6, 92.6, -91.4, -5.7, 0.0, 0.0)),
        TextLine("[CB] id=0xFF cmd=11 len=2"),
        TextLine("[CB] id=0x01 cmd=2 len=4"),
    ]
    assert items[0] == Pose(
        x=301, y=9, z=330, pitch=-4.4, roll=0, claw=0, positions=(2029, 2078, 2032, 2113, 2047, 2047)
    )
