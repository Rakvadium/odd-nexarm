"""The read-only hardware check, run whole against `FakeArm`. No real port is opened."""

import re
import sys
import time
from pathlib import Path

import hardware_check_read
import pytest
from hardware_check_read import ASK_TIMEOUT_S, ReadOnlyTransport, run_check

from odd_nexarm.client import ArmClient
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.protocol import (
    ARM_ADDRESS,
    Beep,
    Command,
    FactoryReset,
    ReadBattery,
    ReadFirmwareVersion,
    ReadKinematics,
    ReadPose,
    ReadServoPosition,
    SetTorque,
    decode_command,
    encode,
)

BOOT_TEXT = b"rst:0x1 (POWERON_RESET)\r\nready\n"
BAD_FRAME = bytes.fromhex("FF FF FF 04 02 E8 1C 00")
"""A battery reply with its checksum byte zeroed."""


def reply_to(command: Command) -> bytes:
    arm = FakeArm(pose_interval_s=None)
    arm.write(encode(command))
    return arm.read()


POSE_FRAME = reply_to(ReadPose())


class Chatty(FakeArm):
    """Sends `ahead` and `behind` in the same read as its reply to `command`, before and after it."""

    def __init__(self, command: Command, *, ahead: bytes = b"", behind: bytes = b"") -> None:
        super().__init__(pose_interval_s=None)
        self._command = command
        self._ahead = ahead
        self._behind = behind

    def write(self, data: bytes) -> None:
        chatty = decode_command(data) == self._command
        if chatty:
            self.emit(self._ahead)
        super().write(data)
        if chatty:
            self.emit(self._behind)


class Slow(FakeArm):
    """Holds back its reply to `command` until just after the check's ask for it has given up."""

    def __init__(self, command: Command) -> None:
        super().__init__(pose_interval_s=None)
        self._command = command
        self._held = b""
        self._release_at = 0.0

    def write(self, data: bytes) -> None:
        super().write(data)
        if decode_command(data) == self._command:
            self._held = super().read()
            self._release_at = time.monotonic() + ASK_TIMEOUT_S + 0.02

    def read(self) -> bytes:
        if self._held and time.monotonic() >= self._release_at:
            self.emit(self._held)
            self._held = b""
        return super().read()


class NoServoBus(FakeArm):
    """An arm that drops servo bus frames, as it would if the ESP32 does not pass them on (open question 4).

    It prints a made-up complaint for each one, so the check has something unmatched to report.
    """

    def write(self, data: bytes) -> None:
        if data[2] == ARM_ADDRESS:
            super().write(data)
        else:
            self.emit(b"no servo bus\n")


def lines_without_times(log: Path) -> list[str]:
    return [line.split(" ms  ")[1] for line in log.read_text(encoding="utf-8").splitlines()]


def summary(arm: FakeArm, tmp_path: Path, capsys: pytest.CaptureFixture[str], listen_s: float = 0.05) -> list[str]:
    """Run the check against `arm` and return the summary lines it printed."""
    run_check(arm, tmp_path / "check.txt", listen_s)
    lines = capsys.readouterr().out.splitlines()
    start = lines.index("Summary") + 1
    return lines[start : lines.index("", start)]


def test_check_reports_boot_text_as_a_reset_and_logs_every_byte(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.offsets = [18, 0, -27, 7, -16, -35]
    arm.emit(BOOT_TEXT)
    log = tmp_path / "logs" / "check.txt"
    run_check(arm, log, listen_s=0.05)
    assert (
        capsys.readouterr().out
        == f"""\
Listening for 0.05 s before sending anything.
  text: rst:0x1 (POWERON_RESET)
  text: ready
  2 text lines, 2 items in all.

Asking, one at a time.
  ReadFirmwareVersion(): FirmwareVersion(esp32=Version(major=1, minor=2, patch=3), at32=Version(major=4, minor=5, patch=6))
  ReadBattery(): Battery(millivolts=7400)
  ReadJointPositions(): JointPositions(positions=(2048, 2048, 2048, 2048, 2048, 2048), angles=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0))
  ReadPose(): Pose(x=200, y=0, z=200, pitch=0.0, roll=0, claw=0, positions=(2048, 2048, 2048, 2048, 2048, 2048))
  ReadServoPosition(servo=1): ServoPosition(servo=1, position=2048)
  ReadServoOffset(servo=1): ServoOffset(servo=1, offset=18)
  ReadServoOffset(servo=2): ServoOffset(servo=2, offset=0)
  ReadServoOffset(servo=3): ServoOffset(servo=3, offset=-27)
  ReadServoOffset(servo=4): ServoOffset(servo=4, offset=7)
  ReadServoOffset(servo=5): ServoOffset(servo=5, offset=-16)
  ReadServoOffset(servo=6): ServoOffset(servo=6, offset=-35)
Unmatched while asking: 0

Listening for 0.05 s more, sending nothing.
  0 items arrived unrequested.

Joint counts: 2048 2048 2048 2048 2048 2048
Zero offsets: 18 0 -27 7 -16 -35

Summary
  1. Did opening the port reset the board? yes
  3. Does the arm send pose frames on its own? no
  4. Does the arm pass servo frames to the servo and the reply back? yes
  5. Do the arm's replies carry a correct checksum? yes

Saved every byte sent and received to {log}
"""
    )
    assert lines_without_times(log) == [
        "rx  72 73 74 3A 30 78 31 20 28 50 4F 57 45 52 4F 4E 5F 52 45 53 45 54 29 0D 0A 72 65 61 64 79 0A",
        "tx  FF FF FF 02 01 FD",
        "rx  FF FF FF 08 01 01 02 03 04 05 06 E2",
        "tx  FF FF FF 02 02 FC",
        "rx  FF FF FF 04 02 E8 1C F6",
        "tx  FF FF FF 02 41 BD",
        "rx  FF FF FF 1A 41 00 08 00 00 00 08 00 00 00 08 00 00 00 08 00 00 00 08 00 00 00 08 00 00 75",
        "tx  FF FF FF 02 0B F3",
        "rx  FF FF FF 1A 0B C8 00 00 00 C8 00 00 00 00 00 00 00 00 08 00 08 00 08 00 08 00 08 00 08 1B",
        "tx  FF FF 01 04 02 38 02 BE",
        "rx  FF FF 01 04 00 00 08 F2",
        "tx  FF FF FF 03 3A 01 C2",
        "rx  FF FF FF 05 3A 01 12 00 AE",
        "tx  FF FF FF 03 3A 02 C1",
        "rx  FF FF FF 05 3A 02 00 00 BF",
        "tx  FF FF FF 03 3A 03 C0",
        "rx  FF FF FF 05 3A 03 E5 FF DA",
        "tx  FF FF FF 03 3A 04 BF",
        "rx  FF FF FF 05 3A 04 07 00 B6",
        "tx  FF FF FF 03 3A 05 BE",
        "rx  FF FF FF 05 3A 05 F0 FF CD",
        "tx  FF FF FF 03 3A 06 BD",
        "rx  FF FF FF 05 3A 06 DD FF DF",
    ]


def test_check_reports_a_quiet_open_and_a_servo_read_that_times_out(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = NoServoBus(pose_interval_s=None)
    arm.positions = [2048, 2088, 1198, 1238, 2048, 2048]
    log = tmp_path / "check.txt"
    run_check(arm, log, listen_s=0.05)
    assert (
        capsys.readouterr().out
        == f"""\
Listening for 0.05 s before sending anything.
  0 text lines, 0 items in all.

Asking, one at a time.
  ReadFirmwareVersion(): FirmwareVersion(esp32=Version(major=1, minor=2, patch=3), at32=Version(major=4, minor=5, patch=6))
  ReadBattery(): Battery(millivolts=7400)
  ReadJointPositions(): JointPositions(positions=(2048, 2088, 1198, 1238, 2048, 2048), angles=(0.0, 3.5, -74.7, -71.2, 0.0, 0.0))
  ReadPose(): Pose(x=200, y=0, z=200, pitch=0.0, roll=0, claw=0, positions=(2048, 2088, 1198, 1238, 2048, 2048))
  ReadServoPosition(servo=1): no reply within 0.5 s
  ReadServoOffset(servo=1): ServoOffset(servo=1, offset=0)
  ReadServoOffset(servo=2): ServoOffset(servo=2, offset=0)
  ReadServoOffset(servo=3): ServoOffset(servo=3, offset=0)
  ReadServoOffset(servo=4): ServoOffset(servo=4, offset=0)
  ReadServoOffset(servo=5): ServoOffset(servo=5, offset=0)
  ReadServoOffset(servo=6): ServoOffset(servo=6, offset=0)
Unmatched while asking: 1
  1 TextLine
  text: no servo bus

Listening for 0.05 s more, sending nothing.
  0 items arrived unrequested.

Joint counts: 2048 2088 1198 1238 2048 2048
Zero offsets: 0 0 0 0 0 0

Summary
  1. Did opening the port reset the board? no
  3. Does the arm send pose frames on its own? no
  4. Does the arm pass servo frames to the servo and the reply back? no
  5. Do the arm's replies carry a correct checksum? yes

Saved every byte sent and received to {log}
"""
    )
    assert lines_without_times(log)[7:11] == [
        "rx  FF FF FF 1A 0B C8 00 00 00 C8 00 00 00 00 00 00 00 00 08 28 08 AE 04 D6 04 00 08 00 08 77",
        "tx  FF FF 01 04 02 38 02 BE",
        "rx  6E 6F 20 73 65 72 76 6F 20 62 75 73 0A",
        "tx  FF FF FF 03 3A 01 C2",
    ]


@pytest.mark.parametrize(
    "command",
    [
        SetTorque(on=False),
        FactoryReset(),
        Beep(on_ms=100, off_ms=100, count=2, frequency_hz=2000),
        ReadKinematics(),
    ],
)
def test_read_only_transport_refuses_every_command_but_the_checks_reads(command: Command) -> None:
    arm = FakeArm(pose_interval_s=None)
    client = ArmClient(ReadOnlyTransport(arm))
    with pytest.raises(PermissionError) as raised:
        client.send(command)
    client.send(ReadBattery())
    assert str(raised.value) == f"refusing to send {command}, which is not one of this check's read commands"
    assert arm.received == [ReadBattery()]


def open_fake_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: str) -> tuple[list[str], list[FakeArm]]:
    """Make `main` take `answer` at the prompt and get a `FakeArm` where it would open a serial port."""
    ports: list[str] = []
    arms: list[FakeArm] = []

    def fake_serial(port: str) -> FakeArm:
        ports.append(port)
        arms.append(FakeArm(pose_interval_s=None))
        return arms[-1]

    monkeypatch.setattr(hardware_check_read, "SerialTransport", fake_serial)
    monkeypatch.setattr(hardware_check_read, "LOG_DIR", tmp_path)
    monkeypatch.setattr(hardware_check_read, "LISTEN_S", 0.01)
    monkeypatch.setattr(sys, "argv", ["hardware_check_read.py", "--port", "COM3"])

    def typed(prompt: str) -> str:
        print(prompt)
        return answer

    monkeypatch.setattr("builtins.input", typed)
    return ports, arms


@pytest.mark.parametrize("answer", ["no", "y", "YES", ""])
def test_main_opens_no_port_unless_the_operator_types_yes(
    answer: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ports, _ = open_fake_port(monkeypatch, tmp_path, answer)
    hardware_check_read.main()
    assert capsys.readouterr().out.splitlines()[-1] == "Stopped. The port was not opened."
    assert (ports, list(tmp_path.iterdir())) == ([], [])


def test_main_after_yes_checks_the_named_port_and_closes_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    ports, arms = open_fake_port(monkeypatch, tmp_path, "yes")
    hardware_check_read.main()
    [log] = tmp_path.iterdir()
    assert ports == ["COM3"]
    assert arms[0].closed is True
    assert re.fullmatch(r"hardware-check-read-\d{8}-\d{6}\.txt", log.name)
    assert lines_without_times(log)[0] == "tx  FF FF FF 02 01 FD"


def test_a_pose_queued_before_the_check_was_sent_unasked(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(POSE_FRAME)
    assert summary(arm, tmp_path, capsys)[1] == "  3. Does the arm send pose frames on its own? yes"


@pytest.mark.parametrize(
    ("before", "answer"),
    [
        (POSE_FRAME * 2, "no"),
        (POSE_FRAME + BOOT_TEXT, "yes"),
        (POSE_FRAME + BAD_FRAME, "unclear (items arrived before anything was sent, but none was text or a pose)"),
    ],
    ids=["poses", "pose and text", "pose and bad frame"],
)
def test_poses_alone_before_sending_mean_the_board_was_already_running(
    before: bytes, answer: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(before)
    assert summary(arm, tmp_path, capsys)[0] == f"  1. Did opening the port reset the board? {answer}"


def test_a_pose_in_the_same_read_as_the_battery_reply_was_sent_unasked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = Chatty(ReadBattery(), behind=POSE_FRAME)
    assert summary(arm, tmp_path, capsys)[1] == "  3. Does the arm send pose frames on its own? yes"


def test_a_pose_reply_held_past_the_timeout_may_be_a_late_reply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = Slow(ReadPose())
    assert summary(arm, tmp_path, capsys, listen_s=0.2)[1] == (
        "  3. Does the arm send pose frames on its own? unclear "
        "(the only pose came after ReadPose timed out, so it may be a late reply)"
    )


def test_a_servo_status_after_the_ask_timed_out_still_shows_the_frames_pass_through(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = Slow(ReadServoPosition(servo=1))
    assert summary(arm, tmp_path, capsys, listen_s=0.2)[2] == (
        "  4. Does the arm pass servo frames to the servo and the reply back? yes"
    )


def test_a_bad_frame_ahead_of_over_a_hundred_text_lines_still_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = Chatty(ReadFirmwareVersion(), ahead=BAD_FRAME + b"chatter\n" * 101)
    assert summary(arm, tmp_path, capsys)[3] == (
        "  5. Do the arm's replies carry a correct checksum? unclear "
        "(some frames had a bad checksum and others a good one)"
    )


def test_a_bad_frame_before_anything_was_sent_still_counts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arm = FakeArm(pose_interval_s=None)
    arm.emit(BAD_FRAME)
    assert summary(arm, tmp_path, capsys)[3] == (
        "  5. Do the arm's replies carry a correct checksum? unclear "
        "(some frames had a bad checksum and others a good one)"
    )
