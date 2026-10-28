"""The pure drive step: each pushed servo follows a commanded position, and letting go sends it one last time."""

import math

from odd_nexarm.motion.drive import NO_PUSHES, Push, Pushes, Velocity, drive_step
from odd_nexarm.protocol import MoveServo, PerServo
from odd_nexarm.safety import DEFAULT_LIMITS

REST = (2029, 2078, 2032, 2113, 2048, 2048)
STILL: Velocity = (0, 0, 0, 0, 0, 0)


def go(servo: int, position: int, speed: int) -> MoveServo:
    return MoveServo(servo=servo, acceleration=50, position=position, speed=speed)


def step(
    pushes: Pushes, velocity: Velocity, now: float, reading: PerServo[int] = REST
) -> tuple[Pushes, list[MoveServo]]:
    """One drive step from `REST`, with a fresh pose that reads `reading`."""
    return drive_step(pushes, REST, reading, now, velocity, now, DEFAULT_LIMITS)


def test_a_push_starts_where_the_servo_rests_and_sends_nothing_yet() -> None:
    pushes, moves = step(NO_PUSHES, (400, 0, 0, 0, 0, -100), 0.0)
    assert moves == []
    assert pushes == (Push(2029, 0.0, 2029, 0, -math.inf), None, None, None, None, Push(2048, 0.0, 2048, 0, -math.inf))


def test_the_commanded_position_moves_at_the_pushed_velocity_and_goes_out_as_the_goal() -> None:
    pushes, _ = step(NO_PUSHES, (400, 0, 0, 0, 0, -100), 0.0)
    _, moves = step(pushes, (400, 0, 0, 0, 0, -100), 0.05)
    assert moves == [go(1, 2049, 400), go(6, 2043, 100)]


def test_a_servo_gets_a_new_goal_at_most_every_50_ms() -> None:
    pushes, _ = step(NO_PUSHES, (400, 0, 0, 0, 0, 0), 0.0)
    pushes, first = step(pushes, (400, 0, 0, 0, 0, 0), 0.05)
    pushes, soon = step(pushes, (400, 0, 0, 0, 0, 0), 0.07)
    _, later = step(pushes, (400, 0, 0, 0, 0, 0), 0.11)
    assert (first, soon, later) == ([go(1, 2049, 400)], [], [go(1, 2073, 400)])


def test_letting_go_sends_the_commanded_position_not_yet_sent_and_ends_the_push() -> None:
    pushes, _ = step(NO_PUSHES, (400, 0, 0, 0, 0, 0), 0.0)
    pushes, _ = step(pushes, (400, 0, 0, 0, 0, 0), 0.05)
    pushes, _ = step(pushes, (400, 0, 0, 0, 0, 0), 0.08)
    pushes, moves = step(pushes, STILL, 0.09)
    assert (pushes, moves) == (NO_PUSHES, [go(1, 2061, 400)])


def test_letting_go_sends_nothing_when_the_last_goal_is_already_the_commanded_position() -> None:
    pushes, _ = step(NO_PUSHES, (400, 0, 0, 0, 0, 0), 0.0)
    pushes, _ = step(pushes, (400, 0, 0, 0, 0, 0), 0.05)
    assert step(pushes, STILL, 0.06) == (NO_PUSHES, [])


def test_the_commanded_position_never_comes_from_a_reading() -> None:
    pushes, _ = step(NO_PUSHES, (400, 0, 0, 0, 0, 0), 0.0)
    # A pose 0.1 s old that reads the base 40 counts back changes nothing.
    pushes, _ = drive_step(pushes, REST, (1989, *REST[1:]), 0.0, (400, 0, 0, 0, 0, 0), 0.1, DEFAULT_LIMITS)
    assert pushes[0] is not None and round(pushes[0].at) == 2069


def test_a_servo_held_back_by_a_load_is_not_commanded_far_past_where_it_reads() -> None:
    pushes, _ = step(NO_PUSHES, (0, 0, 400, 0, 0, 0), 0.0)
    for tick in range(1, 21):
        pushes, _ = step(pushes, (0, 0, 400, 0, 0, 0), tick * 0.05)
    # It reads 2032 the whole second. The leash is 80 counts plus 0.2 s at 400, so the elbow stops 160 ahead.
    assert pushes[2] is not None and pushes[2].at == 2192


def test_a_tighter_leash_never_pulls_the_commanded_position_back() -> None:
    pushes, _ = step(NO_PUSHES, (0, 0, 400, 0, 0, 0), 0.0)
    pushes, _ = step(pushes, (0, 0, 400, 0, 0, 0), 0.25)
    pushes, moves = step(pushes, (0, 0, 400, 0, 0, 0), 0.3, (2029, 2078, 1900, 2113, 2048, 2048))
    assert moves == []
    assert pushes[2] is not None and pushes[2].at == 2132


def test_the_commanded_position_stops_short_of_the_safe_range_edge() -> None:
    near_edge = (3700, *REST[1:])
    pushes, _ = drive_step(NO_PUSHES, near_edge, near_edge, 0.0, (400, 0, 0, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    pushes, moves = drive_step(pushes, near_edge, near_edge, 0.2, (400, 0, 0, 0, 0, 0), 0.2, DEFAULT_LIMITS)
    assert moves == [go(1, 3735, 400)]
    _, moves = drive_step(pushes, near_edge, near_edge, 0.3, (400, 0, 0, 0, 0, 0), 0.3, DEFAULT_LIMITS)
    assert moves == []


def test_a_servo_already_past_the_edge_margin_is_not_pulled_back() -> None:
    past = (3745, *REST[1:])
    pushes, _ = drive_step(NO_PUSHES, past, past, 0.0, (400, 0, 0, 0, 0, 0), 0.0, DEFAULT_LIMITS)
    _, moves = drive_step(pushes, past, past, 0.2, (400, 0, 0, 0, 0, 0), 0.2, DEFAULT_LIMITS)
    assert moves == []


def test_reversing_turns_the_commanded_position_around_where_it_was() -> None:
    pushes, _ = step(NO_PUSHES, (400, 0, 0, 0, 0, 0), 0.0)
    pushes, _ = step(pushes, (400, 0, 0, 0, 0, 0), 0.1)
    _, moves = step(pushes, (-400, 0, 0, 0, 0, 0), 0.16)
    assert moves == [go(1, 2045, 400)]
