"""The hold and first-move hardware check. It holds the arm still, then turns the wrist about 2 degrees and back.

Read docs/hardware-checks.md first, then run it at the arm:

    uv run python tools/hardware_check_move.py --port COM3
"""

import argparse
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from hardware_check_read import ALLOWED, LOG_DIR

from odd_nexarm.protocol import (
    Command,
    FactoryReset,
    Frame,
    MoveServo,
    PerServo,
    Pose,
    ReplyReader,
    Safety,
    SetTorque,
    decode_command,
)
from odd_nexarm.safety import CAUTIOUS_LIMITS, HOLD_ACCELERATION, HOLD_SPEED, Refused, SafeArm
from odd_nexarm.transport import RecordingTransport, SerialTransport, Transport

LISTEN_S = 1.0
SETTLE_S = 1.5
TOLERANCE = 3
"""How many counts a servo may read away from where it should be and still pass."""
FIRST_HOLD_SAG = 30
"""How far a servo may settle on the first hold. The real arm's elbow settled 18 counts below its goal."""
WRIST_ROLL = 5
NUDGE = 20
SPEED = 100
ACCELERATION = 20

GUARD_REACH = 25
PAST_RANGE = CAUTIOUS_LIMITS.ranges[WRIST_ROLL - 1][1] + 1
"""One count past the top of the wrist roll's safe range, so the safety layer must refuse a move there."""
GUARD_STEP = max(NUDGE, FIRST_HOLD_SAG) + TOLERANCE
"""The second hold may send a servo back up by its first-hold sag, and the nudge moves servo 5 by `NUDGE`."""
GUARD_MAX_SPEED = 200
GUARD_MAX_ACCELERATION = 50

INTRO = """\
Hold and first-move hardware check on {port}.

Stage 1 opens the port with DTR and RTS off and listens {listen_s} s for the arm's pose. Then it sends a hold,
which tells every servo to stay at the count it reports, and listens {settle_s} s. A loaded joint may settle up to
{first_hold_sag} counts on this first hold. Then it sends the hold again and listens {settle_s} s more to see that
nothing moved. Then it tries three commands the safety layer must refuse, and checks that none of them was sent.

Stage 2 runs only if stage 1 passes, and asks you first. It turns servo 5, the wrist roll, {nudge} counts
(about 2 degrees) and back.

Every byte sent and received is saved under logs/. Keep a hand near the power plug.
"""

STAGE_2 = """\
Stage 2 first reads the arm again, and stops without sending anything if a servo moved more than {tolerance} counts
since the second hold. Then it moves servo 5, the wrist roll, {nudge} counts from where it reads, which is {current} to {target}
if nothing moved, at speed {speed} and acceleration {acceleration}. That twists the gripper about 2 degrees. It waits {settle_s} s,
then moves servo 5 back to {start} the same way and waits {settle_s} s more. No other servo gets a command.
"""


class MoveGuard(Transport):
    """Passes a write on only if it is one whole frame this check may send. It does not trust `SafeArm`.

    That is a read command from the read check's list, or a `MoveServo` to within `GUARD_REACH` counts of that
    servo's count in `start` and within `GUARD_STEP` counts of its count in `newest`, at speed at most
    `GUARD_MAX_SPEED` and acceleration at most `GUARD_MAX_ACCELERATION`. Until `start` is set and a pose has
    arrived, no move passes.

    `newest` is the counts in the newest pose this guard has read itself, so it trusts nothing above it for them.
    """

    def __init__(self, inner: Transport) -> None:
        self._inner = inner
        self._reader = ReplyReader()
        self.start: PerServo[int] | None = None
        self.newest: PerServo[int] | None = None

    def write(self, data: bytes) -> None:
        command = decode_command(data)
        if not self._allows(command):
            raise PermissionError(f"refusing to send {command}, which this check never sends")
        self._inner.write(data)

    def read(self) -> bytes:
        data = self._inner.read()
        for item in self._reader.feed(data):
            if isinstance(item, Pose):
                self.newest = item.positions
        return data

    def close(self) -> None:
        self._inner.close()

    def _allows(self, command: Command | Frame) -> bool:
        if isinstance(command, MoveServo):
            return (
                self.start is not None
                and self.newest is not None
                and abs(command.position - self.start[command.servo - 1]) <= GUARD_REACH
                and abs(command.position - self.newest[command.servo - 1]) <= GUARD_STEP
                and command.speed <= GUARD_MAX_SPEED
                and command.acceleration <= GUARD_MAX_ACCELERATION
            )
        return isinstance(command, ALLOWED) and command.safety is Safety.READ


class NoPose(Exception):
    pass


def listen_for_poses(arm: SafeArm, seconds: float) -> list[PerServo[int]]:
    """Listen for `seconds` and return the counts in every pose that arrived, oldest first. Raises `NoPose` if none
    did."""
    poses = [item.positions for item in arm.listen(seconds) if isinstance(item, Pose)]
    if not poses:
        raise NoPose(f"No pose arrived in {seconds} s, so the check cannot see where the arm is")
    return poses


def row(label: str, values: tuple[int, ...]) -> str:
    return f"  {label:<12}" + "".join(f"{value:6d}" for value in values)


def answer(yes: bool, no_because: str) -> str:
    return "yes" if yes else f"no ({no_because})"


def written(recording: RecordingTransport) -> int:
    """How many writes the recording holds, counting failed ones."""
    return sum(label != "rx" for _, label, _ in recording.entries)


def moved(after: PerServo[int], before: PerServo[int], limit: int) -> list[str]:
    """Each servo that reads more than `limit` counts from `before` in `after`, as "servo 3 moved -18"."""
    return [
        f"servo {servo} moved {now - then:+d}"
        for servo, (now, then) in enumerate(zip(after, before, strict=True), start=1)
        if abs(now - then) > limit
    ]


def hold_and_listen(arm: SafeArm, label: str, before: PerServo[int], settle_s: float) -> PerServo[int]:
    """Send a hold, listen `settle_s`, print the counts and how far each moved from `before`, and return them."""
    arm.hold()
    print(f"Listening {settle_s} s.")
    after = listen_for_poses(arm, settle_s)[-1]
    print(row(label, after))
    print(row("Drift", tuple(now - then for now, then in zip(after, before, strict=True))))
    return after


def stage_1(
    arm: SafeArm, guard: MoveGuard, recording: RecordingTransport, listen_s: float, settle_s: float
) -> tuple[PerServo[int], PerServo[int], str | None]:
    """Hold twice, then try three commands that must be refused. Returns the start counts, the counts after the
    last hold, and why the holds did not keep the arm still, or None if they did."""
    print("Stage 1. Hold.")
    print(f"Listening {listen_s} s before sending anything.")
    start = listen_for_poses(arm, listen_s)[-1]
    guard.start = start
    print(row("Servo", (1, 2, 3, 4, 5, 6)))
    print(row("Start", start))

    print(f"Sending a hold, every servo to its start count at speed {HOLD_SPEED} and acceleration {HOLD_ACCELERATION}.")
    first = hold_and_listen(arm, "After hold 1", start, settle_s)
    print(f"A servo may settle up to {FIRST_HOLD_SAG} counts on the first hold. A loaded joint rests short")
    print("of its goal, and that gap is what holds its weight.")
    held = first
    sagged = moved(first, start, FIRST_HOLD_SAG)
    if sagged:
        why_not = f"on the first hold, {', '.join(sagged)}"
    else:
        print("Sending the hold again. Each servo should stay where the first hold left it.")
        held = hold_and_listen(arm, "After hold 2", first, settle_s)
        drifted = moved(held, first, TOLERANCE)
        why_not = f"on the second hold, {', '.join(drifted)}" if drifted else None

    print("Trying three commands the safety layer must refuse.")
    before = written(recording)
    too_far = MoveServo(servo=WRIST_ROLL, acceleration=ACCELERATION, position=PAST_RANGE, speed=SPEED)
    for command in (too_far, FactoryReset(), SetTorque(on=False)):
        try:
            arm.send(command)
        except Refused as refusal:
            print(f"  Refused {command}, because {refusal}.")
    if written(recording) != before:
        raise RuntimeError("bytes were written for a command the safety layer should have refused")
    print("  Nothing was written for them.")
    return start, held, why_not


def stage_2(arm: SafeArm, start: PerServo[int], held: PerServo[int], settle_s: float) -> tuple[str, str, str]:
    """Read the arm again, then turn the wrist `NUDGE` counts and back to its start. Every answer comes from every
    pose that arrived while servo 5 moved, not from one. Returns the answers to the last three summary questions."""
    print("Stage 2. Tiny move.")
    print(f"Listening {settle_s} s for a fresh pose.")
    now = listen_for_poses(arm, settle_s)[-1]
    print(row("Before move", now))
    since_hold = moved(now, held, TOLERANCE)
    if since_hold:
        reason = ", ".join(since_hold)
        print(f"Stopped, because since the hold {reason}. Nothing more was sent.")
        not_run = f"not run ({reason} after the hold)"
        return not_run, not_run, not_run

    back = start[WRIST_ROLL - 1]
    target = now[WRIST_ROLL - 1] + NUDGE
    print(f"Moving servo 5 to {target}.")
    arm.send(MoveServo(servo=WRIST_ROLL, acceleration=ACCELERATION, position=target, speed=SPEED))
    print(f"Listening {settle_s} s.")
    outbound = listen_for_poses(arm, settle_s)
    closest = min((pose[WRIST_ROLL - 1] for pose in outbound), key=lambda count: abs(count - target))
    print(f"  Servo 5 came closest to its target {target} at {closest}.")

    print(f"Moving servo 5 back to {back}.")
    arm.send(MoveServo(servo=WRIST_ROLL, acceleration=ACCELERATION, position=back, speed=SPEED))
    print(f"Listening {settle_s} s.")
    returning = listen_for_poses(arm, settle_s)
    end = returning[-1][WRIST_ROLL - 1]
    print(f"  Servo 5 ended at {end}. Its start was {back}.")

    furthest = tuple(
        max((pose[index] - now[index] for pose in outbound + returning), key=abs) for index in range(len(now))
    )
    print("The furthest each servo read from its count before the move in any pose while servo 5 moved:")
    print(row("Servo", (1, 2, 3, 4, 5, 6)))
    print(row("Furthest", furthest))

    reached = abs(closest - target) <= TOLERANCE
    strays = [
        f"servo {servo} moved {each:+d}"
        for servo, each in enumerate(furthest, start=1)
        if servo != WRIST_ROLL and abs(each) > TOLERANCE
    ]
    left = abs(furthest[WRIST_ROLL - 1]) > TOLERANCE
    home = abs(end - back) <= TOLERANCE
    print("Stage 2 passed." if reached and not strays and home else "Stage 2 did not pass.")
    return (
        answer(reached, f"servo 5 came no closer to its target {target} than {closest}"),
        answer(not strays, ", ".join(strays)),
        answer(home, f"servo 5 ended at {end}, its start was {back}")
        if left
        else "not shown (servo 5 never left its start)",
    )


def run_check(
    transport: Transport,
    log_path: Path,
    prompt: Callable[[str], str],
    listen_s: float = LISTEN_S,
    settle_s: float = SETTLE_S,
) -> None:
    """Run both stages over `transport`, asking `prompt` before stage 2, and save the byte log to `log_path`.
    Closing `transport` is the caller's job."""
    recording = RecordingTransport(transport)
    guard = MoveGuard(recording)
    arm = SafeArm(guard, CAUTIOUS_LIMITS)
    try:
        start, held, why_not = stage_1(arm, guard, recording, listen_s, settle_s)
        reached = others = returned = "not run (stage 1 did not pass)"
        if why_not is None:
            print("Stage 1 passed.\n")
            print(
                STAGE_2.format(
                    tolerance=TOLERANCE,
                    nudge=NUDGE,
                    current=held[WRIST_ROLL - 1],
                    target=held[WRIST_ROLL - 1] + NUDGE,
                    start=start[WRIST_ROLL - 1],
                    speed=SPEED,
                    acceleration=ACCELERATION,
                    settle_s=settle_s,
                )
            )
            if prompt("Type yes to go on: ").strip() == "yes":
                reached, others, returned = stage_2(arm, start, held, settle_s)
            else:
                print("Stopped before stage 2. Nothing more was sent.")
                reached = others = returned = "not run (you stopped before stage 2)"
        else:
            print("Stage 1 did not pass, so stage 2 does not run.")
        print("\nSummary")
        print("  Did the hold keep the arm still?", answer(why_not is None, why_not or ""))
        print("  Did servo writes reach the servo?", reached)
        print("  Did the other servos stay still?", others)
        print("  Did servo 5 return to its start?", returned)
    except NoPose as error:
        print(f"{error}. Stopped. Nothing more was sent.")
    finally:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(recording.log_text(), encoding="utf-8")
        print(f"\nSaved every byte sent and received to {log_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Hold and first-move hardware check. See docs/hardware-checks.md.")
    parser.add_argument("--port", required=True, help="the arm's serial port, such as COM3")
    port: str = parser.parse_args().port
    print(INTRO.format(port=port, listen_s=LISTEN_S, settle_s=SETTLE_S, first_hold_sag=FIRST_HOLD_SAG, nudge=NUDGE))
    if input("Type yes to go on: ").strip() != "yes":
        print("Stopped. The port was not opened.")
        return
    log_path = LOG_DIR / f"hardware-check-move-{datetime.now():%Y%m%d-%H%M%S}.txt"
    with SerialTransport(port) as transport:
        run_check(transport, log_path, input)


if __name__ == "__main__":
    main()
