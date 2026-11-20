"""`SafeArm` against a `FakeArm` that streams its pose, as the real arm does."""

import time

import pytest

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.protocol import (
    Battery,
    Command,
    FactoryReset,
    MoveBy,
    MoveServo,
    MoveTo,
    ReadBattery,
    ReadKinematics,
    Safety,
    SetFaceTracking,
    SetServoTorque,
    SetTorque,
    StopActionGroup,
    StopMotors,
    WriteServoBaud,
)
from odd_nexarm.safety import CAUTIOUS_LIMITS, DEFAULT_LIMITS, Limits, Refused, SafeArm

MEASURED = [2029, 2078, 2032, 2113, 2047, 2048]
"""The counts the real arm reported on 2026-10-26."""


def streaming_arm(positions: list[int] = MEASURED) -> FakeArm:
    arm = FakeArm()
    arm.positions = list(positions)
    return arm


def move(servo: int, position: int, *, speed: int = 100, acceleration: int = 20) -> MoveServo:
    return MoveServo(servo=servo, acceleration=acceleration, position=position, speed=speed)


def refused(arm: FakeArm, command: Command, safe: SafeArm | None = None) -> str:
    """Send `command` through `safe`, or a new `SafeArm`, and return the refusal reason, after checking nothing
    was written."""
    with pytest.raises(Refused) as raised:
        (safe or SafeArm(arm)).send(command)
    assert arm.received == []
    return str(raised.value)


def test_an_allowed_move_reaches_the_arm() -> None:
    arm = streaming_arm()
    SafeArm(arm).send(move(5, 2067, speed=400, acceleration=50))
    assert (arm.received, arm.positions) == ([move(5, 2067, speed=400, acceleration=50)], [*MEASURED[:4], 2067, 2048])


def test_a_move_across_the_whole_safe_range_goes_out_in_one_command() -> None:
    arm = streaming_arm([2029, 2078, 2032, 2113, 1024, 2048])
    SafeArm(arm).send(move(5, 3072, speed=1500, acceleration=50))
    assert arm.received == [move(5, 3072, speed=1500, acceleration=50)]


@pytest.mark.parametrize(
    ("start", "outside", "inside"),
    [(1200, 1194, 1195), (2895, 2902, 2901)],
    ids=["low end", "high end"],
)
def test_a_target_outside_the_servos_safe_range_is_refused_at_both_ends(start: int, outside: int, inside: int) -> None:
    arm = streaming_arm([2029, start, 2032, 2113, 2047, 2048])
    safe = SafeArm(arm, CAUTIOUS_LIMITS)
    reason = refused(arm, move(2, outside), safe)
    safe.send(move(2, inside))
    assert reason == f"servo 2 target {outside} is outside its safe range 1195..2901"
    assert arm.received == [move(2, inside)]


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (SetTorque(on=False), "torque off lets the arm fall"),
        (SetServoTorque(servo=6, on=False), "torque off lets the arm fall"),
        (FactoryReset(), "FactoryReset has safety class persistent, and the safety layer never sends one"),
        (
            WriteServoBaud(servo=254, baud_code=0),
            "WriteServoBaud has safety class persistent, and the safety layer never sends one",
        ),
        (SetFaceTracking(on=True), "SetFaceTracking has no safety rule yet"),
        (StopMotors(), "StopMotors has no safety rule yet"),
    ],
)
def test_a_refused_command_writes_nothing(command: Command, reason: str) -> None:
    assert refused(streaming_arm(), command) == reason


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (move(5, 2047, speed=1501), "speed 1501 is over the limit of 1500"),
        (move(5, 2047, acceleration=51), "acceleration 51 is over the limit of 50"),
    ],
)
def test_narrower_limits_refuse_a_faster_move(command: Command, reason: str) -> None:
    arm = streaming_arm()
    assert refused(arm, command, SafeArm(arm, CAUTIOUS_LIMITS)) == reason


def test_the_default_limits_take_every_count_and_the_fastest_speed_the_wire_carries() -> None:
    arm = streaming_arm()
    safe = SafeArm(arm)
    fastest = [move(2, 0, speed=3400, acceleration=254), move(6, 4095, speed=3400, acceleration=254)]
    for command in fastest:
        safe.send(command)
    assert (arm.received, DEFAULT_LIMITS.ranges) == (fastest, ((0, 4095),) * 6)


@pytest.mark.parametrize(
    "command",
    [
        MoveTo(pitch=0, x=200, y=0, z=200, roll=0, claw=0, time_ms=1000),
        MoveBy(dx=1, dy=0, dz=0, dpitch=0, droll=0, dclaw=0, time_ms=100),
    ],
)
def test_a_coordinate_move_goes_out_and_forgets_every_servo_goal(command: Command) -> None:
    arm = streaming_arm()
    safe = SafeArm(arm)
    safe.send(move(5, 2067))
    safe.send(command)
    assert (arm.received[-1], dict(safe.goals)) == (command, {})


def test_a_coordinate_move_without_a_pose_is_refused() -> None:
    arm = FakeArm(pose_interval_s=None)
    command = MoveTo(pitch=0, x=200, y=0, z=200, roll=0, claw=0, time_ms=1000)
    assert refused(arm, command) == "no pose has arrived, so the tool's position is unknown"


def test_an_unknown_command_counts_as_persistent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ReadKinematics, "safety", Safety.UNKNOWN)
    assert refused(streaming_arm(), ReadKinematics()) == (
        "ReadKinematics has safety class unknown, and the safety layer never sends one"
    )


@pytest.mark.parametrize(
    "command", [SetTorque(on=True), SetServoTorque(servo=3, on=True), StopActionGroup(), ReadKinematics()]
)
def test_torque_on_stop_action_group_and_reads_are_sent(command: Command) -> None:
    arm = streaming_arm()
    SafeArm(arm).send(command)
    assert arm.received == [command]


def test_ask_sends_a_read_and_returns_its_reply() -> None:
    arm = streaming_arm()
    assert SafeArm(arm).ask(ReadBattery()) == Battery(millivolts=7400)
    assert arm.received == [ReadBattery()]


def test_a_move_with_no_pose_yet_is_refused() -> None:
    assert refused(FakeArm(pose_interval_s=None), move(5, 2048)) == (
        "no pose has arrived, so servo 5's position is unknown"
    )


def test_a_move_after_the_pose_went_stale_is_refused() -> None:
    arm = FakeArm(pose_interval_s=10)
    safe = SafeArm(arm, Limits(max_pose_age_s=0.05))
    safe.poll()
    time.sleep(0.06)
    with pytest.raises(Refused) as raised:
        safe.send(move(5, 2048))
    assert str(raised.value) == "the newest pose is older than 0.05 s, so servo 5's position is unknown"
    assert arm.received == []


def test_hold_sends_every_servo_to_where_it_is() -> None:
    arm = streaming_arm()
    SafeArm(arm).hold()
    assert arm.received == [
        move(1, 2029),
        move(2, 2078),
        move(3, 2032),
        move(4, 2113),
        move(5, 2047),
        move(6, 2048),
    ]


def test_hold_with_one_servo_outside_its_range_writes_nothing() -> None:
    arm = streaming_arm([2029, 2078, 2032, 2113, 2047, 2800])
    with pytest.raises(Refused) as raised:
        SafeArm(arm, CAUTIOUS_LIMITS).hold()
    assert str(raised.value) == "servo 6 target 2800 is outside its safe range 1024..2731"
    assert arm.received == []


def test_hold_with_no_pose_writes_nothing() -> None:
    arm = FakeArm(pose_interval_s=None)
    with pytest.raises(Refused) as raised:
        SafeArm(arm).hold()
    assert str(raised.value) == "no pose has arrived, so there is no position to hold"
    assert arm.received == []


def holds_twice(sag: int, pushed: int = 0) -> tuple[list[int], int]:
    """Hold an arm whose elbow, servo 3, settles `sag` counts below every goal, push the elbow `pushed` counts, then
    hold again. Returns the elbow's two hold targets and where it ended."""
    arm = FakeArm(pose_interval_s=0.01)
    arm.positions = list(MEASURED)
    arm.sag[2] = sag
    safe = SafeArm(arm)
    safe.hold()
    safe.listen(0.05)
    arm.positions[2] += pushed
    safe.listen(0.05)
    safe.hold()
    targets = [command.position for command in arm.received if isinstance(command, MoveServo) and command.servo == 3]
    return targets, arm.positions[2]


@pytest.mark.parametrize(
    ("sag", "pushed", "elbow"),
    [
        (17, 0, ([2032, 2032], 2015)),
        (41, 0, ([2032, 2032], 1991)),
        (80, 0, ([2032, 2032], 1952)),
        (81, 0, ([2032, 1951], 1870)),
        (0, -100, ([2032, 1932], 1932)),
    ],
    ids=["sagged 17", "sagged 41 as after lifting", "sagged 80", "sagged 81", "pushed 100 away"],
)
def test_a_second_hold_resends_the_last_goal_to_a_servo_within_80_counts_of_it(
    sag: int, pushed: int, elbow: tuple[list[int], int]
) -> None:
    assert holds_twice(sag, pushed) == elbow


def test_hold_resends_the_goal_of_a_move_the_servo_settled_short_of() -> None:
    arm = FakeArm(pose_interval_s=0.01)
    arm.positions = list(MEASURED)
    arm.sag[4] = 10
    safe = SafeArm(arm)
    safe.send(move(5, 2067))
    safe.listen(0.05)
    safe.hold()
    assert (arm.received[-6:], arm.positions) == (
        [move(1, 2029), move(2, 2078), move(3, 2032), move(4, 2113), move(5, 2067), move(6, 2048)],
        [*MEASURED[:4], 2057, 2048],
    )


def test_hold_sends_a_given_stop_move_as_is_and_every_other_servo_to_its_settled_goal() -> None:
    arm = FakeArm(pose_interval_s=0.01)
    arm.positions = list(MEASURED)
    arm.sag[2] = 17
    safe = SafeArm(arm)
    safe.send(move(3, 2052))
    safe.listen(0.05)
    arm.received.clear()
    safe.hold([move(1, 2100, speed=300, acceleration=50)])
    assert arm.received == [
        move(1, 2100, speed=300, acceleration=50),
        move(2, 2078),
        move(3, 2052),
        move(4, 2113),
        move(5, 2047),
        move(6, 2048),
    ]


def test_goals_shows_the_last_position_sent_to_each_servo_and_cannot_be_changed() -> None:
    safe = SafeArm(streaming_arm())
    safe.send(move(5, 2067))
    safe.send(move(5, 2087))
    safe.send(move(1, 2000))
    with pytest.raises(TypeError):
        safe.goals[5] = 0  # pyright: ignore[reportIndexIssue]
    assert safe.goals == {5: 2087, 1: 2000}


@pytest.mark.parametrize(
    ("x", "y", "z", "pitch"),
    [(376, -70, 42, -82), (375, 3, 10, -75), (200, 0, 200, -60), (150, 0, 10, -90)],
    ids=["far but reached", "far grab", "ready", "near the table"],
)
def test_a_tool_target_the_arm_reached_on_the_real_arm_goes_out(x: int, y: int, z: int, pitch: float) -> None:
    arm = streaming_arm()
    command = MoveTo(pitch=pitch, x=x, y=y, z=z, roll=0, claw=0, time_ms=500)
    SafeArm(arm).send(command)
    assert arm.received == [command]


@pytest.mark.parametrize(("x", "y", "z", "pitch"), [(390, -68, 40, -82), (375, 3, 30, -90)], ids=["plunged", "unmoved"])
def test_a_tool_target_out_of_reach_is_refused(x: int, y: int, z: int, pitch: float) -> None:
    command = MoveTo(pitch=pitch, x=x, y=y, z=z, roll=0, claw=0, time_ms=500)
    assert "is out of reach: the wrist would be" in refused(streaming_arm(), command)


def test_a_target_out_of_reach_straight_down_says_what_tilt_reaches_it() -> None:
    command = MoveTo(pitch=-90, x=380, y=-80, z=15, roll=0, claw=0, time_ms=500)
    assert refused(streaming_arm(), command).endswith("Tilting the gripper to pitch -70 reaches this spot.")
