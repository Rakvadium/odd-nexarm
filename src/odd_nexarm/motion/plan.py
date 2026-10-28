"""What a joint move is, and the one command per servo that makes it. Pure, with no I/O or clocks."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from odd_nexarm.protocol import MoveServo, PerServo
from odd_nexarm.safety import Limits, settled_goal

type Target = PerServo[int | None]
"""A count for each servo to go to, servo 1 first. None leaves that servo where it is."""

MOVE_ACCELERATION = 50
"""The acceleration every move is sent with, the safety limit. Hiwonder's app sends 100 by default."""
SPEED_HEADROOM = 1.2
"""Each servo is sent this much faster than its distance over the move's time, as Hiwonder's app does, so it still
arrives on time after speeding up and slowing down."""
BRAKE_S = 0.3
"""Room past a moving servo's reading for it to slow to a stop, in seconds at its speed. A guess, since the
acceleration unit is unknown."""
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


@dataclass(frozen=True)
class Trip:
    """One servo on its way: from `start` toward `move.position` at `move.speed` counts a second, sent at `sent_at`,
    a `time.monotonic()` time."""

    start: int
    move: MoveServo
    sent_at: float

    def stop_at(self, now: float, reading: int, read_at: float) -> int:
        """Where to stop the servo at `now`, so it slows to a stop instead of turning back.

        That is where it should be by now, ignoring speeding up. A moving servo trails that by about the distance it
        needs to slow down, because it lost that much speeding up, so it slows to a stop there. A goal at where it is
        would make it overshoot and turn back. It goes no further than `reading`, read at `read_at`, carried on at
        the move's speed since, plus `BRAKE_S` of travel to slow down in. So a servo held back by a load stops near
        where it reads, not where it should be. It never goes back past `start`, so a loaded servo that barely moved
        keeps its goal and does not sag.
        """
        way = 1 if self.move.position >= self.start else -1
        should = min(self.move.speed * (now - self.sent_at), abs(self.move.position - self.start))
        carried = way * (reading - self.start) + self.move.speed * (max(0.0, now - read_at) + BRAKE_S)
        return self.start + way * round(max(0.0, min(should, carried)))


def stops(trips: Iterable[Trip], reading: PerServo[int], read_at: float, now: float) -> list[MoveServo]:
    """A move to stop each servo on a trip, for `SafeArm.hold`, to where `Trip.stop_at` says. Each keeps its trip's
    speed and acceleration, so the servo brakes as hard as it was told to and does not run past its stop."""
    return [replace(trip.move, position=trip.stop_at(now, reading[trip.move.servo - 1], read_at)) for trip in trips]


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
    """Where each servo is, as a count to send it, by `settled_goal`. A move starts from it, and a recorded pose
    stores it, so a loaded servo's goal is kept and it does not sag again."""
    return per_servo(settled_goal(goals.get(servo), count) for servo, count in enumerate(reading, start=1))


def speed(counts: int, seconds: float, limits: Limits) -> int:
    """The speed that covers `counts` in `seconds` with `SPEED_HEADROOM`, kept between `MIN_SPEED` and the safety
    limit.

    Hiwonder's app works out a speed the same way in `ServoTab._calc_time_based_speed`, which treats one unit of
    speed as one count per second. See "How command 5 gets its speeds" in docs/protocol.md.
    """
    if seconds <= 0:
        return limits.max_speed
    return min(max(round(counts * SPEED_HEADROOM / seconds), MIN_SPEED), limits.max_speed)


def plan(start: PerServo[int], target: Target, duration_s: float, limits: Limits) -> list[MoveServo]:
    """The moves that take the arm from `start` to `target` over `duration_s`, one for each servo that moves.

    Each goes straight to the servo's target, and the servo speeds up, travels, and slows down by itself, so the
    move is one smooth motion. Each servo's speed fits its own distance, so they all end together. A servo with no
    target, or already at it, gets none.
    """
    return [
        MoveServo(
            servo=servo,
            acceleration=MOVE_ACCELERATION,
            position=end,
            speed=speed(abs(end - begin), duration_s, limits),
        )
        for servo, (begin, end) in enumerate(zip(start, target, strict=True), start=1)
        if end is not None and end != begin
    ]
