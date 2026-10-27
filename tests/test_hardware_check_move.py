"""The hold and first-move hardware check, run whole against a streaming `FakeArm`. No real port is opened."""

import re
import sys
from pathlib import Path

import hardware_check_move
import pytest
from hardware_check_move import MoveGuard, run_check

from odd_nexarm import safety
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.protocol import (
    ARM_ADDRESS,
    Command,
    FactoryReset,
    MoveServo,
    ReadBattery,
    SetTorque,
    decode_command,
    encode,
)
from odd_nexarm.safety import Limits, SafeArm

MEASURED = [2029, 2078, 2032, 2113, 2047, 2048]
"""The counts the real arm reported on 2026-10-26."""


def move(servo: int, position: int, *, speed: int = 100, acceleration: int = 20) -> MoveServo:
    return MoveServo(servo=servo, acceleration=acceleration, position=position, speed=speed)


HOLD = [move(1, 2029), move(2, 2078), move(3, 2032), move(4, 2113), move(5, 2047), move(6, 2048)]


class NoServoBus(FakeArm):
    """Takes servo bus frames in but never passes them to a servo, so no servo moves."""

    def write(self, data: bytes) -> None:
        if data[2] == ARM_ADDRESS:
            super().write(data)
        else:
            self.received.append(decode_command(data))


class Bumped(FakeArm):
    """Someone pushes servo 5 80 counts while the operator reads the stage 2 prompt. Then the operator types yes."""

    def answer(self, prompt: str) -> str:
        print(prompt + "yes")
        self.positions[4] += 80
        return "yes"


class Swinging(FakeArm):
    """Servo 1 reads 100 counts off in the first two poses after servo 5's nudge arrives, then reads true again."""

    swings_left = 0

    def write(self, data: bytes) -> None:
        super().write(data)
        if self.received[-1] == move(5, 2067):
            self.swings_left = 2

    def _send_pose(self) -> None:
        if not self.swings_left:
            return super()._send_pose()
        self.swings_left -= 1
        self.positions[0] += 100
        super()._send_pose()
        self.positions[0] -= 100


class OneGoalBehind(FakeArm):
    """Servo 5 goes to each goal only when its next goal arrives, so the nudge shows only after the return is sent."""

    goal = MEASURED[4]

    def write(self, data: bytes) -> None:
        super().write(data)
        command = self.received[-1]
        if isinstance(command, MoveServo) and command.servo == 5:
            self.goal, self.positions[4] = self.positions[4], self.goal


def streaming[A: FakeArm](arm: A) -> A:
    arm.positions = list(MEASURED)
    return arm


def elbow_sags(sag: int) -> FakeArm:
    """A streaming arm whose elbow, servo 3, settles `sag` counts below every goal. The real one settled 16 to 18."""
    arm = streaming(FakeArm(pose_interval_s=0.05))
    arm.sag[2] = sag
    return arm


def run(arm: FakeArm, tmp_path: Path, capsys: pytest.CaptureFixture[str], answer: str = "yes") -> str:
    """Run the check against `arm` with short waits, answering `answer` at the stage 2 prompt, and return what it
    printed. Fails if it prompts when `answer` is empty."""

    def typed(prompt: str) -> str:
        assert answer, "the check asked for stage 2"
        print(prompt + answer)
        return answer

    run_check(arm, tmp_path / "move.txt", typed, listen_s=0.2, settle_s=0.2)
    return capsys.readouterr().out


def summary(printed: str) -> list[str]:
    lines = printed.splitlines()
    start = lines.index("Summary") + 1
    return lines[start : lines.index("", start)]


STAGE_1 = """\
Stage 1. Hold.
Listening 0.2 s before sending anything.
  Servo            1     2     3     4     5     6
  Start         2029  2078  2032  2113  2047  2048
Sending a hold, every servo to its start count at speed 100 and acceleration 20.
Listening 0.2 s.
  After hold 1  2029  2078  2015  2113  2047  2048
  Drift            0     0   -17     0     0     0
A servo may settle up to 30 counts on the first hold. A loaded joint rests short
of its goal, and that gap is what holds its weight.
Sending the hold again. Each servo should stay where the first hold left it.
Listening 0.2 s.
  After hold 2  2029  2078  2015  2113  2047  2048
  Drift            0     0     0     0     0     0
Trying three commands the safety layer must refuse.
  Refused MoveServo(servo=5, acceleration=20, position=2547, speed=100), because servo 5 target 2547 is 500 counts \
from its current 2047, over the step limit of 100.
  Refused FactoryReset(), because FactoryReset has safety class persistent, and the safety layer never sends one.
  Refused SetTorque(on=False), because torque off lets the arm fall.
  Nothing was written for them.
Stage 1 passed.

Stage 2 first reads the arm again, and stops without sending anything if a servo moved more than 3 counts
since the second hold. Then it moves servo 5, the wrist roll, 20 counts from where it reads, which is 2047 to 2067
if nothing moved, at speed 100 and acceleration 20. That twists the gripper about 2 degrees. It waits 0.2 s,
then moves servo 5 back to 2047 the same way and waits 0.2 s more. No other servo gets a command.

Type yes to go on: yes
"""


def test_both_stages_pass_on_an_arm_whose_elbow_sags_17_counts_as_the_real_one_did(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = elbow_sags(17)
    assert run(arm, tmp_path, capsys) == (
        STAGE_1
        + f"""\
Stage 2. Tiny move.
Listening 0.2 s for a fresh pose.
  Before move   2029  2078  2015  2113  2047  2048
Moving servo 5 to 2067.
Listening 0.2 s.
  Servo 5 came closest to its target 2067 at 2067.
Moving servo 5 back to 2047.
Listening 0.2 s.
  Servo 5 ended at 2047. Its start was 2047.
The furthest each servo read from its count before the move in any pose while servo 5 moved:
  Servo            1     2     3     4     5     6
  Furthest         0     0     0     0    20     0
Stage 2 passed.

Summary
  Did the hold keep the arm still? yes
  Did servo writes reach the servo? yes
  Did the other servos stay still? yes
  Did servo 5 return to its start? yes

Saved every byte sent and received to {tmp_path / "move.txt"}
"""
    )
    assert arm.received == [*HOLD, *HOLD, move(5, 2067), move(5, 2047)]
    assert [line.split(" ms  ")[1] for line in (tmp_path / "move.txt").read_text().splitlines() if " tx " in line] == [
        "tx  FF FF 01 0A 03 29 14 ED 07 00 00 64 00 5C",
        "tx  FF FF 02 0A 03 29 14 1E 08 00 00 64 00 29",
        "tx  FF FF 03 0A 03 29 14 F0 07 00 00 64 00 57",
        "tx  FF FF 04 0A 03 29 14 41 08 00 00 64 00 04",
        "tx  FF FF 05 0A 03 29 14 FF 07 00 00 64 00 46",
        "tx  FF FF 06 0A 03 29 14 00 08 00 00 64 00 43",
        "tx  FF FF 01 0A 03 29 14 ED 07 00 00 64 00 5C",
        "tx  FF FF 02 0A 03 29 14 1E 08 00 00 64 00 29",
        "tx  FF FF 03 0A 03 29 14 F0 07 00 00 64 00 57",
        "tx  FF FF 04 0A 03 29 14 41 08 00 00 64 00 04",
        "tx  FF FF 05 0A 03 29 14 FF 07 00 00 64 00 46",
        "tx  FF FF 06 0A 03 29 14 00 08 00 00 64 00 43",
        "tx  FF FF 05 0A 03 29 14 13 08 00 00 64 00 31",
        "tx  FF FF 05 0A 03 29 14 FF 07 00 00 64 00 46",
    ]


def test_writes_that_never_reach_a_servo_fail_stage_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arm = streaming(NoServoBus(pose_interval_s=0.05))
    printed = run(arm, tmp_path, capsys)
    assert "  Servo 5 came closest to its target 2067 at 2047.\n" in printed
    assert "  Furthest         0     0     0     0     0     0\nStage 2 did not pass.\n" in printed
    assert summary(printed) == [
        "  Did the hold keep the arm still? yes",
        "  Did servo writes reach the servo? no (servo 5 came no closer to its target 2067 than 2047)",
        "  Did the other servos stay still? yes",
        "  Did servo 5 return to its start? not shown (servo 5 never left its start)",
    ]
    assert arm.received == [*HOLD, *HOLD, move(5, 2067), move(5, 2047)]


def test_a_servo_that_moves_during_the_prompt_stops_stage_2_before_it_sends(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = streaming(Bumped(pose_interval_s=0.05))
    run_check(arm, tmp_path / "move.txt", arm.answer, listen_s=0.2, settle_s=0.2)
    printed = capsys.readouterr().out
    assert (
        "Type yes to go on: yes\n"
        "Stage 2. Tiny move.\n"
        "Listening 0.2 s for a fresh pose.\n"
        "  Before move   2029  2078  2032  2113  2127  2048\n"
        "Stopped, because since the hold servo 5 moved +80. Nothing more was sent.\n"
    ) in printed
    assert summary(printed)[1:] == [
        "  Did servo writes reach the servo? not run (servo 5 moved +80 after the hold)",
        "  Did the other servos stay still? not run (servo 5 moved +80 after the hold)",
        "  Did servo 5 return to its start? not run (servo 5 moved +80 after the hold)",
    ]
    assert arm.received == [*HOLD, *HOLD]


def test_a_servo_that_swings_and_comes_back_mid_move_fails_stage_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = streaming(Swinging(pose_interval_s=0.05))
    printed = run(arm, tmp_path, capsys)
    assert "  Furthest       100     0     0     0    20     0\nStage 2 did not pass.\n" in printed
    assert summary(printed)[1:] == [
        "  Did servo writes reach the servo? yes",
        "  Did the other servos stay still? no (servo 1 moved +100)",
        "  Did servo 5 return to its start? yes",
    ]
    assert arm.received == [*HOLD, *HOLD, move(5, 2067), move(5, 2047)]


def test_a_nudge_that_shows_only_after_the_return_is_sent_counts_as_leaving(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = streaming(OneGoalBehind(pose_interval_s=0.05))
    printed = run(arm, tmp_path, capsys)
    assert "  Servo 5 came closest to its target 2067 at 2047.\n" in printed
    assert "  Servo 5 ended at 2067. Its start was 2047.\n" in printed
    assert summary(printed)[1:] == [
        "  Did servo writes reach the servo? no (servo 5 came no closer to its target 2067 than 2047)",
        "  Did the other servos stay still? yes",
        "  Did servo 5 return to its start? no (servo 5 ended at 2067, its start was 2047)",
    ]


def test_a_first_hold_sag_of_30_counts_passes_stage_1(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arm = elbow_sags(30)
    printed = run(arm, tmp_path, capsys, answer="y")
    assert (
        "  After hold 2  2029  2078  2002  2113  2047  2048\n  Drift            0     0     0     0     0     0\n"
        in (printed)
    )
    assert summary(printed)[0] == "  Did the hold keep the arm still? yes"
    assert arm.received == [*HOLD, *HOLD]


def test_a_first_hold_sag_over_30_counts_stops_before_the_second_hold(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = elbow_sags(31)
    printed = run(arm, tmp_path, capsys, answer="")
    assert (
        "  After hold 1  2029  2078  2001  2113  2047  2048\n  Drift            0     0   -31     0     0     0\n"
        in (printed)
    )
    assert "Stage 1 did not pass, so stage 2 does not run.\n" in printed
    assert summary(printed) == [
        "  Did the hold keep the arm still? no (on the first hold, servo 3 moved -31)",
        "  Did servo writes reach the servo? not run (stage 1 did not pass)",
        "  Did the other servos stay still? not run (stage 1 did not pass)",
        "  Did servo 5 return to its start? not run (stage 1 did not pass)",
    ]
    assert arm.received == HOLD


def test_a_hold_to_the_reported_count_lets_a_sagging_elbow_drop_again_and_fails_stage_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(safety, "HOLD_SETTLED_COUNTS", 0)
    arm = elbow_sags(17)
    printed = run(arm, tmp_path, capsys, answer="")
    assert (
        "  After hold 2  2029  2078  1998  2113  2047  2048\n  Drift            0     0   -17     0     0     0\n"
        in (printed)
    )
    assert summary(printed)[0] == "  Did the hold keep the arm still? no (on the second hold, servo 3 moved -17)"
    assert arm.received == [*HOLD, *HOLD[:2], move(3, 2015), *HOLD[3:]]


def test_any_answer_but_yes_stops_before_stage_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arm = streaming(FakeArm(pose_interval_s=0.05))
    printed = run(arm, tmp_path, capsys, answer="y")
    assert "Type yes to go on: y\nStopped before stage 2. Nothing more was sent.\n" in printed
    assert summary(printed)[1] == "  Did servo writes reach the servo? not run (you stopped before stage 2)"
    assert arm.received == [*HOLD, *HOLD]


def test_an_arm_that_sends_no_pose_gets_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    arm = FakeArm(pose_interval_s=None)
    assert run(arm, tmp_path, capsys, answer="") == (
        "Stage 1. Hold.\n"
        "Listening 0.2 s before sending anything.\n"
        "No pose arrived in 0.2 s, so the check cannot see where the arm is. Stopped. Nothing more was sent.\n"
        f"\nSaved every byte sent and received to {tmp_path / 'move.txt'}\n"
    )
    assert arm.received == []


def guarded(servo_5_reads: int) -> tuple[FakeArm, MoveGuard]:
    """A guard whose start is `MEASURED`, after it has read one pose in which servo 5 reads `servo_5_reads`."""
    arm = streaming(FakeArm(pose_interval_s=60))
    arm.positions[4] = servo_5_reads
    guard = MoveGuard(arm)
    guard.start = (2029, 2078, 2032, 2113, 2047, 2048)
    guard.read()
    return arm, guard


@pytest.mark.parametrize(
    ("servo_5_reads", "command", "allowed"),
    [
        (2047, ReadBattery(), True),
        (2047, move(5, 2070, speed=200, acceleration=50), True),
        (2047, move(5, 2022), True),
        (2047, move(5, 2073), False),
        (2047, move(5, 2021), False),
        (2067, move(5, 2072), True),
        (2067, move(5, 2073), False),
        (2047, move(1, 2029, speed=201), False),
        (2047, move(1, 2029, acceleration=51), False),
        (2047, FactoryReset(), False),
        (2047, SetTorque(on=True), False),
    ],
)
def test_the_guard_passes_reads_and_small_slow_moves_near_the_start(
    servo_5_reads: int, command: Command, allowed: bool
) -> None:
    arm, guard = guarded(servo_5_reads)
    try:
        guard.write(encode(command))
    except PermissionError as error:
        assert str(error) == f"refusing to send {command}, which this check never sends"
    assert arm.received == ([command] if allowed else [])


def test_the_guard_refuses_a_move_near_the_start_that_is_more_than_33_counts_from_the_newest_pose() -> None:
    arm, guard = guarded(2015)
    with pytest.raises(PermissionError):
        guard.write(encode(move(5, 2049)))
    guard.write(encode(move(5, 2048)))
    assert arm.received == [move(5, 2048)]


def test_the_guard_passes_no_move_before_the_start_is_known() -> None:
    arm = FakeArm(pose_interval_s=None)
    with pytest.raises(PermissionError):
        MoveGuard(arm).write(encode(move(5, 2047)))
    assert arm.received == []


def test_the_guard_stops_a_large_move_that_a_loose_safety_layer_lets_through() -> None:
    arm = streaming(FakeArm(pose_interval_s=0.05))
    guard = MoveGuard(arm)
    guard.start = (2029, 2078, 2032, 2113, 2047, 2048)
    with pytest.raises(PermissionError):
        SafeArm(guard, Limits(max_step_counts=1000)).send(move(5, 2547))
    assert arm.received == []


def open_fake_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: str) -> list[FakeArm]:
    """Make `main` take `answer` at every prompt and get a streaming `FakeArm` where it would open a serial port."""
    arms: list[FakeArm] = []

    def fake_serial(port: str) -> FakeArm:
        assert port == "COM3"
        arms.append(streaming(FakeArm(pose_interval_s=0.05)))
        return arms[-1]

    monkeypatch.setattr(hardware_check_move, "SerialTransport", fake_serial)
    monkeypatch.setattr(hardware_check_move, "LOG_DIR", tmp_path)
    monkeypatch.setattr(hardware_check_move, "LISTEN_S", 0.2)
    monkeypatch.setattr(hardware_check_move, "SETTLE_S", 0.2)
    monkeypatch.setattr(sys, "argv", ["hardware_check_move.py", "--port", "COM3"])

    def typed(prompt: str) -> str:
        return answer

    monkeypatch.setattr("builtins.input", typed)
    return arms


def test_main_opens_no_port_unless_the_operator_types_yes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arms = open_fake_port(monkeypatch, tmp_path, "no")
    hardware_check_move.main()
    assert capsys.readouterr().out.splitlines()[-1] == "Stopped. The port was not opened."
    assert (arms, list(tmp_path.iterdir())) == ([], [])


def test_main_after_yes_runs_both_stages_and_closes_the_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arms = open_fake_port(monkeypatch, tmp_path, "yes")
    hardware_check_move.main()
    [log] = tmp_path.iterdir()
    assert summary(capsys.readouterr().out)[3] == "  Did servo 5 return to its start? yes"
    assert (arms[0].received[-2:], arms[0].closed) == ([move(5, 2067), move(5, 2047)], True)
    assert re.fullmatch(r"hardware-check-move-\d{8}-\d{6}\.txt", log.name)
