"""One arm for the whole life of the web server, driven from one worker thread.

Threading. `SafeArm` is not thread-safe, so only the worker thread touches it. The worker polls the arm, runs one
job at a time, and publishes a new `State` after every poll that brought a pose. Request threads only queue a job
and wait for its answer. `stop` is the one exception: it calls `Mover.stop()` straight away from the request
thread, which only raises a flag the worker sees. `drive` is another: it only swaps in a new velocity, and starts
a drive job when none runs. `play` is the last: it only swaps in a new trajectory, and starts a trajectory job when
none runs, so a trajectory replaces a running one mid-motion instead of waiting for it.

The session lasts as long as the server, so `SafeArm.goals` lasts too. A move starts from the goals the last move
left, which is what keeps a sagging elbow from dropping again on every move.
"""

import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from typing import cast

from odd_nexarm.motion import Library, Mover, Step, Target
from odd_nexarm.motion.drive import NO_PUSHES, Pushes, Velocity, drive_step
from odd_nexarm.motion.plan import here, out_of_range, per_servo
from odd_nexarm.motion.trajectory import JointKey, Player, ToolKey, Trajectory
from odd_nexarm.protocol import Beep, Command, Inbound, MoveTo, PerServo, Pose
from odd_nexarm.safety import Refused, SafeArm, reach_refusal
from odd_nexarm.transport import Transport

IDLE_POLL_S = 0.02
ANSWER_TIMEOUT_S = 5.0
EVENT_LIMIT = 100
DEADMAN_S = 0.3
"""A drive ends when no drive message came for this long, so a page that froze or lost its connection
cannot leave the arm moving. The page sends one every 50 ms while a key is down."""
STILL: Velocity = (0, 0, 0, 0, 0, 0)
ENDINGS = ("finished", "stopped", "replaced", "refused", "error")
"""The event kinds that end a trajectory."""
BEEP_MS = 150
BEEP_HZ = 2000
HOLD_WAIT_S = 1.0
"""How long `play` waits for a hold, such as the one a stop queues, to finish before it gives up as busy."""


class Busy(Exception):
    """A job is already queued or running."""


class Disconnected(Exception):
    """The connection to the arm failed, so nothing more is sent."""


@dataclass(frozen=True)
class State:
    """What the session knows, as one value the worker swaps in whole, so any thread can read it."""

    version: int
    connected: bool
    busy: str | None
    """The name of the job queued or running, or None when idle."""
    pose: Pose | None
    pose_at: float | None
    """`time.monotonic()` when `pose` arrived."""
    goals: PerServo[int | None]


@dataclass(frozen=True)
class Event:
    id: int
    kind: str
    """One of `started`, `finished`, `stopped`, `replaced`, `refused`, `error`, `disconnected`."""
    action: str
    message: str


@dataclass
class Job:
    """Work for the worker thread. `answer` resolves when the job's first command goes out, or when the job ends
    if that comes first, with its result or its error."""

    action: str
    run: Callable[[], object]
    answer: Future[object] = field(default_factory=lambda: Future[object]())


class _WatchedArm(SafeArm):
    """A `SafeArm` that tells the session about each poll and asks it before each send. Both run on the worker.

    `Mover` polls every 20 ms while it moves, so this is how the session publishes poses during a move.
    """

    def __init__(self, transport: Transport, after_poll: Callable[[], None], may_send: Callable[[], bool]) -> None:
        super().__init__(transport)
        self._after_poll = after_poll
        self._may_send = may_send

    def poll(self) -> list[Inbound]:
        items = super().poll()
        self._after_poll()
        return items

    def send(self, command: Command) -> None:
        if self._may_send():
            super().send(command)


class Session:
    """The arm, its `Mover`, and the pose `Library`, shared by every request. Call `start` before use and `close`
    at the end."""

    def __init__(self, transport: Transport, library: Library) -> None:
        self.library = library
        self._transport = transport
        self._arm = _WatchedArm(transport, self._publish, self._may_send)
        self._mover = Mover(self._arm)
        self._lock = threading.Condition()
        """Guards everything below. Waiters on it hear about each new `State` and `Event`."""
        self._state = State(0, True, None, None, None, (None, None, None, None, None, None))
        self._events: deque[Event] = deque(maxlen=EVENT_LIMIT)
        self._waiting: Job | None = None
        self._running: Job | None = None
        self._stopping = False
        """Set by `stop`, cleared when the worker takes the next job. See `_may_send`."""
        self._velocity = STILL
        self._heard_at = 0.0
        """`time.monotonic()` when the newest drive message came."""
        self._released = True
        """False from a `stop` until a drive message with every velocity 0, or a pause of `DEADMAN_S` in the drive
        messages. A key still down when the operator hit stop must not start the arm again, and a key down streams
        a message every 50 ms."""
        self._trajectories = 0
        """How many trajectories `play` has taken, which numbers each one."""
        self._next_trajectory: tuple[int, Trajectory] | None = None
        """The trajectory to play next, from `play`, which the trajectory job takes on its next step."""
        self.listeners: list[Callable[[Event], None]] = []
        """Called with each new event, after it is logged, on whichever thread logged it."""
        self._quit = False
        self._worker = threading.Thread(target=self._work, name="arm-worker", daemon=True)

    def start(self) -> None:
        self._worker.start()

    def close(self) -> None:
        """Stop any move, which holds the arm, then end the worker and close the transport."""
        with self._lock:
            self._quit = True
            self._stopping = True
        self._mover.stop()
        self._worker.join()
        self._transport.close()

    @property
    def state(self) -> State:
        return self._state

    def events_after(self, event_id: int) -> list[Event]:
        with self._lock:
            return [event for event in self._events if event.id > event_id]

    def wait(self, version: int, timeout_s: float) -> State:
        """The state once its version is past `version`, or the current one after `timeout_s`."""
        with self._lock:
            self._lock.wait_for(lambda: self._state.version > version, timeout_s)
            return self._state

    def move(self, target: Target, duration_s: float) -> None:
        self._submit("move", lambda: self._mover.move(target, duration_s))

    def jog(self, servo: int, delta_counts: int, duration_s: float) -> None:
        """Move one servo `delta_counts` from where it is, as `Mover.where` gives it."""

        def run() -> bool:
            here = self._mover.where()
            target = per_servo(count + delta_counts if n == servo else None for n, count in enumerate(here, start=1))
            return self._mover.move(target, duration_s)

        self._submit(f"jog servo {servo}", run)

    def play_pose(self, name: str, duration_s: float) -> None:
        target = self.library.pose(name)
        self._submit(f"pose {name}", lambda: self._mover.move(target, duration_s))

    def play_sequence(self, name: str) -> None:
        steps: list[Step] = self.library.sequence(name)
        self._submit(f"sequence {name}", lambda: self._mover.play(steps))

    def beep(self) -> None:
        """Sound the arm's buzzer once, short and high, such as to mark a moment for a camera that records sound."""
        self._submit("beep", lambda: self._arm.send(Beep(on_ms=BEEP_MS, off_ms=0, count=1, frequency_hz=BEEP_HZ)))

    def hold(self) -> None:
        self._submit("hold", self._arm.hold)

    def record_pose(self, name: str) -> PerServo[int]:
        """Save where the arm is as pose `name`, and return the counts. Overwrites, so check first."""

        def run() -> PerServo[int]:
            counts = self._mover.where()
            self.library.save_pose(name, counts)
            return counts

        return cast(PerServo[int], self._submit(f"record {name}", run))

    def stop(self) -> None:
        """Stop the running move now, from any thread, and drop a queued job. With nothing moving, queue a hold."""
        with self._lock:
            if not self._state.connected:
                return
            self._stopping = True
            self._released = False
            dropped, self._waiting = self._waiting, None
            if self._running is None:
                # Queued under the same lock, so no other request can take the slot between the stop and its hold.
                self._waiting = Job("hold", self._arm.hold)
                self._swap(busy="hold")
        self._mover.stop()
        if dropped is not None:
            _answer(dropped, Refused("stopped before it started"))

    def drive(self, velocity: Velocity) -> None:
        """Drive at `velocity` from now, from any thread. Starts a drive job when idle, and updates the running one.

        All zeros ends the drive, and each servo stops at its last commanded position. Raises Busy while another job
        runs. Raises Refused after a `stop`, until all zeros come or the messages pause for `DEADMAN_S`.
        """
        with self._lock:
            if not self._state.connected:
                raise Disconnected("the arm is disconnected")
            now = time.monotonic()
            paused = now - self._heard_at > DEADMAN_S
            self._velocity, self._heard_at = velocity, now
            busy = self._state.busy
            if not any(velocity) or paused:
                self._released = True
            if not any(velocity):
                return
            if not self._released:
                raise Refused("stopped. Let go of every key, button, and stick to drive again")
            if busy == "drive":
                return
            if busy is not None:
                raise Busy(f"busy with {busy}")
            self._waiting = Job("drive", self._drive)
            self._swap(busy="drive")

    def play(self, trajectory: Trajectory) -> int:
        """Play `trajectory` from now, from any thread, and return its number. It replaces a running trajectory
        mid-motion, carrying on from where that one was and how fast it was going.

        Its events name it `trajectory <number>`. `outcome` waits for the one that ends it. Raises Busy while another
        kind of job runs, and Refused for a keyframe outside a servo's safe range.
        """
        if not trajectory.relative:
            for key in trajectory.keys:
                if isinstance(key, JointKey) and (reason := out_of_range(key.target, self._arm.limits)):
                    raise Refused(reason)
                if isinstance(key, ToolKey) and (reason := self._tool_refusal(key)):
                    raise Refused(reason)
        with self._lock:
            if not self._state.connected:
                raise Disconnected("the arm is disconnected")
            if self._state.busy == "hold":
                self._lock.wait_for(lambda: self._state.busy != "hold", HOLD_WAIT_S)
            busy = self._state.busy
            if busy not in (None, "trajectory"):
                raise Busy(f"busy with {busy}. Stop it first, or wait for it to end")
            self._trajectories += 1
            number = self._trajectories
            self._next_trajectory = (number, trajectory)
            if busy is None:
                self._waiting = Job("trajectory", self._play)
                self._swap(busy="trajectory")
            return number

    def _tool_refusal(self, key: ToolKey) -> str | None:
        """Why the safety layer would refuse `key`, a tool keyframe, with its missing fields filled from the newest
        pose. None if it would not, or if no pose has come yet."""
        seen = self._arm.last_pose
        if seen is None:
            return None
        pose = seen.pose
        x, y, z, pitch, roll, claw = (
            given if given is not None else now
            for given, now in zip(key.target, (pose.x, pose.y, pose.z, pose.pitch, pose.roll, pose.claw), strict=True)
        )
        move = MoveTo(
            pitch=round(pitch, 1), x=round(x), y=round(y), z=round(z), roll=round(roll), claw=round(claw), time_ms=1
        )
        return reach_refusal(move, self._arm.limits)

    def outcome(self, number: int, timeout_s: float) -> Event | None:
        """The event that ended trajectory `number`, waiting up to `timeout_s` for it. None if it has not ended.
        Raises KeyError for a number `play` has not given out."""
        if not 1 <= number <= self._trajectories:
            raise KeyError(f"no trajectory {number}. The newest is {self._trajectories}.")
        action = f"trajectory {number}"

        def ended() -> Event | None:
            return next((e for e in self._events if e.action == action and e.kind in ENDINGS), None)

        with self._lock:
            self._lock.wait_for(lambda: ended() is not None or not self._state.connected, timeout_s)
            return ended()

    def _play(self) -> bool:
        """Play each trajectory `play` hands over, as `Player` says, until the newest one is done or a stop. True
        unless a stop ended it. Runs on the worker.

        A stop sends nothing more, as for a drive, so each servo stops at the last goal it was sent, which is at most
        `LEAD_S` ahead on its curve.
        """
        player: Player | None = None
        number = 0
        while True:
            with self._lock:
                pending, self._next_trajectory = self._next_trajectory, None
                stopping = self._stopping
                finished = pending is None and player is not None and player.done
            if stopping:
                if player is not None and not player.done:
                    self._log("stopped", f"trajectory {number}", "")
                return False
            if finished:
                seen = self._arm.last_pose
                miss = player.miss(seen.pose) if player is not None and seen is not None else ""
                self._log("finished", f"trajectory {number}", miss)
                return True
            self._arm.poll()
            seen = self._arm.last_pose
            if seen is None:
                raise Refused("no pose has arrived, so there is nowhere to start from")
            now = time.monotonic()
            if pending is not None:
                carry = None
                if player is not None and not player.done:
                    carry = player.carry(now)
                    self._log("replaced", f"trajectory {number}", f"by trajectory {pending[0]}")
                number, player = pending[0], None
                self._log("started", f"trajectory {number}", "")
                try:
                    player = Player(pending[1], now, self._arm.limits, carry)
                except ValueError as error:
                    self._log("refused", f"trajectory {number}", str(error))
                    continue
            if player is None or player.done:
                with self._lock:
                    if self._next_trajectory is None:
                        return True
                continue
            try:
                where = here(seen.pose.positions, self._arm.goals)
                for command in player.step(now, where, seen.pose, self._arm.tool_goal):
                    self._arm.send(command)
            except (ValueError, Refused) as error:
                self._log("refused", f"trajectory {number}", str(error))
                player = None
                continue
            time.sleep(IDLE_POLL_S)

    def _drive(self) -> bool:
        """Drive each servo at the newest velocity, as `drive_step` does, until it is all zeros, `DEADMAN_S` passes
        with no drive message, or a stop. Then let go, which sends each pushed servo its last commanded position. True
        unless a stop ended it. Runs on the worker.

        Nothing holds at the end. A hold re-sends goals slower and more gently than the drive sent them, so a servo
        still braking would run past its goal and turn back. A stop sends nothing more, so each servo stops at the
        last goal it was sent, which it is braking into.

        A servo starts from where it is, as `Mover.where` gives it, so a sagging elbow does not drop when a drive
        starts.
        """
        self._arm.poll()
        seen = self._arm.last_pose
        if seen is None:
            raise Refused("no pose has arrived, so there is nowhere to drive from")
        pushes = NO_PUSHES
        while True:
            with self._lock:
                velocity, heard_at, stopping = self._velocity, self._heard_at, self._stopping
            now = time.monotonic()
            if stopping or not any(velocity) or now - heard_at > DEADMAN_S:
                break
            seen = self._arm.last_pose or seen
            pushes = self._drive_step(pushes, velocity, seen.pose.positions, seen.at)
            self._arm.poll()
            time.sleep(IDLE_POLL_S)
        if not stopping:
            seen = self._arm.last_pose or seen
            self._drive_step(pushes, STILL, seen.pose.positions, seen.at)
        return not stopping

    def _drive_step(self, pushes: Pushes, velocity: Velocity, reading: PerServo[int], read_at: float) -> Pushes:
        """Send the moves `drive_step` gives for `velocity` now, from `reading`, the pose that arrived at `read_at`.
        Return the pushes after them."""
        where = here(reading, self._arm.goals)
        pushes, moves = drive_step(pushes, where, reading, read_at, velocity, time.monotonic(), self._arm.limits)
        for move in moves:
            self._arm.send(move)
        return pushes

    def _submit(self, action: str, run: Callable[[], object], wait: bool = True) -> object:
        """Queue a job, then wait for its answer and return it, or raise its error."""
        job = Job(action, run)
        with self._lock:
            if not self._state.connected:
                raise Disconnected("the arm is disconnected")
            if self._state.busy is not None:
                raise Busy(f"busy with {self._state.busy}")
            self._waiting = job
            self._swap(busy=action)
        return job.answer.result(ANSWER_TIMEOUT_S) if wait else None

    def _work(self) -> None:
        """Poll the arm and run jobs until `close`. When it ends for any reason, the session reads disconnected."""
        try:
            while True:
                with self._lock:
                    if self._quit:
                        return
                    job, self._waiting = self._waiting, None
                    self._running = job
                    if job is not None:
                        self._stopping = False
                try:
                    if job is None:
                        self._arm.poll()
                        time.sleep(IDLE_POLL_S)
                    else:
                        self._run(job)
                except OSError as error:
                    self._log("disconnected", job.action if job else "", f"{type(error).__name__}: {error}")
                    if job is not None:
                        _answer(job, Disconnected(f"the arm disconnected: {error}"))
                    return
                if job is not None:
                    with self._lock:
                        self._running = None
                        self._swap(busy=None)
        finally:
            with self._lock:
                self._running = None
                self._swap(connected=False, busy=None)

    def _run(self, job: Job) -> None:
        self._log("started", job.action, "")
        try:
            result = job.run()
        except Refused as error:
            self._log("refused", job.action, str(error))
            _answer(job, error)
        except (ValueError, RuntimeError) as error:
            self._log("error", job.action, str(error))
            _answer(job, error)
        else:
            self._log("stopped" if result is False else "finished", job.action, "")
            _answer(job, result)

    def _may_send(self) -> bool:
        """Whether a `SafeArm.send` may go out. Runs on the worker.

        A `stop` that lands after the worker took a job but before `Mover.play` cleared its stop flag would be
        lost, so a send after a `stop` raises the flag again and is dropped. The move then holds and returns.
        """
        if self._stopping:
            self._mover.stop()
            return False
        job = self._running
        if job is not None and not job.answer.done():
            job.answer.set_result(None)
        return True

    def _publish(self) -> None:
        """Swap in a new state when a poll brought a new pose. Runs on the worker."""
        seen = self._arm.last_pose
        if seen is None or seen.at == self._state.pose_at:
            return
        goals = self._arm.goals
        with self._lock:
            self._swap(pose=seen.pose, pose_at=seen.at, goals=per_servo(goals.get(servo) for servo in range(1, 7)))

    def _swap(self, **changes: object) -> None:
        """Replace the state with `changes` and a new version, and wake every waiter. Call with the lock held."""
        self._state = replace(self._state, version=self._state.version + 1, **changes)
        self._lock.notify_all()

    def _log(self, kind: str, action: str, message: str) -> None:
        with self._lock:
            last = self._events[-1].id if self._events else 0
            event = Event(last + 1, kind, action, message)
            self._events.append(event)
            self._swap()
        for listener in self.listeners:
            listener(event)


def _answer(job: Job, result: object) -> None:
    """Resolve `job.answer` with `result`, or raise it as an error, unless an earlier send already answered."""
    if job.answer.done():
        return
    if isinstance(result, BaseException):
        job.answer.set_exception(result)
    else:
        job.answer.set_result(result)
