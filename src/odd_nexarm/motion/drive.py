"""Live driving: each servo's goal creeps at a velocity, a little every tick. Pure, with no I/O or clocks.

A held key or a tilted stick gives each servo a velocity in counts per second. Every tick, the web session calls
`drive_step`, which moves each goal by the velocity times the tick's time, and returns a `MoveServo` for each servo
whose goal reached a new whole count. A step is a few counts, far under the safety layer's step limit of 100.
"""

import math

from odd_nexarm.protocol import MoveServo, PerServo
from odd_nexarm.safety import Limits

from .plan import MIN_SPEED, MOVE_ACCELERATION, per_servo

type Velocity = PerServo[float]
"""How fast to drive each servo, in counts per second, servo 1 first. Positive turns the count up, 0 holds still."""

MAX_VELOCITY = 300
"""The fastest any servo is driven, in counts per second, about 26 degrees a second. The page's speed setting, 10% to
100%, scales it."""
TICK_S = 0.05
"""How often the goals creep. At `MAX_VELOCITY` a tick moves a goal 15 counts."""
EDGE_MARGIN = 20
"""How far inside its safe range a driven goal stops, so a held key never drives a servo onto the edge."""
LAG_LIMIT = 60
"""A servo that reads more than this behind its goal stops creeping that way until it catches up.

Without it, a servo held back by a load or an obstacle would see its goal run far ahead, then jump there when the
load lifts. It also keeps every step under the safety limit: the goal stays within 60 counts of the reading, plus one
tick of creep, so under 100. The real elbow rests about 17 counts short of every goal, well inside this."""
SPEED_HEADROOM = 1.2
"""Each move's speed is this much faster than the velocity, so a servo reaches each goal before the next tick's
goal arrives, instead of falling a little further behind every tick."""


def drive_step(
    goals: PerServo[float], reading: PerServo[int], velocity: Velocity, seconds: float, limits: Limits
) -> tuple[PerServo[float], list[MoveServo]]:
    """The goals after creeping `seconds` at `velocity`, and a move for each servo whose whole-count goal changed.

    `goals` are kept as fractions, so a slow velocity that moves a goal less than one count a tick still adds up.
    Each `velocity` must be at most `MAX_VELOCITY` either way. The web layer checks that.
    """
    moved = per_servo(
        _creep(goal, count, speed, seconds, limits.ranges[servo])
        for servo, (goal, count, speed) in enumerate(zip(goals, reading, velocity, strict=True))
    )
    moves = [
        MoveServo(
            servo=servo,
            acceleration=MOVE_ACCELERATION,
            position=round(after),
            speed=min(max(math.ceil(abs(speed) * SPEED_HEADROOM), MIN_SPEED), limits.max_speed),
        )
        for servo, (before, after, speed) in enumerate(zip(goals, moved, velocity, strict=True), start=1)
        if round(after) != round(before)
    ]
    return moved, moves


def _creep(goal: float, reading: int, velocity: float, seconds: float, safe_range: tuple[int, int]) -> float:
    """`goal` moved `velocity * seconds`, unless the servo lags too far behind it that way. A goal never crosses
    the edge margin, and one already past it is not pulled back, which would be a jump."""
    ahead = goal - reading
    if velocity == 0 or (ahead * velocity > 0 and abs(ahead) > LAG_LIMIT):
        return goal
    low, high = safe_range
    if velocity > 0:
        return max(goal, min(goal + velocity * seconds, high - EDGE_MARGIN))
    return min(goal, max(goal + velocity * seconds, low + EDGE_MARGIN))
