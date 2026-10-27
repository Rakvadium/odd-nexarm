"""What a joint move is, and how one is cut into chunks the safety layer allows. Pure, with no I/O or clocks."""

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from odd_nexarm.protocol import MoveServo, PerServo
from odd_nexarm.safety import Limits

type Target = PerServo[int | None]
"""A count for each servo to go to, servo 1 first. None leaves that servo where it is."""

CHUNK_COUNTS = 60
"""The furthest one chunk takes a servo from its last goal."""
AT_GOAL_COUNTS = 30
"""A servo that reads this close to its goal is there. The real elbow rests about 17 counts short of every goal.

The next chunk goes out only once each moving servo is this close, so a chunk lands at most
`CHUNK_COUNTS + AT_GOAL_COUNTS`, 90, from what the servo reads. The safety layer refuses a step over 100.
"""
MOVE_ACCELERATION = 20
MIN_SPEED = 10
"""The slowest speed the app sends, and the lowest the wire format takes."""


@dataclass(frozen=True)
class Step:
    """Go to `target` over `duration_s` seconds, then wait `pause_s` seconds. A sequence is a list of these."""

    target: Target
    duration_s: float
    pause_s: float = 0.0

    def __post_init__(self) -> None:
        if self.duration_s < 0 or self.pause_s < 0:
            raise ValueError(f"a step needs times of 0 s or more, not {self.duration_s} s and {self.pause_s} s")


def per_servo[T](values: Iterable[T]) -> PerServo[T]:
    """`values` as a six-item tuple, servo 1 first. Raises ValueError for any other length."""
    items = list(values)
    if len(items) != 6:
        raise ValueError(f"expected one value for each of the 6 servos, got {len(items)}")
    one, two, three, four, five, six = items
    return (one, two, three, four, five, six)


def out_of_range(target: Target, limits: Limits) -> str | None:
    """Why `target` leaves a servo's safe range, or None when it stays inside every one."""
    for servo, (count, (low, high)) in enumerate(zip(target, limits.ranges, strict=True), start=1):
        if count is not None and not low <= count <= high:
            return f"servo {servo} target {count} is outside its safe range {low}..{high}"
    return None


def here(reading: PerServo[int], goals: Mapping[int, int]) -> PerServo[int]:
    """Where each servo is, as a count to send it: its last goal if it reads within `AT_GOAL_COUNTS` of it, else
    its reading.

    A loaded servo rests short of its goal, and that gap holds its weight. Sending its reading back as a goal would
    let it sag by the gap again, so a move starts from, and a recorded pose stores, the goal.
    """
    return per_servo(
        goal if (goal := goals.get(servo)) is not None and abs(goal - count) <= AT_GOAL_COUNTS else count
        for servo, count in enumerate(reading, start=1)
    )


def speed(counts: int, seconds: float, limits: Limits) -> int:
    """The speed that covers `counts` in `seconds`, kept between `MIN_SPEED` and the safety limit.

    Hiwonder's app works out a speed from distance and time in `ServoTab._calc_time_based_speed`, which treats one
    unit of speed as one count per second. See "How command 5 gets its speeds" in docs/protocol.md. The app adds 20%
    so a servo arrives early. This leaves that out, so a servo is still moving when its next chunk goes out.
    """
    if seconds <= 0:
        return limits.max_speed
    return min(max(round(counts / seconds), MIN_SPEED), limits.max_speed)


def plan(start: PerServo[int], target: Target, duration_s: float, limits: Limits) -> list[list[MoveServo]]:
    """The chunks of a move from `start` to `target` over `duration_s`, one list of moves per chunk.

    Every servo that moves gets a move in every chunk, so they all end together. A servo's speed is the same in
    every chunk. A servo with no target, or already at it, gets none.
    """
    moving = {
        servo: (begin, end)
        for servo, (begin, end) in enumerate(zip(start, target, strict=True), start=1)
        if end is not None and end != begin
    }
    if not moving:
        return []
    count = max(math.ceil(abs(end - begin) / CHUNK_COUNTS) for begin, end in moving.values())
    return [
        [
            MoveServo(
                servo=servo,
                acceleration=MOVE_ACCELERATION,
                position=begin + round((end - begin) * chunk / count),
                speed=speed(abs(end - begin), duration_s, limits),
            )
            for servo, (begin, end) in moving.items()
        ]
        for chunk in range(1, count + 1)
    ]
