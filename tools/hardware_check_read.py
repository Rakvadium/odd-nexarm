"""The read-only hardware check. It sends only read commands to the real arm and records every byte.

Read docs/hardware-checks.md first, then run it at the arm:

    uv run python tools/hardware_check_read.py --port COM3
"""

import argparse
from collections import Counter, deque
from datetime import datetime
from pathlib import Path

from odd_nexarm.client import ArmClient
from odd_nexarm.protocol import (
    ChecksumMismatch,
    Inbound,
    Pose,
    Query,
    ReadBattery,
    ReadFirmwareVersion,
    ReadJointPositions,
    ReadPose,
    ReadServoOffset,
    ReadServoPosition,
    Reply,
    Safety,
    TextLine,
    decode_command,
)
from odd_nexarm.transport import RecordingTransport, SerialTransport, Transport

LOG_DIR = Path(__file__).resolve().parent.parent / "logs"
LISTEN_S = 2.0
ASK_TIMEOUT_S = 0.5

ALLOWED = (ReadFirmwareVersion, ReadBattery, ReadJointPositions, ReadPose, ReadServoPosition, ReadServoOffset)
"""The only commands this script may send. `Beep` is class read too, but it is audible, so it is not here."""

INTRO = """\
Read-only hardware check on {port}.

It opens the port with DTR and RTS off, listens for {listen_s} s, then sends read commands one at a time:
firmware version, battery, joint positions, pose, the position of servo 1, and the zero offsets of servos 1 to 6.
Then it listens for {listen_s} s more. It sends nothing that moves the arm or changes a setting, and it refuses to send anything else.
Every byte sent and received is saved under logs/.
"""


class ReadOnlyTransport(Transport):
    """Passes a write on only if it is one whole frame of an `ALLOWED` command whose safety class is read.

    Every byte this script sends goes through `write` here, so no later edit elsewhere can send another command.
    """

    def __init__(self, inner: Transport) -> None:
        self._inner = inner

    def write(self, data: bytes) -> None:
        command = decode_command(data)
        if not isinstance(command, ALLOWED) or command.safety is not Safety.READ:
            raise PermissionError(f"refusing to send {command}, which is not one of this check's read commands")
        self._inner.write(data)

    def read(self) -> bytes:
        return self._inner.read()

    def close(self) -> None:
        self._inner.close()


def ask[R: Reply](client: ArmClient, query: Query[R], seen: list[Inbound]) -> R | None:
    """Ask, print the result, and return the reply, or None after a timeout.

    Adds everything that arrived during the ask to `seen`: first the unmatched items, then the reply.
    """
    already = len(client.unmatched)
    try:
        reply = client.ask(query, timeout_s=ASK_TIMEOUT_S)
    except TimeoutError:
        print(f"  {query}: no reply within {ASK_TIMEOUT_S} s")
        reply = None
    else:
        print(f"  {query}: {reply}")
    seen.extend(list(client.unmatched)[already:])
    if reply is not None:
        seen.append(reply)
    return reply


def show(items: list[Inbound]) -> None:
    for item in items:
        print(f"  text: {item.text}" if isinstance(item, TextLine) else f"  {item}")


def verdict(yes: bool, no: bool, unclear_because: str) -> str:
    return "yes" if yes else "no" if no else f"unclear ({unclear_because})"


def run_check(transport: Transport, log_path: Path, listen_s: float) -> None:
    """Run the whole check over `transport` and save the byte log to `log_path`. Closing `transport` is the
    caller's job."""
    recording = RecordingTransport(transport)
    client = ArmClient(ReadOnlyTransport(recording))
    # No length limit, so the summary judges every item. The check is short, so it cannot grow without end.
    client.unmatched = deque()
    seen: list[Inbound] = []
    try:
        print(f"Listening for {listen_s} s before sending anything.")
        before = client.listen(listen_s)
        seen += before
        show(before)
        print(f"  {sum(isinstance(item, TextLine) for item in before)} text lines, {len(before)} items in all.")

        print("\nAsking, one at a time.")
        firmware = ask(client, ReadFirmwareVersion(), seen)
        battery = ask(client, ReadBattery(), seen)
        joints = ask(client, ReadJointPositions(), seen)
        read_pose_sent_at = len(seen)
        pose = ask(client, ReadPose(), seen)
        servo_1 = ReadServoPosition(servo=1)
        ask(client, servo_1, seen)
        offsets = [ask(client, ReadServoOffset(servo=servo), seen) for servo in range(1, 7)]
        unmatched = list(client.unmatched)
        print(f"Unmatched while asking: {len(unmatched)}")
        for name, count in Counter(type(item).__name__ for item in unmatched).items():
            print(f"  {count} {name}")
        show(unmatched)

        print(f"\nListening for {listen_s} s more, sending nothing.")
        after = client.listen(listen_s)
        seen += after
        show(after)
        print(f"  {len(after)} items arrived unrequested.")

        print()
        print("Joint counts:", " ".join(map(str, joints.positions)) if joints is not None else "no reply")
        print("Zero offsets:", " ".join("?" if reply is None else str(reply.offset) for reply in offsets))

        arm_answered = any(reply is not None for reply in (firmware, battery, joints, pose))
        poses_before_read_pose = sum(isinstance(item, Pose) for item in seen[:read_pose_sent_at])
        poses_since_read_pose = sum(isinstance(item, Pose) for item in seen[read_pose_sent_at:])
        mismatched = any(isinstance(item, ChecksumMismatch) for item in seen)
        print("\nSummary")
        print(
            "  1. Did opening the port reset the board?",
            verdict(
                yes=any(isinstance(item, TextLine) for item in before),
                # The arm streams poses on its own, so poses alone mean the board was already running.
                no=all(isinstance(item, Pose) for item in before),
                unclear_because="items arrived before anything was sent, but none was text or a pose",
            ),
        )
        print(
            "  3. Does the arm send pose frames on its own?",
            verdict(
                yes=poses_before_read_pose > 0 or poses_since_read_pose > 1,
                no=poses_since_read_pose == 0 or pose is not None,
                unclear_because="the only pose came after ReadPose timed out, so it may be a late reply",
            ),
        )
        print(
            "  4. Does the arm pass servo frames to the servo and the reply back?",
            verdict(
                yes=any(servo_1.answered_by(item) is not None for item in seen),
                no=arm_answered,
                unclear_because="no arm command was answered either, so nothing may have got through",
            ),
        )
        print(
            "  5. Do the arm's replies carry a correct checksum?",
            verdict(
                yes=arm_answered and not mismatched,
                no=mismatched and not arm_answered,
                unclear_because="some frames had a bad checksum and others a good one"
                if mismatched
                else "no reply arrived to check",
            ),
        )
    finally:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(recording.log_text(), encoding="utf-8")
        print(f"\nSaved every byte sent and received to {log_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Read-only hardware check. See docs/hardware-checks.md.")
    parser.add_argument("--port", required=True, help="the arm's serial port, such as COM3")
    port: str = parser.parse_args().port
    print(INTRO.format(port=port, listen_s=LISTEN_S))
    if input("Type yes to go on: ").strip() != "yes":
        print("Stopped. The port was not opened.")
        return
    log_path = LOG_DIR / f"hardware-check-read-{datetime.now():%Y%m%d-%H%M%S}.txt"
    with SerialTransport(port) as transport:
        run_check(transport, log_path, LISTEN_S)


if __name__ == "__main__":
    main()
