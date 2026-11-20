"""Layer 4. Every command passes `refusal` before it reaches the arm, and every layer above talks to `SafeArm`.

It guards the hardware, not the task. `read` commands go out. `persistent` and `unknown` commands never do, because
one wrong byte can wipe a calibration or leave a servo unreachable. Torque off never goes out, because the arm
drops. A `motion` command goes out only if `refusal` has a rule for it, and the rules only check that the arm is
talking and that the numbers are ones the servos take. Where the arm goes, and how fast, is up to the caller. See the
safety classes in docs/protocol.md.
"""

import math
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType

from odd_nexarm.client import ArmClient, SeenPose
from odd_nexarm.protocol import (
    Command,
    Inbound,
    MoveBy,
    MoveServo,
    MoveTo,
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

    ranges: PerServo[tuple[int, int]] = ((0, 4095), (0, 4095), (0, 4095), (0, 4095), (0, 4095), (0, 4095))
    """Lowest and highest count for servos 1 to 6. Every count a servo takes, by default. Until 2026-11-20 these
    were the app's slider ranges, which kept the gripper from reaching objects on the table. Narrow one joint here
    if it turns out to hit the arm's own body."""
    max_speed: int = 3400
    """The fastest speed the wire format takes, in counts per second, about 300 degrees a second."""
    max_acceleration: int = 254
    max_reach_mm: float = 370
    """How far the wrist may be from the shoulder for a tool move, by `wrist_reach`. Past this the arm stretches out
    straight and sags. On the real arm on 2026-11-20 a target needing 378 mm pressed the gripper into the table, one
    needing 376 mm was not moved to at all, and targets up to 364 mm were reached."""
    max_pose_age_s: float = 0.5
    """A move needs a pose at most this old, so the arm is known to be there and talking. It sends one every 200 ms."""


REACH_SPARE_MM = 15
"""How far inside the reach a suggested tilt keeps the wrist, so the arm does not sag at its limit."""
SHOULDER_HEIGHT_MM = 181.0
"""The shoulder joint's height in the tool frame: the app's default `base_high` of 70.5 plus `linkage1` of 110.45.
See command 63 in docs/protocol.md."""
TOOL_LENGTH_MM = 130.23
"""From the wrist pitch joint to the tool point: the app's default `linkage4`."""


def wrist_reach(move: MoveTo) -> float:
    """How far the wrist pitch joint would be from the shoulder, in mm, with the tool at `move`'s pose."""
    out = math.hypot(move.x, move.y) - TOOL_LENGTH_MM * math.cos(math.radians(move.pitch))
    up = move.z - TOOL_LENGTH_MM * math.sin(math.radians(move.pitch)) - SHOULDER_HEIGHT_MM
    return math.hypot(out, up)


DEFAULT_LIMITS = Limits()
CAUTIOUS_LIMITS = Limits(
    ranges=((341, 3755), (1195, 2901), (1024, 3072), (683, 3413), (1024, 3072), (1024, 2731)),
    max_speed=1500,
    max_acceleration=50,
)
"""The limits the library started with: the app's slider safe ranges from docs/protocol.md, and a gentle speed and
acceleration. The hardware check scripts still use them."""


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
        case MoveTo():
            return reach_refusal(command, limits) or _stale(pose, now, limits, "the tool")
        case MoveBy():
            return _stale(pose, now, limits, "the tool")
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
    return _stale(pose, now, limits, f"servo {servo}")


def reach_refusal(move: MoveTo, limits: Limits) -> str | None:
    """Why `move` is out of the arm's reach, by `wrist_reach`, or None when it is in reach."""
    reach = wrist_reach(move)
    if reach <= limits.max_reach_mm:
        return None
    reason = (
        f"the tool target x {move.x}, y {move.y}, z {move.z} at pitch {move.pitch:g} is out of reach: the wrist would be "
        f"{reach:.0f} mm from the shoulder, and the arm reaches {limits.max_reach_mm:g}. An arm stretched that far sags "
        "into the table."
    )
    tilted = next(
        (
            pitch
            for pitch in range(round(move.pitch) + 5, 1, 5)
            if wrist_reach(replace(move, pitch=float(pitch))) <= limits.max_reach_mm - REACH_SPARE_MM
        ),
        None,
    )
    if tilted is not None and move.pitch < tilted:
        return reason + f" Tilting the gripper to pitch {tilted} reaches this spot."
    return reason + " Bring the target closer to the base, or raise it."


def _stale(pose: SeenPose | None, now: float, limits: Limits, what: str) -> str | None:
    """Why the arm's position is unknown, so nothing may move it, or None when a fresh pose arrived."""
    if pose is None:
        return f"no pose has arrived, so {what}'s position is unknown"
    if now - pose.at > limits.max_pose_age_s:
        return f"the newest pose is older than {limits.max_pose_age_s:g} s, so {what}'s position is unknown"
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
        self.tool_goal: MoveTo | None = None
        """The last tool pose sent, while no servo move has come after it."""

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
            self.tool_goal = None
        elif isinstance(command, MoveTo | MoveBy):
            # The arm's kinematics picks new goals for every servo, so the ones sent before mean nothing now.
            self._goals.clear()
            self.tool_goal = command if isinstance(command, MoveTo) else None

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
        self.tool_goal = None

    def _check(self, command: Command) -> None:
        reason = refusal(command, self.limits, self._client.last_pose, time.monotonic())
        if reason is not None:
            raise Refused(reason)
