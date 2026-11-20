"""The motion hardware check. It turns the base about 13 degrees and back through the motion layer, then starts a
slow turn and stops it partway.

Read docs/hardware-checks.md first, then run it at the arm:

    uv run python tools/hardware_check_motion.py --port COM3
"""

import argparse
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from hardware_check_move import NoPose, answer, listen_for_poses, moved, row
from hardware_check_read import ALLOWED, LOG_DIR

from odd_nexarm.motion import Mover
from odd_nexarm.protocol import Command, Frame, MoveServo, PerServo, Pose, ReplyReader, Safety, decode_command
from odd_nexarm.safety import CAUTIOUS_LIMITS, Refused, SafeArm
from odd_nexarm.transport import RecordingTransport, SerialTransport, Transport

BASE = 1
TURN = 150
"""About 13 degrees, at about 11.4 counts a degree. The motion layer sends it as one write."""
REACHED = 8
"""How many counts the base may read from its target and still count as there. On the real arm on 2026-10-26 it
stopped 5 short of a target and 6 past its start on the way back, so 5 was too tight."""
STILL = 3
"""How many counts a servo may read from where it was and still count as still."""
FIRST_HOLD_SAG = 30
"""How far a servo may settle on the first hold. The real arm's elbow settled 18 counts below its goal."""

GUARD_REACH: PerServo[int] = (TURN + 10, 33, 33, 33, 33, 33)
"""How far each servo may be sent from its start count. Only the base turns. The others may only take a hold."""
GUARD_STEP = TURN + 20
"""The most one write may send a servo from the guard's newest reading. A turn is one write of `TURN` counts from
the base's goal, and the base read up to 6 counts off its goal on the real arm, so 20 to spare."""
GUARD_MAX_SPEED = 200
GUARD_MAX_ACCELERATION = 50


@dataclass(frozen=True)
class Timing:
    """How long each part waits or takes, in seconds. Tests halve them."""

    listen_s: float = 1.0
    settle_s: float = 1.5
    turn_s: float = 2.0
    pause_s: float = 1.0
    slow_s: float = 4.0
    stop_after_s: float = 1.0


REAL = Timing()

INTRO = """\
Motion hardware check on {port}.

It opens the port with DTR and RTS off and listens {t.listen_s} s for the arm's pose. Then it sends a hold and listens
{t.settle_s} s. If a servo settles more than {first_hold_sag} counts, it stops there.

Part 1 turns the base, servo 1, {turn} counts (about 13 degrees) over {t.turn_s} s, waits {t.pause_s} s, and turns it
back over {t.turn_s} s. The motion layer sends each turn as one command.

Part 2 starts a slow turn of the base, {turn} counts over {t.slow_s} s, and stops it from another thread after
{t.stop_after_s} s. The base should stop partway and stay there. Then it turns the base back over {t.turn_s} s.

No other servo gets anything but a hold. Every byte sent and received is saved under logs/. Keep a hand near the
power plug.
"""


class MotionGuard(Transport):
    """Passes a write on only if it is one whole frame this check may send. It does not trust `SafeArm` or `Mover`.

    That is a read command from the read check's list, or a `MoveServo` to within that servo's `GUARD_REACH` of its
    count in `start` and within `GUARD_STEP` of its count in the newest pose this guard read, at speed at most
    `GUARD_MAX_SPEED` and acceleration at most `GUARD_MAX_ACCELERATION`. Until `start` is set and a pose has
    arrived, no move passes.

    It reads the poses itself, from the bytes that pass through it, and keeps every one in `poses`, so the check's
    answers come from every pose, not from what the layers above report. Every move it passes lands in `sent`.
    """

    def __init__(self, inner: Transport) -> None:
        self._inner = inner
        self._reader = ReplyReader()
        self.start: PerServo[int] | None = None
        self.poses: list[PerServo[int]] = []
        self.sent: list[MoveServo] = []

    def write(self, data: bytes) -> None:
        command = decode_command(data)
        if not self._allows(command):
            raise PermissionError(f"refusing to send {command}, which this check never sends")
        self._inner.write(data)
        if isinstance(command, MoveServo):
            self.sent.append(command)

    def read(self) -> bytes:
        data = self._inner.read()
        self.poses += [item.positions for item in self._reader.feed(data) if isinstance(item, Pose)]
        return data

    def close(self) -> None:
        self._inner.close()

    def _allows(self, command: Command | Frame) -> bool:
        if isinstance(command, MoveServo):
            index = command.servo - 1
            return (
                self.start is not None
                and bool(self.poses)
                and abs(command.position - self.start[index]) <= GUARD_REACH[index]
                and abs(command.position - self.poses[-1][index]) <= GUARD_STEP
                and command.speed <= GUARD_MAX_SPEED
                and command.acceleration <= GUARD_MAX_ACCELERATION
            )
        return isinstance(command, ALLOWED) and command.safety is Safety.READ


def base_only(count: int) -> tuple[int, None, None, None, None, None]:
    return (count, None, None, None, None, None)


def sent_to_base(guard: MotionGuard, since: int) -> str:
    moves = [move for move in guard.sent[since:] if move.servo == BASE]
    return ", ".join(f"{move.position} at speed {move.speed}" for move in moves) or "nothing"


def turn(arm: SafeArm, mover: Mover, guard: MotionGuard, t: Timing) -> tuple[str, str, str]:
    """Part 1. Turn the base `TURN` counts and back. Returns the answers about the writes, the target, and the
    return."""
    print("Part 1. Turn the base and back.")
    start = mover.where()[BASE - 1]
    target = start + TURN
    print(f"Turning the base from {start} to {target} over {t.turn_s} s.")
    sent, seen = len(guard.sent), len(guard.poses)
    mover.move(base_only(target), t.turn_s)
    writes = sum(move.servo == BASE for move in guard.sent[sent:])
    print(f"  Sent servo 1 to {sent_to_base(guard, sent)}.")
    arm.listen(t.pause_s)
    closest = min((pose[BASE - 1] for pose in guard.poses[seen:]), key=lambda count: abs(count - target))
    print(f"  The base came closest to its target {target} at {closest}.")

    print(f"Turning the base back to {start} over {t.turn_s} s.")
    sent = len(guard.sent)
    mover.move(base_only(start), t.turn_s)
    print(f"  Sent servo 1 to {sent_to_base(guard, sent)}.")
    arm.listen(t.pause_s)
    end = guard.poses[-1][BASE - 1]
    print(f"  The base ended at {end}. Its start was {start}.")
    return (
        answer(writes == 1, f"the turn went out in {writes} writes"),
        answer(abs(closest - target) <= REACHED, f"the base came no closer to its target {target} than {closest}"),
        answer(abs(end - start) <= REACHED, f"the base ended at {end}, its start was {start}"),
    )


def stop_partway(arm: SafeArm, mover: Mover, guard: MotionGuard, t: Timing) -> tuple[str, str]:
    """Part 2. Start a slow turn, stop it from another thread, and watch the base stay. Then turn it back. Returns
    the answers about where it stopped and whether it stayed."""
    print("Part 2. Stop a slow turn partway.")
    start = mover.where()[BASE - 1]
    target = start + TURN
    print(f"Turning the base from {start} to {target} over {t.slow_s} s, and stopping it after {t.stop_after_s} s.")
    sent = len(guard.sent)
    stopper = threading.Timer(t.stop_after_s, mover.stop)
    stopper.start()
    try:
        finished = mover.move(base_only(target), t.slow_s)
    finally:
        stopper.cancel()
    print(f"  Sent servo 1 to {sent_to_base(guard, sent)}.")
    print(f"  The move {'finished before the stop' if finished else 'stopped and sent a hold'}.")
    print(f"Listening {t.settle_s} s while the hold settles.")
    stopped = listen_for_poses(arm, t.settle_s)[-1][BASE - 1]
    print(f"  The base stopped at {stopped}.")
    print(f"Listening {t.settle_s} s more.")
    after = [pose[BASE - 1] for pose in listen_for_poses(arm, t.settle_s)]
    furthest = max((count - stopped for count in after), key=abs)
    print(f"  The furthest the base read from {stopped} since is {furthest:+d}.")

    print(f"Turning the base back to {start} over {t.turn_s} s.")
    mover.move(base_only(start), t.turn_s)
    arm.listen(t.pause_s)
    print(f"  The base ended at {guard.poses[-1][BASE - 1]}.")
    partway = not finished and start + REACHED < stopped < target - REACHED
    return (
        answer(partway, f"the move {'finished' if finished else 'stopped'} and the base stopped at {stopped}"),
        answer(abs(furthest) <= STILL, f"the base moved {furthest:+d} after the stop"),
    )


def run_check(transport: Transport, log_path: Path, t: Timing = REAL) -> None:
    """Hold, then run both parts over `transport`, and save the byte log to `log_path`. Closing `transport` is the
    caller's job."""
    recording = RecordingTransport(transport)
    guard = MotionGuard(recording)
    arm = SafeArm(guard, CAUTIOUS_LIMITS)
    mover = Mover(arm)
    not_run = "not run (the check stopped before it)"
    one_write = reached = returned = partway = stayed = others = not_run
    why_not: str | None = "it did not run"
    try:
        print(f"Listening {t.listen_s} s before sending anything.")
        start = listen_for_poses(arm, t.listen_s)[-1]
        guard.start = start
        print(row("Servo", (1, 2, 3, 4, 5, 6)))
        print(row("Start", start))
        print("Sending a hold.")
        arm.hold()
        held = listen_for_poses(arm, t.settle_s)[-1]
        print(row("After hold", held))
        sagged = moved(held, start, FIRST_HOLD_SAG)
        why_not = f"on the hold, {', '.join(sagged)}" if sagged else None
        if why_not is None:
            seen = len(guard.poses)
            one_write, reached, returned = turn(arm, mover, guard, t)
            partway, stayed = stop_partway(arm, mover, guard, t)
            furthest = tuple(
                max((pose[index] - held[index] for pose in guard.poses[seen:]), key=abs) for index in range(6)
            )
            print("The furthest each servo read from its count after the hold in any pose during both parts:")
            print(row("Servo", (1, 2, 3, 4, 5, 6)))
            print(row("Furthest", furthest))
            strays = [
                f"servo {servo} moved {each:+d}"
                for servo, each in enumerate(furthest, start=1)
                if servo != BASE and abs(each) > STILL
            ]
            others = answer(not strays, ", ".join(strays))
        else:
            print("The hold did not keep the arm still, so neither part runs.")
    except NoPose as error:
        print(f"{error}. Stopped. Nothing more was sent.")
    except Refused as refusal:
        print(f"The safety layer refused a command, because {refusal}. Stopped. Nothing more was sent.")
    except PermissionError as error:
        print(f"This check's own guard stopped a write the safety layer allowed, {error}. Stopped.")
    finally:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(recording.log_text(), encoding="utf-8")
    print("\nSummary")
    print("  Did the hold keep the arm still?", answer(why_not is None, why_not or ""))
    print("  Did the turn go out as one write?", one_write)
    print("  Did the base reach its target?", reached)
    print("  Did the base return to its start?", returned)
    print("  Did stop end the slow turn partway?", partway)
    print("  Did the base stay still after the stop?", stayed)
    print("  Did the other servos stay still?", others)
    print(f"\nSaved every byte sent and received to {log_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Motion hardware check. See docs/hardware-checks.md.")
    parser.add_argument("--port", required=True, help="the arm's serial port, such as COM3")
    port: str = parser.parse_args().port
    print(INTRO.format(port=port, t=REAL, first_hold_sag=FIRST_HOLD_SAG, turn=TURN))
    if input("Type yes to go on: ").strip() != "yes":
        print("Stopped. The port was not opened.")
        return
    log_path = LOG_DIR / f"hardware-check-motion-{datetime.now():%Y%m%d-%H%M%S}.txt"
    with SerialTransport(port) as transport:
        run_check(transport, log_path)


if __name__ == "__main__":
    main()
