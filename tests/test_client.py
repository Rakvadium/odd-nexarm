"""`ArmClient` against `FakeArm`."""

import time

import pytest

from odd_nexarm.client import ArmClient
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.protocol import Battery, JointPositions, Pose, ReadBattery, ReadJointPositions, ReadPose, TextLine

STALE_BATTERY = bytes.fromhex("FF FF FF 04 02 DD 1C 01")
"""A battery reply of 7389 mV, where the fake answers 7400."""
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


class TwiceAnswered(FakeArm):
    """Sends a second battery reply, of 7389 mV, right after each of its own replies."""

    def write(self, data: bytes) -> None:
        super().write(data)
        self.emit(STALE_BATTERY)


def test_ask_takes_the_first_matching_reply_and_keeps_the_rest() -> None:
    client = ArmClient(TwiceAnswered(pose_interval_s=None))
    assert client.ask(ReadBattery()) == Battery(millivolts=7400)
    assert list(client.unmatched) == [Battery(millivolts=7389)]


def test_a_reply_waiting_before_the_ask_does_not_answer_it() -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(STALE_BATTERY)
    client = ArmClient(arm)
    assert client.ask(ReadBattery()) == Battery(millivolts=7400)
    assert list(client.unmatched) == [Battery(millivolts=7389)]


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


def test_last_pose_follows_the_stream_through_poll_and_listen() -> None:
    arm = FakeArm(pose_interval_s=0.05)
    client = ArmClient(arm)
    assert client.last_pose is None
    before = time.monotonic()
    still = (2048, 2048, 2048, 2048, 2048, 2048)
    assert client.poll() == [Pose(x=200, y=0, z=200, pitch=0.0, roll=0, claw=0, positions=still)]
    first = client.last_pose
    assert first is not None
    assert (first.pose.positions, before <= first.at <= time.monotonic()) == (still, True)
    arm.positions[4] = 2068
    client.listen(0.08)
    assert client.last_pose is not None
    assert (client.last_pose.pose.positions, client.last_pose.at > first.at) == (
        (2048, 2048, 2048, 2048, 2068, 2048),
        True,
    )


def test_a_pose_reply_to_ask_is_the_last_pose() -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.positions = [2000, 2100, 2200, 2300, 2400, 2500]
    client = ArmClient(arm)
    client.ask(ReadPose())
    assert client.last_pose is not None
    assert client.last_pose.pose.positions == (2000, 2100, 2200, 2300, 2400, 2500)


def test_poll_with_nothing_waiting_returns_nothing_promptly() -> None:
    client = ArmClient(FakeArm(pose_interval_s=None))
    start = time.monotonic()
    assert client.poll() == []
    assert time.monotonic() - start < 0.05
