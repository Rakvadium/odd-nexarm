"""Layer 4. Every command passes `refusal` before it reaches the arm, and every layer above talks to `SafeArm`.

It fails closed. `read` commands go out. `persistent` and `unknown` commands never do. A `motion` command goes out
only if `refusal` has a rule for it that it passes, so a motion command with no rule yet is refused. See the safety
classes in docs/protocol.md.
"""

import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from odd_nexarm.client import ArmClient, SeenPose
from odd_nexarm.protocol import (
    Command,
    Inbound,
    MoveServo,
    PerServo,
    Query,
    Reply,
    Safety,
    SetServoTorque,
    SetTorque,
    StopActionGroup,
)
from odd_nexarm.transport import Transport

HOLD_SPEED = 100
HOLD_ACCELERATION = 20
SETTLED_COUNTS = 80
"""A servo that reads this close to its last goal is resting at that goal. A loaded servo rests short of its goal,
and on the real arm the elbow rested up to 49 counts short after lifting, and lagged further while driven up.
80 leaves room over that.
See "What the web server run measured" in docs/protocol.md."""


@dataclass(frozen=True)
class Limits:
    """Every number the safety layer checks a command against."""

    ranges: PerServo[tuple[int, int]] = (
        (341, 3755),
        (1195, 2901),
        (1024, 3072),
        (683, 3413),
        (1024, 3072),
        (1024, 2731),
    )
    """Lowest and highest count for servos 1 to 6, the app's slider safe ranges from docs/protocol.md."""
    max_speed: int = 1500
    """How fast a servo may be sent, in counts per second, about 130 degrees a second. Hiwonder's app sends 2000 by
    default. A move may go anywhere in a servo's safe range in one command, so this is what keeps it gentle."""
    max_acceleration: int = 50
    max_pose_age_s: float = 0.5
    """A move needs a pose at most this old, so the arm is known to be there and talking. It sends one every 200 ms."""


DEFAULT_LIMITS = Limits()


class Refused(Exception):
    """The safety layer would not send a command. The message says why."""


def settled_goal(goal: int | None, reading: int) -> int:
    """Where a servo is, as a goal to send it: `goal`, the last one sent to it, if it reads within `SETTLED_COUNTS`
    of it, else `reading`.

    A loaded servo rests short of its goal, and that gap holds its weight. Sending its reading back as a goal would
    let it sag by the gap again. A servo further away, or never sent a goal, is wherever it reads.
    """
    if goal is not None and abs(goal - reading) <= SETTLED_COUNTS:
        return goal
    return reading


def refusal(command: Command, limits: Limits, pose: SeenPose | None, now: float) -> str | None:
    """Why `command` must not be sent, or None when it may be.

    `pose` is the newest pose and when it arrived, and `now` is `time.monotonic()`.
    """
    name = type(command).__name__
    if command.safety is Safety.READ:
        return None
    if command.safety is not Safety.MOTION:
        return f"{name} has safety class {command.safety}, and the safety layer never sends one"
    match command:
        case MoveServo():
            return _move_refusal(command, limits, pose, now)
        case SetTorque(on=True) | SetServoTorque(on=True) | StopActionGroup():
            return None
        case SetTorque() | SetServoTorque():
            return "torque off lets the arm fall"
        case _:
            return f"{name} has no safety rule yet"


def _move_refusal(move: MoveServo, limits: Limits, pose: SeenPose | None, now: float) -> str | None:
    servo = move.servo
    low, high = limits.ranges[servo - 1]
    if not low <= move.position <= high:
        return f"servo {servo} target {move.position} is outside its safe range {low}..{high}"
    if move.speed > limits.max_speed:
        return f"speed {move.speed} is over the limit of {limits.max_speed}"
    if move.acceleration > limits.max_acceleration:
        return f"acceleration {move.acceleration} is over the limit of {limits.max_acceleration}"
    if pose is None:
        return f"no pose has arrived, so servo {servo}'s position is unknown"
    if now - pose.at > limits.max_pose_age_s:
        return f"the newest pose is older than {limits.max_pose_age_s:g} s, so servo {servo}'s position is unknown"
    return None


class SafeArm:
    """The arm, for every layer above this one. Each command passes `refusal` with `limits`, or raises `Refused`
    and writes nothing.

    It makes its own `ArmClient`, so no caller holds one that could skip the checks.
    """

    def __init__(self, transport: Transport, limits: Limits = DEFAULT_LIMITS) -> None:
        self._client = ArmClient(transport)
        self.limits = limits
        self._goals: dict[int, int] = {}
        """The last position sent to each servo, by servo number."""

    @property
    def last_pose(self) -> SeenPose | None:
        """The newest pose read so far and when it arrived, or None before the first one."""
        return self._client.last_pose

    @property
    def goals(self) -> Mapping[int, int]:
        """The last position sent to each servo, by servo number. A servo sent nothing yet has no entry.

        A read-only view, so the motion layer can start a move from a goal instead of a sagged reading.
        """
        return MappingProxyType(self._goals)

    def send(self, command: Command) -> None:
        """Read whatever is waiting, so the pose is the newest, then check `command` and write it."""
        self._client.poll()
        self._check(command)
        self._client.send(command)
        if isinstance(command, MoveServo):
            self._goals[command.servo] = command.position

    def ask[R: Reply](self, query: Query[R], timeout_s: float = 0.5) -> R:
        """Check `query`, then send it and return its reply, as `ArmClient.ask` does."""
        self._check(query)
        return self._client.ask(query, timeout_s)

    def listen(self, seconds: float) -> list[Inbound]:
        """Read for `seconds` without sending, and return everything that arrived."""
        return self._client.listen(seconds)

    def poll(self) -> list[Inbound]:
        """Read whatever is waiting without sending, and return it."""
        return self._client.poll()

    def hold(self, stops: Iterable[MoveServo] = ()) -> None:
        """Stop the arm where it is, with a `MoveServo` to every servo, which replaces any goal it was moving toward.

        A servo with a move in `stops` gets that move instead. The motion layer passes one for each moving servo, to
        where it should be by now at the speed and acceleration it was moving with, so it brakes as hard as it was
        told to. A pose can be 200 ms old, so a fast servo would turn back to it. A hold's gentler speed and
        acceleration would carry a moving servo past its stop, and it would turn back too.

        Every other servo gets its `settled_goal`: its last goal if it reads within `SETTLED_COUNTS` of it, else its
        position in the newest pose. A hold to the position a loaded servo reports would let it sag by its gap
        again. On the real arm each such hold dropped the elbow about 17 counts. See "What the hold check measured"
        in docs/protocol.md.

        A servo still moving toward its last goal and already this close to it finishes the move.

        All six moves are checked before any is written, so a refused hold writes nothing.
        """
        self._client.poll()
        pose = self._client.last_pose
        if pose is None:
            raise Refused("no pose has arrived, so there is no position to hold")
        given = {move.servo: move for move in stops}
        moves = [
            given.get(servo)
            or MoveServo(
                servo=servo,
                acceleration=HOLD_ACCELERATION,
                position=settled_goal(self._goals.get(servo), position),
                speed=HOLD_SPEED,
            )
            for servo, position in enumerate(pose.pose.positions, start=1)
        ]
        for move in moves:
            self._check(move)
        for move in moves:
            self._client.send(move)
            self._goals[move.servo] = move.position

    def _check(self, command: Command) -> None:
        reason = refusal(command, self.limits, self._client.last_pose, time.monotonic())
        if reason is not None:
            raise Refused(reason)
