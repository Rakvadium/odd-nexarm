"""`ArmClient` against `FakeArm`."""

import time

import pytest

from odd_nexarm.client import ArmClient
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.protocol import Battery, JointPositions, Pose, ReadBattery, ReadJointPositions, ReadPose, TextLine

BOOT_TEXT = b"rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\nready\n"


class DeafArm(FakeArm):
    """Answers nothing, because it never takes in what it is sent."""

    def write(self, data: bytes) -> None:
        pass


def test_ask_returns_the_fakes_joint_positions() -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.positions = [1024, 2048, 3072, 2048, 2048, 2048]
    assert ArmClient(arm).ask(ReadJointPositions()) == JointPositions(
        positions=(1024, 2048, 3072, 2048, 2048, 2048), angles=(-90.0, 0.0, 90.0, 0.0, 0.0, 0.0)
    )


def test_ask_skips_boot_text_and_a_stray_byte_and_keeps_the_text() -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(BOOT_TEXT + b"\xff")
    client = ArmClient(arm)
    assert client.ask(ReadBattery()) == Battery(millivolts=7400)
    assert list(client.unmatched) == [
        TextLine("rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)"),
        TextLine("ready"),
    ]


def test_ask_takes_the_first_matching_reply_and_keeps_the_rest() -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(bytes.fromhex("FF FF FF 04 02 DD 1C 01"))
    client = ArmClient(arm)
    assert client.ask(ReadBattery()) == Battery(millivolts=7389)
    assert list(client.unmatched) == [Battery(millivolts=7400)]


def test_unmatched_keeps_only_the_newest_items() -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(b"".join(f"line {number}\n".encode() for number in range(101)))
    client = ArmClient(arm)
    client.ask(ReadBattery())
    assert (len(client.unmatched), client.unmatched[0], client.unmatched[-1]) == (
        100,
        TextLine("line 1"),
        TextLine("line 100"),
    )


def test_ask_with_no_answer_times_out_naming_the_query() -> None:
    client = ArmClient(DeafArm(pose_interval_s=None))
    start = time.monotonic()
    with pytest.raises(TimeoutError) as raised:
        client.ask(ReadPose(), timeout_s=0.1)
    elapsed = time.monotonic() - start
    assert str(raised.value) == "no reply to ReadPose() within 0.1 s"
    assert 0.1 <= elapsed < 0.3


def test_listen_returns_boot_text_as_text_lines() -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(BOOT_TEXT)
    assert ArmClient(arm).listen(0.05) == [
        TextLine("rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)"),
        TextLine("ready"),
    ]


def test_reply_in_three_byte_chunks_still_pairs() -> None:
    arm = FakeArm(chunk_size=3, pose_interval_s=None)
    arm.positions = [2000, 2100, 2200, 2300, 2400, 2500]
    assert ArmClient(arm).ask(ReadPose()) == Pose(
        x=200, y=0, z=200, pitch=0.0, roll=0, claw=0, positions=(2000, 2100, 2200, 2300, 2400, 2500)
    )
