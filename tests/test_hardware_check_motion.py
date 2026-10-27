"""The motion hardware check, run whole against a `FakeArm` whose servos travel at their speed. No real port is
opened."""

from pathlib import Path

import pytest
from hardware_check_motion import MotionGuard, Timing, run_check

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.protocol import (
    ARM_ADDRESS,
    Command,
    FactoryReset,
    MoveServo,
    PerServo,
    ReadPose,
    decode_command,
    encode,
)

MEASURED: PerServo[int] = (2029, 2078, 2032, 2113, 2047, 2048)
"""The counts the real arm reported on 2026-10-26."""
HALF = Timing(listen_s=0.3, settle_s=0.5, turn_s=1.0, pause_s=0.5, slow_s=2.0, stop_after_s=0.5)
"""Half the real times, which keeps every chunk's speed under the guard's 200."""


def move(servo: int, position: int, *, speed: int = 100, acceleration: int = 20) -> MoveServo:
    return MoveServo(servo=servo, acceleration=acceleration, position=position, speed=speed)


class NoServoBus(FakeArm):
    """Takes servo bus frames in but never passes them to a servo, so no servo moves."""

    def write(self, data: bytes) -> None:
        if data[2] == ARM_ADDRESS:
            super().write(data)
        else:
            self.received.append(decode_command(data))


def travelling[A: FakeArm](arm: A, elbow_sag: int = 17) -> A:
    arm.positions = list(MEASURED)
    arm.sag[2] = elbow_sag
    return arm


def run(arm: FakeArm, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> str:
    run_check(arm, tmp_path / "motion.txt", HALF)
    return capsys.readouterr().out


def summary(printed: str) -> list[str]:
    lines = printed.splitlines()
    start = lines.index("Summary") + 1
    return lines[start : lines.index("", start)]


def sent(arm: FakeArm) -> list[tuple[int, int]]:
    return [(command.servo, command.position) for command in arm.received if isinstance(command, MoveServo)]


HOLD = [(1, 2029), (2, 2078), (3, 2032), (4, 2113), (5, 2047), (6, 2048)]


def test_every_answer_is_yes_on_an_arm_whose_elbow_sags_17_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = travelling(FakeArm(pose_interval_s=0.05, speed_scale=1.0))
    printed = run(arm, tmp_path, capsys)
    for line in [
        "  Sent servo 1 to 2079 at speed 150, 2129 at speed 150, 2179 at speed 150.\n",
        "  The base came closest to its target 2179 at 2179.\n",
        "  Sent servo 1 to 2129 at speed 150, 2079 at speed 150, 2029 at speed 150.\n",
        "  The base ended at 2029. Its start was 2029.\n",
        "  Sent servo 1 to 2079 at speed 75, 2079 at speed 100.\n",
        "  The move stopped and sent a hold.\n",
        "  The base stopped at 2079.\n",
        "  The furthest the base read from 2079 since is +0.\n",
        "  Furthest       150     0     0     0     0     0\n",
    ]:
        assert line in printed
    assert summary(printed) == [
        "  Did the hold keep the arm still? yes",
        "  Did the turn go out in chunks? yes",
        "  Did the base reach its target? yes",
        "  Did the base return to its start? yes",
        "  Did stop end the slow turn partway? yes",
        "  Did the base stay still after the stop? yes",
        "  Did the other servos stay still? yes",
    ]
    assert sent(arm) == [
        *HOLD,
        (1, 2079),
        (1, 2129),
        (1, 2179),
        (1, 2129),
        (1, 2079),
        (1, 2029),
        (1, 2079),
        *[(1, 2079), *HOLD[1:]],
        (1, 2029),
    ]
    assert (tmp_path / "motion.txt").read_text().count(" tx ") == len(arm.received)


def test_writes_that_never_reach_a_servo_are_stopped_by_the_guard_after_the_safety_layer_allows_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = travelling(NoServoBus(pose_interval_s=0.05), elbow_sag=0)
    printed = run(arm, tmp_path, capsys)
    assert (
        "This check's own guard stopped a write the safety layer allowed, refusing to send "
        "MoveServo(servo=1, acceleration=20, position=2129, speed=150), which this check never sends. Stopped.\n"
    ) in printed
    assert summary(printed)[1:] == [
        "  Did the turn go out in chunks? not run (the check stopped before it)",
        "  Did the base reach its target? not run (the check stopped before it)",
        "  Did the base return to its start? not run (the check stopped before it)",
        "  Did stop end the slow turn partway? not run (the check stopped before it)",
        "  Did the base stay still after the stop? not run (the check stopped before it)",
        "  Did the other servos stay still? not run (the check stopped before it)",
    ]
    assert sent(arm) == [*HOLD, (1, 2079)]


def test_a_servo_that_settles_more_than_30_on_the_hold_stops_the_check_before_any_turn(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arm = travelling(FakeArm(pose_interval_s=0.05, speed_scale=1.0), elbow_sag=31)
    printed = run(arm, tmp_path, capsys)
    assert summary(printed)[:2] == [
        "  Did the hold keep the arm still? no (on the hold, servo 3 moved -31)",
        "  Did the turn go out in chunks? not run (the check stopped before it)",
    ]
    assert sent(arm) == HOLD


@pytest.mark.parametrize(
    ("base_now", "command", "passes"),
    [
        (2179, move(1, 2189), True),
        (2179, move(1, 2190), False),
        (2029, move(1, 2119), True),
        (2029, move(1, 2120), False),
        (2029, move(2, 2111), True),
        (2029, move(2, 2112), False),
        (2029, move(1, 2049, speed=200), True),
        (2029, move(1, 2049, speed=201), False),
        (2029, move(1, 2049, acceleration=51), False),
        (2029, FactoryReset(), False),
        (2029, ReadPose(), True),
    ],
    ids=[
        "base 160 from start",
        "base 161 from start",
        "step of 90",
        "step of 91",
        "shoulder 33 from start",
        "shoulder 34 from start",
        "speed 200",
        "speed 201",
        "acceleration 51",
        "factory reset",
        "a read",
    ],
)
def test_the_guard_passes_only_reads_and_small_moves_inside_its_box(
    base_now: int, command: Command, passes: bool
) -> None:
    arm = FakeArm(pose_interval_s=0.05)
    arm.positions = [base_now, 2078, 2032, 2113, 2047, 2048]
    guard = MotionGuard(arm)
    guard.start = MEASURED
    guard.read()
    if passes:
        guard.write(encode(command))
        assert arm.received == [command]
    else:
        with pytest.raises(PermissionError) as raised:
            guard.write(encode(command))
        assert (str(raised.value), arm.received) == (f"refusing to send {command}, which this check never sends", [])


def test_the_guard_passes_no_move_before_it_knows_the_start() -> None:
    arm = FakeArm(pose_interval_s=0.05)
    guard = MotionGuard(arm)
    guard.read()
    with pytest.raises(PermissionError):
        guard.write(encode(move(1, 2048)))
    guard.start = (2048, 2048, 2048, 2048, 2048, 2048)
    guard.write(encode(move(1, 2048)))
    assert arm.received == [move(1, 2048)]
