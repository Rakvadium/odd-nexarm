"""The protocol layer, driven through its public names only.

Each golden frame is checked three ways against one hand-written command. Encoding the command gives the
fixture's bytes, decoding the fixture's bytes gives the command back, and the safety classes match.
Reply bytes here are written by hand from docs/protocol.md, never built by the library.
"""

import inspect
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TypedDict

import pytest

from odd_nexarm import protocol
from odd_nexarm.protocol import (
    Battery,
    Beep,
    ChecksumMismatch,
    Command,
    Device,
    FactoryReset,
    FirmwareVersion,
    Frame,
    JointPositions,
    MalformedReply,
    MoveBy,
    MoveServo,
    MoveTo,
    Pose,
    Query,
    ReadActionEdit,
    ReadBattery,
    ReadChassis,
    ReadCoordinateLimits,
    ReadFirmwareVersion,
    ReadJointPositions,
    ReadKinematics,
    ReadPose,
    ReadServoOffset,
    ReadServoPosition,
    ReadSyncTeach,
    Reply,
    ReplyReader,
    Safety,
    ScanWifiChannels,
    ServoError,
    ServoOffset,
    ServoPosition,
    SetFaceTracking,
    SetServoTorque,
    SetTorque,
    StopActionGroup,
    StopMotors,
    TextLine,
    Version,
    WriteServoBaud,
    decode_command,
    encode,
)

ROOT = Path(__file__).parents[1]


class FixtureFrame(TypedDict):
    name: str
    hex: str
    safety: str


FRAMES: list[FixtureFrame] = json.loads((ROOT / "tests/fixtures/golden_frames.json").read_text("utf-8"))["frames"]

EXPECTED: dict[str, Command] = {
    **{
        f"servo_all_home_id{servo}": MoveServo(servo=servo, acceleration=100, position=2048, speed=2000)
        for servo in range(1, 7)
    },
    "servo_torque_on_id1": SetServoTorque(servo=1, on=True),
    "servo_torque_off_id1": SetServoTorque(servo=1, on=False),
    "servo_read_position_id1": ReadServoPosition(servo=1),
    "coordinate_reset_home": MoveTo(pitch=0, x=200, y=0, z=200, roll=0, claw=0, time_ms=1000),
    "move_increment_x_plus_10": MoveBy(dx=10, dy=0, dz=0, dpitch=0, droll=0, dclaw=0, time_ms=500),
    "get_current_coordinates": ReadPose(),
    "read_firmware_version": ReadFirmwareVersion(),
    "read_battery_voltage": ReadBattery(),
    "read_joint_positions": ReadJointPositions(),
    "read_coordinate_limits": ReadCoordinateLimits(),
    "read_kinematics_params": ReadKinematics(),
    "read_chassis_config": ReadChassis(),
    "scan_wifi_channels": ScanWifiChannels(),
    "action_edit_query": ReadActionEdit(),
    "sync_teach_query": ReadSyncTeach(),
    **{f"read_servo_offset_id{servo}": ReadServoOffset(servo=servo) for servo in range(1, 7)},
    "torque_all_on": SetTorque(on=True),
    "torque_all_off": SetTorque(on=False),
    "action_group_stop": StopActionGroup(),
    "stop_all_motors": StopMotors(),
    "face_track_start": SetFaceTracking(on=True),
    "face_track_stop": SetFaceTracking(on=False),
    "buzzer_default": Beep(on_ms=100, off_ms=100, count=2, frequency_hz=2000),
    "factory_reset": FactoryReset(),
    "servo_baud_all_recover_1m": WriteServoBaud(servo=254, baud_code=0),
}


def library_classes[T](base: type[T]) -> set[type[T]]:
    """Every subclass of `base` that a module inside odd_nexarm.protocol defines by name, at any depth."""
    found: set[type[T]] = set()
    unvisited = [base]
    while unvisited:
        for sub in unvisited.pop().__subclasses__():
            in_library = sub.__module__.startswith("odd_nexarm.protocol")
            if in_library and getattr(sys.modules[sub.__module__], sub.__name__, None) is sub:
                found.add(sub)
                unvisited.append(sub)
    return found


def test_every_fixture_frame_has_an_expected_command() -> None:
    assert sorted(EXPECTED) == sorted(frame["name"] for frame in FRAMES)


@pytest.mark.parametrize("frame", FRAMES, ids=[frame["name"] for frame in FRAMES])
def test_golden_frame(frame: FixtureFrame) -> None:
    command = EXPECTED[frame["name"]]
    raw = bytes.fromhex(frame["hex"])
    assert encode(command) == raw
    assert decode_command(raw) == command
    assert command.safety == Safety(frame["safety"])


@pytest.mark.parametrize(
    ("build", "message"),
    [
        (lambda: MoveServo(servo=7, acceleration=100, position=2048, speed=2000), "servo 7 is outside 1..6"),
        (lambda: MoveServo(servo=1, acceleration=100, position=4096, speed=2000), "position 4096 is outside 0..4095"),
        (lambda: MoveServo(servo=1, acceleration=100, position=2048, speed=0), "speed 0 is outside 10..3400"),
        (lambda: MoveServo(servo=1, acceleration=0, position=2048, speed=2000), "acceleration 0 is outside 1..254"),
        (
            lambda: MoveTo(pitch=0, x=200, y=0, z=200, roll=0, claw=0, time_ms=65536),
            "time_ms 65536 is outside 0..65535",
        ),
        (
            lambda: MoveTo(pitch=3276.8, x=200, y=0, z=200, roll=0, claw=0, time_ms=1000),
            "pitch 3276.8 is outside -3276.8..3276.7",
        ),
        (
            lambda: MoveTo(pitch=-3276.85, x=200, y=0, z=200, roll=0, claw=0, time_ms=1000),
            "pitch -3276.85 is outside -3276.8..3276.7",
        ),
        (
            lambda: MoveTo(pitch=3276.74, x=200, y=0, z=200, roll=0, claw=0, time_ms=1000),
            "pitch 3276.74 is outside -3276.8..3276.7",
        ),
        (
            lambda: MoveTo(pitch=float("nan"), x=200, y=0, z=200, roll=0, claw=0, time_ms=1000),
            "pitch nan is outside",
        ),
        (lambda: MoveBy(dx=-32769, dy=0, dz=0, dpitch=0, droll=0, dclaw=0, time_ms=500), "dx -32769 is outside"),
        (lambda: WriteServoBaud(servo=255, baud_code=0), "servo 255 is outside 1..254"),
        (lambda: ReadServoOffset(servo=0), "servo 0 is outside 1..6"),
    ],
)
def test_out_of_range_field_is_refused_at_construction(build: Callable[[], Command], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build()


@pytest.mark.parametrize(
    ("cls", "fields", "message"),
    [
        (
            MoveServo,
            '{"servo": 1, "acceleration": 100, "position": 2048.6, "speed": 2000}',
            "position 2048.6 is not a whole number",
        ),
        (
            MoveServo,
            '{"servo": 1.5, "acceleration": 100, "position": 2048, "speed": 2000}',
            "servo 1.5 is not a whole number",
        ),
        (
            MoveServo,
            '{"servo": 1, "acceleration": 100, "position": NaN, "speed": 2000}',
            "position nan is not a whole number",
        ),
        (
            MoveTo,
            '{"pitch": 0, "x": 200.5, "y": 0, "z": 200, "roll": 0, "claw": 0, "time_ms": 1000}',
            "x 200.5 is not a whole number",
        ),
        (
            MoveBy,
            '{"dx": 0, "dy": 0, "dz": 0, "dpitch": 0, "droll": 0, "dclaw": 0, "time_ms": 499.9}',
            "time_ms 499.9 is not a whole number",
        ),
        (SetTorque, '{"on": 0.5}', "on 0.5 is not a whole number"),
    ],
)
def test_fraction_in_a_whole_number_field_is_refused(cls: type[Command], fields: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        cls(**json.loads(fields))


def test_whole_number_field_takes_a_float_with_no_fraction() -> None:
    move = MoveServo(**json.loads('{"servo": 1, "acceleration": 100.0, "position": 2048.0, "speed": 2000}'))
    assert encode(move) == bytes.fromhex("FF FF 01 0A 03 29 64 00 08 00 00 D0 07 85")


def test_pitch_at_each_end_of_its_range_is_taken() -> None:
    lowest = MoveTo(pitch=-3276.8, x=0, y=0, z=0, roll=0, claw=0, time_ms=0)
    highest = MoveTo(pitch=3276.7, x=0, y=0, z=0, roll=0, claw=0, time_ms=0)
    assert encode(lowest) == bytes.fromhex("FF FF FF 10 08 00 80 00 00 00 00 00 00 00 00 00 00 00 00 68")
    assert encode(highest) == bytes.fromhex("FF FF FF 10 08 FF 7F 00 00 00 00 00 00 00 00 00 00 00 00 6A")


def test_pitch_goes_out_in_tenths_rounded() -> None:
    raw = encode(MoveTo(pitch=12.37, x=0, y=0, z=0, roll=0, claw=0, time_ms=0))
    assert raw == bytes.fromhex("FF FF FF 10 08 7C 00 00 00 00 00 00 00 00 00 00 00 00 00 6C")


@pytest.mark.parametrize(
    ("command", "raw"),
    [
        (
            MoveTo(pitch=45.5, x=150, y=-20, z=100, roll=10, claw=0, time_ms=800),
            "FF FF FF 10 08 C7 01 96 00 EC FF 64 00 0A 00 00 00 20 03 0E",
        ),
        (
            MoveTo(pitch=-45.5, x=150, y=-20, z=100, roll=10, claw=0, time_ms=800),
            "FF FF FF 10 08 39 FE 96 00 EC FF 64 00 0A 00 00 00 20 03 9F",
        ),
        (
            MoveBy(dx=5, dy=0, dz=-5, dpitch=12.3, droll=0, dclaw=0, time_ms=50),
            "FF FF FF 10 32 05 00 00 00 FB FF 7B 00 00 00 00 00 32 00 12",
        ),
        (
            MoveBy(dx=5, dy=0, dz=-5, dpitch=-4.5, droll=0, dclaw=0, time_ms=50),
            "FF FF FF 10 32 05 00 00 00 FB FF D3 FF 00 00 00 00 32 00 BB",
        ),
    ],
)
def test_pitch_goes_out_in_tenths_in_its_place(command: Command, raw: str) -> None:
    assert encode(command) == bytes.fromhex(raw)
    assert decode_command(bytes.fromhex(raw)) == command


def test_fixed_params_go_out_as_declared_even_if_the_object_is_changed() -> None:
    move = MoveServo(servo=1, acceleration=100, position=2048, speed=2000)
    object.__setattr__(move, "register", 40)
    object.__setattr__(move, "goal_time", 500)
    assert encode(move) == bytes.fromhex("FF FF 01 0A 03 29 64 00 08 00 00 D0 07 85")


def test_unknown_frame_decodes_to_a_bare_frame() -> None:
    assert decode_command(bytes.fromhex("FF FF FF 02 36 C8")) == Frame(address=0xFF, code=54)


def test_command_with_a_value_no_class_accepts_decodes_to_a_bare_frame() -> None:
    move_to_5000 = bytes.fromhex("FF FF 01 0A 03 29 64 88 13 00 00 D0 07 F2")
    flag_of_2 = bytes.fromhex("FF FF FF 03 3D 02 BE")
    assert decode_command(move_to_5000) == Frame(address=1, code=3, data=bytes.fromhex("29 64 88 13 00 00 D0 07"))
    assert decode_command(flag_of_2) == Frame(address=0xFF, code=61, data=b"\x02")


def test_decode_command_refuses_a_bad_checksum() -> None:
    with pytest.raises(ValueError, match="checksum 00 should be 85"):
        decode_command(bytes.fromhex("FF FF 01 0A 03 29 64 00 08 00 00 D0 07 00"))


def test_command_class_without_code_and_safety_is_refused() -> None:
    with pytest.raises(TypeError, match="Unregistered must give both code= and safety="):

        class Unregistered(Command):  # pyright: ignore[reportUnusedClass]
            pass

    with pytest.raises(TypeError, match="HalfLine must give both code= and safety="):

        class HalfLine(Command, code=99):  # pyright: ignore[reportCallIssue, reportGeneralTypeIssues, reportUnusedClass]
            pass


def test_command_field_without_a_wire_is_refused() -> None:
    with pytest.raises(TypeError, match="Untyped.speed needs a type that carries a Wire"):

        class Untyped(Command, code=99, safety=Safety.MOTION):  # pyright: ignore[reportUnusedClass]
            speed: int


def test_command_class_cannot_relabel_a_code_with_another_safety_class() -> None:
    with pytest.raises(
        TypeError, match="Relabeled says read, but FactoryReset sends the same code and says persistent"
    ):

        class Relabeled(Command, code=84, safety=Safety.READ):  # pyright: ignore[reportUnusedClass]
            pass

    assert decode_command(bytes.fromhex("FF FF FF 02 54 AA")) == FactoryReset()


def test_command_class_outside_the_protocol_package_is_refused() -> None:
    with pytest.raises(
        TypeError, match="Extra is not in odd_nexarm/protocol/commands.py, the only file that defines commands"
    ):

        class Extra(Command, code=99, safety=Safety.READ):  # pyright: ignore[reportUnusedClass]
            __module__ = "odd_nexarm.protocol.commands"

    assert decode_command(bytes.fromhex("FF FF FF 02 63 9B")) == Frame(address=0xFF, code=99)


def test_every_message_class_is_exported() -> None:
    names = {cls.__name__ for cls in library_classes(Command) | library_classes(Reply)}
    assert {"MoveServo", "ReadServoPosition", "ServoError", "JointPositions"} <= names
    assert names - set(protocol.__all__) == set()


def test_only_a_typed_query_has_query_in_its_name() -> None:
    commands = library_classes(Command)
    assert Query in commands
    assert {cls.__name__ for cls in commands if "Query" in cls.__name__ and not issubclass(cls, Query)} == set()


def test_safety_classes_match_docs() -> None:
    documented: dict[int, Safety] = {}
    for line in (ROOT / "docs/protocol.md").read_text("utf-8").splitlines():
        cells = line.split(" | ")
        if len(cells) == 6 and cells[0][2:].isdigit() and cells[1].startswith("`CMD_"):
            documented[int(cells[0][2:])] = Safety(cells[4].split("`")[1])
    arm_commands = [cls for cls in library_classes(Command) if not inspect.isabstract(cls) and cls.device is Device.ARM]
    assert len(arm_commands) == 20
    for cls in arm_commands:
        assert cls.safety == documented[cls.code], cls.__name__


def test_queries_pair_only_with_their_own_reply() -> None:
    offset_2 = ServoOffset(servo=2, offset=-10)
    error_1 = ServoError(servo=1, error=0x20, data=b"")
    assert ReadServoOffset(servo=2).answered_by(offset_2) == offset_2
    assert ReadServoOffset(servo=1).answered_by(offset_2) is None
    assert ReadServoPosition(servo=1).answered_by(error_1) == error_1
    assert ReadServoPosition(servo=2).answered_by(error_1) is None
    assert ReadBattery().answered_by(offset_2) is None


def test_servo_error_cannot_hold_error_zero() -> None:
    with pytest.raises(ValueError, match="error 0 is outside 1..255"):
        ServoError(servo=1, error=0, data=b"")


SERVO_1_AT_2048 = bytes.fromhex("FF FF 01 04 00 00 08 F2")
SERVO_1_ERROR = bytes.fromhex("FF FF 01 04 20 00 08 D2")
SERVO_1_AT_4096 = bytes.fromhex("FF FF 01 04 00 00 10 EA")
BATTERY_7400 = bytes.fromhex("FF FF FF 04 02 E8 1C F6")
BATTERY_TOO_LONG = bytes.fromhex("FF FF FF 05 02 E8 1C 00 F5")
JOINTS_REPLY = bytes.fromhex(
    "FF FF FF 1A 41 00 08 00 00 28 08 DD FF AE 04 00 00 D6 04 00 00 00 08 00 00 00 08 00 00 F5"
)
BOOT_TEXT = b"ets Jun  8 2016 00:22:57\r\nrst:0x1 (POWERON_RESET)\r\n"


def test_reader_finds_replies_between_boot_text() -> None:
    items = ReplyReader().feed(BOOT_TEXT + SERVO_1_AT_2048 + b"ready\n" + JOINTS_REPLY)
    assert items == [
        TextLine("ets Jun  8 2016 00:22:57"),
        TextLine("rst:0x1 (POWERON_RESET)"),
        ServoPosition(servo=1, position=2048),
        TextLine("ready"),
        JointPositions(positions=(2048, 2088, 1198, 1238, 2048, 2048), angles=(0, -3.5, 0, 0, 0, 0)),
    ]


SPLIT_STREAM = BOOT_TEXT + SERVO_1_AT_2048 + b"\xff" + SERVO_1_ERROR + b"ok\n" + JOINTS_REPLY


@pytest.mark.parametrize("cut", range(1, len(SPLIT_STREAM)))
def test_reader_gives_the_same_items_for_any_split(cut: int) -> None:
    reader = ReplyReader()
    assert reader.feed(SPLIT_STREAM[:cut]) + reader.feed(SPLIT_STREAM[cut:]) == [
        TextLine("ets Jun  8 2016 00:22:57"),
        TextLine("rst:0x1 (POWERON_RESET)"),
        ServoPosition(servo=1, position=2048),
        ServoError(servo=1, error=0x20, data=b"\x00\x08"),
        TextLine("ok"),
        JointPositions(positions=(2048, 2088, 1198, 1238, 2048, 2048), angles=(0, -3.5, 0, 0, 0, 0)),
    ]


def test_bad_checksum_is_reported_and_the_next_frame_still_parses() -> None:
    corrupt = SERVO_1_AT_2048[:-1] + b"\x00"
    items = ReplyReader().feed(corrupt + SERVO_1_AT_2048)
    assert items == [ChecksumMismatch(corrupt), ServoPosition(servo=1, position=2048)]


def test_false_header_does_not_hide_a_real_frame() -> None:
    assert ReplyReader().feed(b"\xff" + SERVO_1_AT_2048) == [ServoPosition(servo=1, position=2048)]


def test_false_header_with_a_valid_length_does_not_swallow_a_real_frame() -> None:
    false_start = b"\xff\xff\x01\x04"
    assert ReplyReader().feed(false_start + SERVO_1_AT_2048) == [
        ChecksumMismatch(false_start + SERVO_1_AT_2048[:4]),
        ServoPosition(servo=1, position=2048),
    ]


def test_false_long_length_does_not_hold_a_later_frame() -> None:
    assert ReplyReader().feed(b"\xff\xff\xff\xff" + SERVO_1_AT_2048) == [ServoPosition(servo=1, position=2048)]


SERVO_6_AT_2048 = bytes.fromhex("FF FF 06 04 00 00 08 ED")


def test_stray_ff_does_not_hold_back_a_servo_6_status() -> None:
    assert ReplyReader().feed(b"\xff" + SERVO_6_AT_2048) == [ServoPosition(servo=6, position=2048)]


def test_frame_cut_short_does_not_hold_back_the_next_frame() -> None:
    start_of_a_pose = bytes.fromhex("FF FF FF 1A 0B C8 00")
    assert ReplyReader().feed(start_of_a_pose + SERVO_1_AT_2048) == [ServoPosition(servo=1, position=2048)]


def test_reply_waits_for_its_tail_when_no_good_frame_is_inside() -> None:
    reader = ReplyReader()
    assert reader.feed(BATTERY_7400[:-1]) == []
    assert reader.feed(BATTERY_7400[-1:]) == [Battery(millivolts=7400)]


def test_good_frame_inside_from_an_unknown_address_does_not_split_a_reply() -> None:
    pose = bytes.fromhex("FF FF FF 1A 0B C8 00 00 00 C8 00 7D 00 FB FF D3 00 00 08 00 08 00 08 00 08 00 08 00 08 D1")
    assert ReplyReader().feed(pose) == [
        Pose(x=200, y=0, z=200, pitch=12.5, roll=-5, claw=211, positions=(2048, 2048, 2048, 2048, 2048, 2048))
    ]


def with_checksum(body: bytes) -> bytes:
    """`FF FF`, then `body`, then the Feetech checksum of `body` as docs/protocol.md gives it."""
    return b"\xff\xff" + body + bytes([~sum(body) & 0xFF])


def test_every_battery_reading_in_a_clean_stream_parses() -> None:
    reader = ReplyReader()
    wrong = [
        mv
        for mv in range(0x10000)
        if reader.feed(with_checksum(bytes([0xFF, 4, 2, mv & 0xFF, mv >> 8]))) != [Battery(millivolts=mv)]
    ]
    assert wrong == []


def test_every_servo_position_in_a_clean_stream_parses() -> None:
    reader = ReplyReader()
    wrong = [
        (servo, position)
        for servo in range(1, 7)
        for position in range(4096)
        if reader.feed(with_checksum(bytes([servo, 4, 0, position & 0xFF, position >> 8])))
        != [ServoPosition(servo=servo, position=position)]
    ]
    assert wrong == []


BATTERY_7389 = bytes.fromhex("FF FF FF 04 02 DD 1C 01")
"""Also reads as a stray FF, then an error status from servo 4 with no data, then a stray 01."""


@pytest.mark.parametrize(
    ("stream", "whole", "inner", "inner_ends"),
    [
        (BATTERY_7389, Battery(millivolts=7389), ServoError(servo=4, error=0xDD, data=b""), 7),
        (
            b"\xff" + SERVO_6_AT_2048 + b"\x01",
            Frame(address=0xFF, code=4, data=b"\x00\x00\x08\xed"),
            ServoPosition(servo=6, position=2048),
            9,
        ),
    ],
)
def test_window_wins_once_complete_and_the_frame_inside_wins_only_while_it_is_not(
    stream: bytes, whole: Reply | Frame, inner: Reply, inner_ends: int
) -> None:
    for cut in range(1, len(stream) + 1):
        reader = ReplyReader()
        assert reader.feed(stream[:cut]) + reader.feed(stream[cut:]) == [inner if cut == inner_ends else whole], cut


def test_good_window_wins_over_a_frame_that_ends_after_it() -> None:
    servo_4_at_2288 = bytes.fromhex("FF FF 04 04 00 F0 08 FF")
    assert ReplyReader().feed(b"\xff" + servo_4_at_2288) == [Frame(address=0xFF, code=4, data=b"\x00\xf0")]


def test_reply_whose_data_does_not_fit_is_malformed() -> None:
    assert ReplyReader().feed(BATTERY_TOO_LONG + SERVO_1_AT_4096) == [
        MalformedReply(frame=Frame(address=0xFF, code=2, data=b"\xe8\x1c\x00"), reason="expected 2 data bytes, got 3"),
        MalformedReply(frame=Frame(address=1, code=0, data=b"\x00\x10"), reason="position 4096 is outside 0..4095"),
    ]


def test_good_frame_without_a_reply_class_comes_back_bare() -> None:
    unknown_code = bytes.fromhex("FF FF FF 02 36 C8")
    unknown_address = bytes.fromhex("FF FF 20 02 01 DC")
    assert ReplyReader().feed(unknown_code + unknown_address) == [
        Frame(address=0xFF, code=54),
        Frame(address=0x20, code=1),
    ]


def test_servo_status_with_an_error_byte_is_a_servo_error() -> None:
    assert ReplyReader().feed(SERVO_1_ERROR) == [ServoError(servo=1, error=0x20, data=b"\x00\x08")]


@pytest.mark.parametrize(
    ("raw", "reply"),
    [
        ("FF FF FF 04 02 E8 1C F6", Battery(millivolts=7400)),
        ("FF FF FF 05 01 01 02 03 F4", FirmwareVersion(esp32=Version(1, 2, 3), at32=None)),
        ("FF FF FF 08 01 01 02 03 02 00 07 E8", FirmwareVersion(esp32=Version(1, 2, 3), at32=Version(2, 0, 7))),
        ("FF FF FF 05 3A 01 05 08 B3", ServoOffset(servo=1, offset=-5)),
        ("FF FF FF 05 3A 02 F6 FF CA", ServoOffset(servo=2, offset=-10)),
        (
            "FF FF FF 1A 0B C8 00 00 00 C8 00 7D 00 FB FF 0A 00 00 08 00 08 00 08 00 08 00 08 00 08 9A",
            Pose(x=200, y=0, z=200, pitch=12.5, roll=-5, claw=10, positions=(2048, 2048, 2048, 2048, 2048, 2048)),
        ),
    ],
)
def test_arm_reply_parses(raw: str, reply: Reply) -> None:
    assert ReplyReader().feed(bytes.fromhex(raw)) == [reply]


def test_text_follows_the_app_filter() -> None:
    reader = ReplyReader()
    assert reader.feed(b"ZZ Z\r\n\x07temp \xe2\x9c\x93 ok\xc3\r\n \t \r\n") == [TextLine("temp ✓ ok")]


def test_text_without_lf_comes_out_every_256_bytes() -> None:
    reader = ReplyReader()
    assert reader.feed(b"a" * 300) == [TextLine("a" * 256)]
    assert reader.feed(b"\n") == [TextLine("a" * 44)]


def test_feed_that_raises_keeps_the_chunk_for_a_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_parse(frame: Frame) -> Battery:
        raise RuntimeError("parser bug")

    reader = ReplyReader()
    assert reader.feed(b"boot") == []
    chunk = b" ok\n" + BATTERY_7400 + SERVO_1_AT_2048[:3]
    monkeypatch.setattr(Battery, "parse", broken_parse)
    with pytest.raises(RuntimeError, match="parser bug"):
        reader.feed(chunk)
    monkeypatch.undo()
    assert reader.feed(chunk) == [TextLine("boot ok"), Battery(millivolts=7400)]
    assert reader.feed(SERVO_1_AT_2048[3:]) == [ServoPosition(servo=1, position=2048)]
