"""Timed keyframes the arm glides through, sent a little at a time. Pure, with no I/O or clocks.

A `Trajectory` is a list of keyframes, each a time and where to be by then: servo counts (`JointKey`) or a tool pose
for the arm's own kinematics (`ToolKey`). One keyframe is a plain move. Several make one fluid motion, because a
`Curve` joins them with smooth velocity instead of stopping at each.

A `Player` turns a trajectory into commands, one `step` at a time. The web session calls `step` every poll and sends
what it returns. For joints it sends each moving servo a goal a moment ahead on the curve, `LEAD_S`, at most every
`SEND_EVERY_S`, as the live drive does. The servo trails its goal and its own controller brakes into it, so it moves
smoothly and stops where the curve ends. For a tool pose it sends `MoveTo` along the curve, as Hiwonder's coordinate
pad sends small steps while held.

A new trajectory may replace a running one at any time. `Player.carry` gives the new one each servo's position and
velocity on the old curve, so the arm flows from one into the other without stopping.
"""

import math
from dataclasses import dataclass, field
from itertools import pairwise

from odd_nexarm.protocol import MoveServo, MoveTo, PerServo, Pose
from odd_nexarm.safety import SETTLED_COUNTS, Limits

from .curve import Curve
from .plan import MIN_SPEED, SPEED_HEADROOM, Target, out_of_range, per_servo

JOINTS = ("base", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper")
"""The name of each servo, servo 1 first."""
TOOL_FIELDS = ("x", "y", "z", "pitch", "roll", "claw")
"""The fields of a tool pose, in the order `ToolKey.target` takes them: mm, mm, mm, degrees, degrees, claw."""

type ToolTarget = tuple[float | None, float | None, float | None, float | None, float | None, float | None]
"""A tool pose to go to, in `TOOL_FIELDS` order. None keeps that field where it is."""
type Carry = dict[int, tuple[float, float]]
"""Each servo's position and velocity on a running curve, by servo number."""

LEAD_S = 0.1
"""How far ahead on the curve each servo's goal is, so the servo, which trails its goal, keeps to time."""
SEND_EVERY_S = 0.05
"""The shortest time between two goals for one servo, as the live drive and Hiwonder's sliders send them."""
ACCELERATION = 100
"""The acceleration every trajectory goal goes out with, Hiwonder's default. The curve itself is smooth, so the
servo only needs enough to follow it."""
TOOL_SEND_EVERY_S = 0.1
"""How often a tool pose goes out along a curve. Each `MoveTo` asks the arm to get there in this long."""
SETTLE_TIMEOUT_S = 1.0
"""How long past its end a joint trajectory waits for its servos to read near their last goals."""
TOOL_SETTLE_S = 0.3
"""How long past its end a tool trajectory waits. The arm's kinematics gives no goals to compare readings with."""
MAX_DURATION_S = 600.0
MISSED_MM = 15
"""A tool motion that ends further than this from its target says so. The real arm sags up to about 25 mm low when
reaching far out, and a target out of reach leaves the arm where it was."""
MISSED_COUNTS = 100
"""A joint motion with a servo further than this from its target says so. Something may be pushing back."""
TOOL_SETTLED_MM = 30
TOOL_SETTLED_DEGREES = 10
"""A tool that reads this close to the last tool pose sent rests at that pose. The arm sags under its own weight, up
to about 15 mm low on the real arm, so a tool run starts from the pose sent, not the one read. Starting from the
reading would let the arm sag again on every move."""


@dataclass(frozen=True)
class JointKey:
    """Have each servo at `target` by `at_s` seconds after the trajectory starts. None keeps a servo where the
    keyframe before left it."""

    at_s: float
    target: Target


@dataclass(frozen=True)
class ToolKey:
    """Have the tool at `target` by `at_s` seconds, by the arm's own kinematics."""

    at_s: float
    target: ToolTarget


type Key = JointKey | ToolKey


@dataclass(frozen=True)
class Trajectory:
    """Keyframes in time order. With `relative`, each value is an amount to add to where that servo or tool field
    was when its run of keyframes began, instead of a place to go."""

    keys: tuple[Key, ...]
    relative: bool = False

    def __post_init__(self) -> None:
        times = [key.at_s for key in self.keys]
        if not times:
            raise ValueError("a trajectory needs at least one keyframe")
        if times[0] <= 0 or any(b <= a for a, b in pairwise(times)):
            raise ValueError(f"keyframe times must be over 0 s and go up, not {times}")
        if times[-1] > MAX_DURATION_S:
            raise ValueError(f"a trajectory may last at most {MAX_DURATION_S:g} s, not {times[-1]:g} s")

    @property
    def end_s(self) -> float:
        return self.keys[-1].at_s


@dataclass
class _Joints:
    """A run of `JointKey`s from `start_s`, as a curve over the servos it moves."""

    start_s: float
    servos: list[int]
    curve: Curve
    goals: dict[int, int]
    """The last goal sent to each servo, starting where it was."""
    sent_at: dict[int, float] = field(default_factory=dict[int, float])

    @property
    def finals(self) -> dict[int, int]:
        return {servo: round(count) for servo, count in zip(self.servos, self.curve.points[-1], strict=True)}


@dataclass
class _Tool:
    """A run of `ToolKey`s from `start_s`, as a curve over the six tool fields."""

    start_s: float
    curve: Curve
    sent_at: float = -math.inf
    sent_end: bool = False


class Player:
    """Plays one trajectory that started at `started_at`, a `time.monotonic()` time.

    `carry` is the motion of a trajectory this one replaces, from its `carry`, so the first run of joint keyframes
    starts from there instead of from where the servos rest.
    """

    def __init__(self, trajectory: Trajectory, started_at: float, limits: Limits, carry: Carry | None = None) -> None:
        self.trajectory = trajectory
        self._started_at = started_at
        self._limits = limits
        self._carry = carry or {}
        self._runs = _split(trajectory.keys)
        self._run: _Joints | _Tool | None = None
        self._next = 0
        """The index in `_runs` of the run to start next."""
        self.done = False
        if not trajectory.relative:
            for key in trajectory.keys:
                if isinstance(key, JointKey) and (reason := out_of_range(key.target, limits)):
                    raise ValueError(reason)

    def step(
        self, now: float, where: PerServo[int], pose: Pose, tool_goal: MoveTo | None = None
    ) -> list[MoveServo | MoveTo]:
        """The commands to send at `now`. `where` is where each servo rests, as `Mover.where` gives it, `pose` is the
        newest pose, and `tool_goal` the last tool pose sent, as `SafeArm.tool_goal` keeps it. Sets `done` once the
        last keyframe is sent and the arm has got there or timed out."""
        t = now - self._started_at
        commands: list[MoveServo | MoveTo] = []
        while self._next < len(self._runs) and t >= self._runs[self._next][0]:
            if self._run is not None:
                commands += self._finish(self._run)
            start_s, keys = self._runs[self._next]
            self._run = self._start_run(start_s, keys, where, settled_tool(pose, tool_goal))
            self._next += 1
            self._carry = {}
        run = self._run
        if run is None:
            return commands
        if isinstance(run, _Joints):
            commands += self._joint_goals(run, t - run.start_s, now)
        else:
            commands += self._tool_goal(run, t - run.start_s, now)
        if self._next == len(self._runs) and t >= self.trajectory.end_s:
            self.done = self._arrived(run, where, pose.positions, t - self.trajectory.end_s)
        return commands

    def carry(self, now: float) -> Carry:
        """Each moving servo's position and velocity on the curve at `now`, for a trajectory that replaces this one.
        Empty while a tool run plays, or before the first run starts."""
        run = self._run
        if not isinstance(run, _Joints):
            return {}
        positions, velocities = run.curve.at(now - self._started_at - run.start_s)
        return {servo: (p, v) for servo, p, v in zip(run.servos, positions, velocities, strict=True)}

    def miss(self, pose: Pose) -> str:
        """Words about how far the last run ended from its target, or "" when it got close. `pose` is the newest."""
        run = self._run
        if isinstance(run, _Tool):
            x, y, z = run.curve.points[-1][:3]
            off = math.dist((x, y, z), (pose.x, pose.y, pose.z))
            if off <= MISSED_MM:
                return ""
            return (
                f"the tool ended {off:.0f} mm from its target, at x {pose.x}, y {pose.y}, z {pose.z} instead of "
                f"x {x:.0f}, y {y:.0f}, z {z:.0f}. It may be out of reach, blocked, or sagging under its weight."
            )
        if isinstance(run, _Joints):
            missed = [
                f"{JOINTS[n - 1]} reads {pose.positions[n - 1]}, {abs(goal - pose.positions[n - 1])} from its target {goal}"
                for n, goal in run.finals.items()
                if abs(goal - pose.positions[n - 1]) > MISSED_COUNTS
            ]
            if missed:
                return "; ".join(missed) + ". Something may be in the way or holding it back."
        return ""

    def _start_run(self, start_s: float, keys: list[Key], where: PerServo[int], tool: list[float]) -> _Joints | _Tool:
        times = (0.0, *(key.at_s - start_s for key in keys))
        if isinstance(keys[0], JointKey):
            joint_keys = [key for key in keys if isinstance(key, JointKey)]
            servos = [n for n in range(1, 7) if any(key.target[n - 1] is not None for key in joint_keys)]
            start = [self._carry[n][0] if n in self._carry else float(where[n - 1]) for n in servos]
            points = _fill(start, [[key.target[n - 1] for n in servos] for key in joint_keys], self.trajectory.relative)
            for key_points in points[1:]:
                counts = dict(zip(servos, key_points, strict=True))
                target = per_servo(round(counts[n]) if n in counts else None for n in range(1, 7))
                if reason := out_of_range(target, self._limits):
                    raise ValueError(reason)
            velocity = tuple(self._carry[n][1] if n in self._carry else 0.0 for n in servos)
            curve = Curve(times, tuple(tuple(p) for p in points), velocity)
            return _Joints(start_s, servos, curve, {n: round(p) for n, p in zip(servos, start, strict=True)})
        tool_keys = [key for key in keys if isinstance(key, ToolKey)]
        points = _fill(tool, [list(key.target) for key in tool_keys], self.trajectory.relative)
        return _Tool(start_s, Curve(times, tuple(tuple(p) for p in points), (0.0,) * 6))

    def _joint_goals(self, run: _Joints, t: float, now: float) -> list[MoveServo | MoveTo]:
        ahead = min(t + LEAD_S, run.curve.end_s)
        positions, velocities = run.curve.at(ahead)
        here, _ = run.curve.at(t)
        commands: list[MoveServo | MoveTo] = []
        for servo, position, velocity, now_at in zip(run.servos, positions, velocities, here, strict=True):
            low, high = self._limits.ranges[servo - 1]
            goal = min(max(round(position), low), high)
            last_s = run.sent_at.get(servo, -math.inf)
            if goal == run.goals[servo] or (now - last_s < SEND_EVERY_S and ahead < run.curve.end_s):
                continue
            needed = max(abs(velocity), abs(goal - now_at) / LEAD_S) * SPEED_HEADROOM
            speed = min(max(math.ceil(needed), MIN_SPEED), self._limits.max_speed)
            commands.append(MoveServo(servo=servo, acceleration=ACCELERATION, position=goal, speed=speed))
            run.goals[servo], run.sent_at[servo] = goal, now
        return commands

    def _tool_goal(self, run: _Tool, t: float, now: float) -> list[MoveServo | MoveTo]:
        if run.sent_end or now - run.sent_at < TOOL_SEND_EVERY_S:
            return []
        ahead = min(t + TOOL_SEND_EVERY_S, run.curve.end_s)
        positions, _ = run.curve.at(ahead)
        run.sent_at, run.sent_end = now, ahead >= run.curve.end_s
        return [_move_to(positions, max(round((ahead - t) * 1000), 1))]

    def _finish(self, run: _Joints | _Tool) -> list[MoveServo | MoveTo]:
        """Any last goals a run still owes before the next run takes over."""
        if isinstance(run, _Joints):
            return self._joint_goals(run, run.curve.end_s, math.inf)
        if not run.sent_end:
            run.sent_end = True
            return [_move_to(run.curve.points[-1], round(TOOL_SEND_EVERY_S * 1000))]
        return []

    def _arrived(self, run: _Joints | _Tool, where: PerServo[int], reading: PerServo[int], late_s: float) -> bool:
        if isinstance(run, _Tool):
            return late_s >= TOOL_SETTLE_S
        if late_s >= SETTLE_TIMEOUT_S:
            return True
        return all(abs(reading[n - 1] - goal) <= SETTLED_COUNTS for n, goal in run.finals.items())


def settled_tool(pose: Pose, goal: MoveTo | None) -> list[float]:
    """Where the tool is, in `TOOL_FIELDS` order, as a pose to send it: `goal` if `pose` reads within
    `TOOL_SETTLED_MM` and `TOOL_SETTLED_DEGREES` of it, else `pose`."""
    read = [float(pose.x), float(pose.y), float(pose.z), pose.pitch, float(pose.roll), float(pose.claw)]
    if goal is None:
        return read
    sent = [float(goal.x), float(goal.y), float(goal.z), goal.pitch, float(goal.roll), float(goal.claw)]
    near = [TOOL_SETTLED_MM] * 3 + [TOOL_SETTLED_DEGREES] * 3
    if all(abs(r - s) <= n for r, s, n in zip(read, sent, near, strict=True)):
        return sent
    return read


def _split(keys: tuple[Key, ...]) -> list[tuple[float, list[Key]]]:
    """Each run of keyframes of one kind, with the time it starts: the time of the keyframe before it, or 0."""
    runs: list[tuple[float, list[Key]]] = []
    start_s = 0.0
    for key in keys:
        if runs and type(runs[-1][1][0]) is type(key):
            runs[-1][1].append(key)
        else:
            runs.append((start_s, [key]))
        start_s = key.at_s
    return runs


def _fill(start: list[float], targets: list[list[float | None]], relative: bool) -> list[list[float]]:
    """`start`, then each target with every None filled from the point before it. With `relative`, each value is
    added to `start` instead."""
    points = [start]
    for target in targets:
        before = points[-1]
        points.append(
            [
                (s + value if relative else value) if value is not None else b
                for s, b, value in zip(start, before, target, strict=True)
            ]
        )
    return points


def _move_to(pose: tuple[float, ...] | list[float], time_ms: int) -> MoveTo:
    x, y, z, pitch, roll, claw = pose
    return MoveTo(
        pitch=round(pitch, 1), x=round(x), y=round(y), z=round(z), roll=round(roll), claw=round(claw), time_ms=time_ms
    )
