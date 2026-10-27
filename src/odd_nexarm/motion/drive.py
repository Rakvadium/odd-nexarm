"""Live driving: each pushed servo runs toward a goal a little ahead of it, topped up before it gets there. Pure, with
no I/O or clocks.

A held key or a tilted stick gives each servo a velocity in counts per second. The web session calls `drive_step`
every poll. A pushed servo gets one move to `LEAD_S` ahead of where it should be, at its velocity's speed. Before it
gets within half of that, or when its velocity changes, it gets a new one. So the servo cruises without slowing, and
the arm reports where it is only every 200 ms, so nothing waits on a reading. A servo let go gets a move to stop where
it should be by now, as `Trip.stop_at` gives it.

If the page or the server dies mid-drive, every servo stops by itself within `LEAD_S`, because no goal is further
ahead than that.
"""

import math

from odd_nexarm.protocol import MoveServo, PerServo
from odd_nexarm.safety import Limits

from .plan import MIN_SPEED, Trip, per_servo

type Velocity = PerServo[float]
"""How fast to drive each servo, in counts per second, servo 1 first. Positive turns the count up, 0 holds still."""
type Trips = PerServo[Trip | None]
"""Each servo's drive move on its way, servo 1 first, or None for a servo not being driven."""

MAX_VELOCITY = 1000
"""The fastest any servo is driven, in counts per second, about 88 degrees a second. The page's speed setting, 10% to
100%, scales it."""
DRIVE_ACCELERATION = 50
"""The safety limit, so a servo picks up speed and stops quickly when a key goes down or up."""
LEAD_S = 0.5
"""How far ahead of a servo its goal runs, in seconds at its velocity."""
EDGE_MARGIN = 20
"""How far inside its safe range a driven goal stops, so a held key never drives a servo onto the edge."""
SPEED_CHANGE = 0.1
"""A velocity this much faster or slower than the speed a servo was sent, as a fraction of it, gets a new move."""
NO_TRIPS: Trips = (None, None, None, None, None, None)


def drive_step(
    trips: Trips,
    where: PerServo[int],
    reading: PerServo[int],
    read_at: float,
    velocity: Velocity,
    now: float,
    limits: Limits,
) -> tuple[Trips, list[MoveServo]]:
    """The trips after `now`, and the moves to send for them.

    `where` is where each servo rests, for one not on a trip, as `Mover.where` gives it. `reading` is the newest pose
    and `read_at` when it arrived. Each `velocity` must be at most `MAX_VELOCITY` either way. The web layer checks
    that.
    """
    steps = [
        _step(servo, trip, rest, count, read_at, speed, now, limits)
        for servo, (trip, rest, count, speed) in enumerate(zip(trips, where, reading, velocity, strict=True), start=1)
    ]
    return per_servo(trip for trip, _ in steps), [move for _, move in steps if move is not None]


def _step(
    servo: int,
    trip: Trip | None,
    rest: int,
    reading: int,
    read_at: float,
    velocity: float,
    now: float,
    limits: Limits,
) -> tuple[Trip | None, MoveServo | None]:
    here = rest if trip is None else trip.stop_at(now, reading, read_at)
    if velocity == 0:
        if trip is None:
            return None, None
        return None, MoveServo(servo=servo, acceleration=DRIVE_ACCELERATION, position=here, speed=trip.move.speed)
    speed = min(max(math.ceil(abs(velocity)), MIN_SPEED), limits.max_speed)
    low, high = limits.ranges[servo - 1]
    if velocity > 0:
        goal = min(here + math.ceil(speed * LEAD_S), high - EDGE_MARGIN)
    else:
        goal = max(here - math.ceil(speed * LEAD_S), low + EDGE_MARGIN)
    if trip is not None and _keeps(trip, here, goal, speed):
        return trip, None
    if (goal - here) * velocity <= 0:
        # Already at or past the edge margin that way. A goal there would pull it back, which is a jump.
        return trip, None
    move = MoveServo(servo=servo, acceleration=DRIVE_ACCELERATION, position=goal, speed=speed)
    return Trip(here, move, now), move


def _keeps(trip: Trip, here: int, goal: int, speed: int) -> bool:
    """Whether `trip` still does: same way, about the same speed, and either at the edge or more than half its lead
    from `here`."""
    sent = trip.move
    same_way = (sent.position - trip.start) * (goal - here) > 0
    same_speed = abs(speed - sent.speed) <= SPEED_CHANGE * sent.speed
    far_enough = sent.position == goal or abs(sent.position - here) > sent.speed * LEAD_S / 2
    return same_way and same_speed and far_enough
