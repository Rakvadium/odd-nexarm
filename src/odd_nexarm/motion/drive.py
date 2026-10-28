"""Live driving: each pushed servo follows a commanded position that moves at its velocity. Pure, with no I/O or
clocks.

A held key or a tilted stick gives each servo a velocity in counts per second. The web session calls `drive_step`
every poll. Each pushed servo has a commanded position, which moves on by its velocity times the time since the last
step. It never comes from a reading or a guess, so it is exact. The servo gets it as its goal, at most every
`SEND_EVERY_S`, at the pushed speed. The servo trails its goal and its own controller brakes into it, so it never
passes a goal it was sent. Let go, and the servo gets its commanded position one last time and stops there. Its goal
only ever moved its way, so it never turns back.

Hiwonder's app drives the same way. Its servo sliders send the slider's count every 50 ms, and its coordinate pad
sends a small step every 150 ms while held. Neither ever asks a moving servo to stop somewhere new.

If the page or the server dies mid-drive, every servo stops at the last goal it was sent.
"""

import math
from dataclasses import dataclass, replace

from odd_nexarm.protocol import MoveServo, PerServo
from odd_nexarm.safety import SETTLED_COUNTS, Limits

from .plan import MIN_SPEED, per_servo

type Velocity = PerServo[float]
"""How fast to drive each servo, in counts per second, servo 1 first. Positive turns the count up, 0 holds still."""

MAX_VELOCITY = 1000
"""The fastest any servo is driven, in counts per second, about 88 degrees a second. The page's speed setting, 10% to
100%, scales it."""
DRIVE_ACCELERATION = 50
"""The safety limit, so a servo picks up speed and stops quickly when a key goes down or up."""
SEND_EVERY_S = 0.05
"""The shortest time between two goals for one servo. Hiwonder's app sends a dragged slider's count this often."""
LEASH_S = 0.2
"""How far a commanded position may run ahead of the servo's reading, in seconds at its velocity, on top of the
pose's age and `SETTLED_COUNTS`. A servo trails its goal by about the distance it needs to slow down, so this leaves
it room, but a servo held back by a load or an obstacle is not left pushing toward a goal far beyond it."""
EDGE_MARGIN = 20
"""How far inside its safe range a commanded position stops, so a held key never drives a servo onto the edge."""


@dataclass(frozen=True)
class Push:
    """One servo being driven.

    `at` is its commanded position, a count with a fraction, worked out at `moved_at`. `goal` and `speed` are the last
    goal and speed sent for it, at `sent_at`. Times are `time.monotonic()` times.
    """

    at: float
    moved_at: float
    goal: int
    speed: int
    sent_at: float


type Pushes = PerServo[Push | None]
"""Each servo's push, servo 1 first, or None for a servo not being driven."""
NO_PUSHES: Pushes = (None, None, None, None, None, None)


def drive_step(
    pushes: Pushes,
    where: PerServo[int],
    reading: PerServo[int],
    read_at: float,
    velocity: Velocity,
    now: float,
    limits: Limits,
) -> tuple[Pushes, list[MoveServo]]:
    """The pushes after `now`, and the moves to send for them.

    `where` is where each servo rests, for one not pushed yet, as `Mover.where` gives it. `reading` is the newest pose
    and `read_at` when it arrived. Each `velocity` must be at most `MAX_VELOCITY` either way. The web layer checks
    that. Call it once more with every velocity 0 to let go, which sends each servo its last commanded position.
    """
    steps = [
        _step(servo, push, rest, count, read_at, speed, now, limits)
        for servo, (push, rest, count, speed) in enumerate(zip(pushes, where, reading, velocity, strict=True), start=1)
    ]
    return per_servo(push for push, _ in steps), [move for _, move in steps if move is not None]


def _step(
    servo: int,
    push: Push | None,
    rest: int,
    reading: int,
    read_at: float,
    velocity: float,
    now: float,
    limits: Limits,
) -> tuple[Push | None, MoveServo | None]:
    if push is None:
        if velocity == 0:
            return None, None
        # A new push starts where the servo rests, and starts moving on the next step.
        return Push(rest, now, rest, 0, -math.inf), None
    if velocity == 0:
        goal = round(push.at)
        if goal == push.goal:
            return None, None
        return None, _move(servo, goal, max(push.speed, MIN_SPEED))
    at = _advance(push.at, velocity, now - push.moved_at, reading, now - read_at, limits.ranges[servo - 1])
    push = replace(push, at=at, moved_at=now)
    goal = round(at)
    if goal == push.goal or now - push.sent_at < SEND_EVERY_S:
        return push, None
    speed = min(max(math.ceil(abs(velocity)), MIN_SPEED), limits.max_speed)
    return replace(push, goal=goal, speed=speed, sent_at=now), _move(servo, goal, speed)


def _advance(
    at: float, velocity: float, seconds: float, reading: int, pose_age_s: float, safe_range: tuple[int, int]
) -> float:
    """`at` moved on by `velocity` for `seconds`, but no further than `EDGE_MARGIN` inside `safe_range` or the leash
    ahead of `reading`. It never moves back, so a servo already past either limit stays where it was commanded."""
    low, high = safe_range
    leash = SETTLED_COUNTS + abs(velocity) * (pose_age_s + LEASH_S)
    if velocity > 0:
        return max(at, min(at + velocity * seconds, high - EDGE_MARGIN, reading + leash))
    return min(at, max(at + velocity * seconds, low + EDGE_MARGIN, reading - leash))


def _move(servo: int, goal: int, speed: int) -> MoveServo:
    return MoveServo(servo=servo, acceleration=DRIVE_ACCELERATION, position=goal, speed=speed)
