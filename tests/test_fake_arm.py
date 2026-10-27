"""`FakeArm`, driven with `encode` and read back with `ReplyReader`, the way later layers will use it."""

import time

import pytest

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.protocol import (
    Battery,
    Command,
    Inbound,
    JointPositions,
    MoveServo,
    MoveTo,
    Pose,
    ReadBattery,
    ReadFirmwareVersion,
    ReadJointPositions,
    ReadPose,
    ReadServoPosition,
    ReplyReader,
    ServoPosition,
    SetServoTorque,
    SetTorque,
    TextLine,
    encode,
)


def send(arm: FakeArm, *commands: Command) -> list[Inbound]:
    for command in commands:
        arm.write(encode(command))
    return ReplyReader().feed(arm.read())


def test_servo_move_shows_in_joint_positions_and_a_pose_move_does_not() -> None:
    arm = FakeArm(pose_interval_s=None)
    move_to = MoveTo(pitch=0, x=150, y=0, z=150, roll=0, claw=0, time_ms=1000)
    move_servo = MoveServo(servo=2, acceleration=100, position=3000, speed=2000)
    assert send(arm, move_to, move_servo, ReadJointPositions()) == [
        JointPositions(positions=(2048, 3000, 2048, 2048, 2048, 2048), angles=(0.0, 83.7, 0.0, 0.0, 0.0, 0.0))
    ]
    assert arm.received == [move_to, move_servo, ReadJointPositions()]


def test_torque_off_is_applied_and_recorded() -> None:
    arm = FakeArm(pose_interval_s=None)
    assert send(arm, SetTorque(on=False), SetServoTorque(servo=3, on=True)) == []
    assert arm.torque == [False, False, True, False, False, False]
    assert arm.received == [SetTorque(on=False), SetServoTorque(servo=3, on=True)]


@pytest.mark.parametrize("torque_off", [SetServoTorque(servo=1, on=False), SetTorque(on=False)])
def test_servo_move_with_torque_off_leaves_the_position(torque_off: Command) -> None:
    arm = FakeArm(pose_interval_s=None)
    move_servo = MoveServo(servo=1, acceleration=100, position=3000, speed=2000)
    assert send(arm, torque_off, move_servo, ReadServoPosition(servo=1), ReadJointPositions()) == [
        ServoPosition(servo=1, position=2048),
        JointPositions(positions=(2048, 2048, 2048, 2048, 2048, 2048), angles=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)),
    ]
    assert arm.received == [torque_off, move_servo, ReadServoPosition(servo=1), ReadJointPositions()]


def test_servo_move_after_torque_comes_back_on_moves_it() -> None:
    arm = FakeArm(pose_interval_s=None)
    torque = [SetServoTorque(servo=1, on=False), SetServoTorque(servo=1, on=True)]
    move_servo = MoveServo(servo=1, acceleration=100, position=3000, speed=2000)
    assert send(arm, *torque, move_servo, ReadServoPosition(servo=1), ReadJointPositions()) == [
        ServoPosition(servo=1, position=3000),
        JointPositions(positions=(3000, 2048, 2048, 2048, 2048, 2048), angles=(83.7, 0.0, 0.0, 0.0, 0.0, 0.0)),
    ]


def test_boot_text_arrives_as_text_lines_before_a_reply() -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(b"rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)\r\nready\n")
    assert send(arm, ReadBattery()) == [
        TextLine("rst:0x1 (POWERON_RESET),boot:0x13 (SPI_FAST_FLASH_BOOT)"),
        TextLine("ready"),
        Battery(millivolts=7400),
    ]


def test_reply_in_small_chunks_after_a_stray_byte_still_parses() -> None:
    arm = FakeArm(chunk_size=3, pose_interval_s=None)
    arm.emit(b"\xff")
    arm.write(encode(ReadPose()))
    reader = ReplyReader()
    chunks: list[bytes] = []
    items: list[Inbound] = []
    while chunk := arm.read():
        chunks.append(chunk)
        items += reader.feed(chunk)
    assert [len(chunk) for chunk in chunks] == [3] * 10 + [1]
    assert items == [Pose(x=200, y=0, z=200, pitch=0.0, roll=0, claw=0, positions=(2048, 2048, 2048, 2048, 2048, 2048))]


@pytest.mark.parametrize(
    ("command", "reply"),
    [
        # "Replies from a servo" in docs/protocol.md gives these bytes for servo 1 at 2048.
        (ReadServoPosition(servo=1), "FF FF 01 04 00 00 08 F2"),
        # The command 1 reply shape from docs/protocol.md, ESP32 1.2.3 and AT32 4.5.6.
        (ReadFirmwareVersion(), "FF FF FF 08 01 01 02 03 04 05 06 E2"),
    ],
)
def test_reply_bytes_match_the_layout_in_the_docs(command: Command, reply: str) -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.write(encode(command))
    assert arm.read() == bytes.fromhex(reply)


def test_frame_split_across_writes_and_two_frames_in_one_write() -> None:
    arm = FakeArm(pose_interval_s=None)
    torque_off, battery = encode(SetTorque(on=False)), encode(ReadBattery())
    arm.write(torque_off[:4])
    assert arm.received == []
    arm.write(torque_off[4:] + battery)
    assert arm.received == [SetTorque(on=False), ReadBattery()]


def test_with_block_closes_the_arm() -> None:
    with FakeArm(pose_interval_s=None) as arm:
        assert arm.closed is False
    assert arm.closed is True


def test_streams_its_current_pose_on_the_first_read_and_then_each_interval() -> None:
    arm = FakeArm(pose_interval_s=0.05)
    reader = ReplyReader()
    first = reader.feed(arm.read())
    too_soon = arm.read()
    arm.write(encode(MoveServo(servo=6, acceleration=20, position=2000, speed=100)))
    time.sleep(0.06)
    assert (first, too_soon, reader.feed(arm.read())) == (
        [Pose(x=200, y=0, z=200, pitch=0.0, roll=0, claw=0, positions=(2048, 2048, 2048, 2048, 2048, 2048))],
        b"",
        [Pose(x=200, y=0, z=200, pitch=0.0, roll=0, claw=0, positions=(2048, 2048, 2048, 2048, 2048, 2000))],
    )


def test_with_no_interval_it_sends_nothing_unasked() -> None:
    arm = FakeArm(pose_interval_s=None)
    first = arm.read()
    time.sleep(0.01)
    arm.write(encode(ReadBattery()))
    assert (first, arm.read()) == (b"", bytes.fromhex("FF FF FF 04 02 E8 1C F6"))


def test_with_a_speed_scale_a_servo_turns_toward_its_goal_at_its_speed_and_stops_short_by_its_sag() -> None:
    arm = FakeArm(pose_interval_s=None, speed_scale=1.0)
    arm.sag[2] = 17
    send(arm, MoveServo(servo=3, acceleration=20, position=2148, speed=100))
    time.sleep(0.3)
    arm.read()
    partway = arm.positions[2]
    time.sleep(1.0)
    arm.read()
    assert (2048 + 25 <= partway <= 2048 + 60, arm.positions[2]) == (True, 2131)


def test_a_new_goal_mid_trip_turns_from_where_the_servo_is() -> None:
    arm = FakeArm(pose_interval_s=None, speed_scale=1.0)
    send(arm, MoveServo(servo=1, acceleration=20, position=2348, speed=400))
    time.sleep(0.25)
    send(arm, MoveServo(servo=1, acceleration=20, position=1748, speed=100))
    time.sleep(0.2)
    arm.read()
    assert 2048 + 40 <= arm.positions[0] <= 2048 + 100


def test_torque_off_mid_trip_stops_the_servo_where_it_is() -> None:
    arm = FakeArm(pose_interval_s=None, speed_scale=1.0)
    send(arm, MoveServo(servo=1, acceleration=20, position=2348, speed=100))
    time.sleep(0.2)
    send(arm, SetServoTorque(servo=1, on=False))
    stopped = arm.positions[0]
    time.sleep(0.3)
    arm.read()
    assert (2048 < stopped < 2348, arm.positions[0]) == (True, stopped)
