"""Joint moves and sequences, sent through `SafeArm` as one command per servo, and a stop that works from any thread.

Threading. One `Mover` runs one move at a time, and only the thread running it touches the `SafeArm`. A second
`move` or `play` while one runs raises RuntimeError instead of waiting. `stop` may be called from any thread. It only
raises a flag, and the moving thread sees it within one poll, holds the arm, and returns.
"""

import threading
import time
from dataclasses import dataclass

from odd_nexarm.protocol import MoveServo, PerServo
from odd_nexarm.safety import SETTLED_COUNTS, Refused, SafeArm

from .plan import Step, Target, here, out_of_range, plan

POLL_S = 0.02
SETTLE_TIMEOUT_S = 1.0
"""How long past a move's time to wait for its servos to get there before going on anyway."""


@dataclass(frozen=True)
class _Trip:
    """One servo's move: from `start` toward `move.position` at `move.speed` counts a second, sent at `sent_at`."""

    start: int
    move: MoveServo
    sent_at: float

    def by(self, now: float) -> int:
        """Where the servo should be at `now`, ignoring speeding up, so a little ahead of where it is."""
        distance = self.move.position - self.start
        travelled = min(self.move.speed * (now - self.sent_at), abs(distance))
        return self.start + round(travelled if distance > 0 else -travelled)


class Mover:
    """Moves the arm's joints to target counts over a time, and plays sequences of such moves."""

    def __init__(self, arm: SafeArm) -> None:
        self._arm = arm
        self._stop = threading.Event()
        self._moving = threading.Lock()
        self._starting = threading.Lock()
        """Makes taking `_moving` and clearing `_stop` one step, so a `stop` can't land between them and be wiped."""
        self._trips: list[_Trip] = []
        """The moves of the step running now, so a stop can tell where each servo has got to."""

    def where(self) -> PerServo[int]:
        """Where each servo is, as a count to send it later. Record a pose with this, not with a raw reading.

        See `here` for why a servo near its last goal gives the goal.
        """
        self._arm.poll()
        pose = self._arm.last_pose
        if pose is None:
            raise Refused("no pose has arrived, so where the arm is is unknown")
        return here(pose.pose.positions, self._arm.goals)

    def move(self, target: Target, duration_s: float) -> bool:
        """Move to `target` over `duration_s` seconds. True if it got there, False if `stop` cut it short."""
        return self.play([Step(target, duration_s)])

    def play(self, steps: list[Step]) -> bool:
        """Do each step in order. True if every step finished, False if `stop` cut it short.

        A `Refused` from the safety layer ends the move at once and reaches the caller. Every write before it
        passed the safety checks.
        """
        with self._starting:
            if not self._moving.acquire(blocking=False):
                raise RuntimeError("another move is running, so this one did not start")
            self._stop.clear()
        try:
            for step in steps:
                if not self._go(step.target, step.duration_s) or not self._wait(step.pause_s):
                    now = time.monotonic()
                    self._arm.hold({trip.move.servo: trip.by(now) for trip in self._trips})
                    return False
            return True
        finally:
            self._trips = []
            self._moving.release()

    def stop(self) -> None:
        """Make the running move hold the arm where it is and return False. Does nothing when no move runs."""
        with self._starting:
            self._stop.set()

    def _go(self, target: Target, duration_s: float) -> bool:
        reason = out_of_range(target, self._arm.limits)
        if reason is not None:
            raise Refused(reason)
        start = self.where()
        moves = plan(start, target, duration_s, self._arm.limits)
        self._trips = []
        if self._stop.is_set():
            return False
        for move in moves:
            self._arm.send(move)
            self._trips.append(_Trip(start[move.servo - 1], move, time.monotonic()))
        if not self._wait(duration_s, moves):
            return False
        self._trips = []
        return True

    def _wait(self, seconds: float, moves: list[MoveServo] | None = None) -> bool:
        """Read the arm until `seconds` have passed and every servo in `moves` reads within `SETTLED_COUNTS` of its
        goal, or until `SETTLE_TIMEOUT_S` after that. False if `stop` was called first."""
        started = time.monotonic()
        while not self._stop.is_set():
            self._arm.poll()
            waited = time.monotonic() - started
            if waited >= seconds and (self._arrived(moves or []) or waited >= seconds + SETTLE_TIMEOUT_S):
                return True
            time.sleep(POLL_S)
        return False

    def _arrived(self, moves: list[MoveServo]) -> bool:
        pose = self._arm.last_pose
        if pose is None:
            return False
        positions = pose.pose.positions
        return all(abs(positions[move.servo - 1] - move.position) <= SETTLED_COUNTS for move in moves)
