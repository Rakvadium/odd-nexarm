"""The read-only hardware check. It sends five read commands to the real arm and records every byte.

Read docs/hardware-checks.md first, then run it at the arm:

    uv run python tools/hardware_check_read.py --port COM3
"""

import argparse
from collections import Counter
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

ALLOWED = (ReadFirmwareVersion, ReadBattery, ReadJointPositions, ReadPose, ReadServoPosition)
"""The only commands this script may send. `Beep` is class read too, but it is audible, so it is not here."""

INTRO = """\
Read-only hardware check on {port}.

It opens the port with DTR and RTS off, listens for {listen_s} s, then sends five read commands one at a time:
firmware version, battery, joint positions, pose, and the position of servo 1. Then it listens for {listen_s} s
more. It sends nothing that moves the arm or changes a setting, and it refuses to send anything else.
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


def ask[R: Reply](client: ArmClient, query: Query[R]) -> R | None:
    """Ask, print the result, and return the reply, or None after a timeout."""
    try:
        reply = client.ask(query, timeout_s=ASK_TIMEOUT_S)
    except TimeoutError:
        print(f"  {query}: no reply within {ASK_TIMEOUT_S} s")
        return None
    print(f"  {query}: {reply}")
    return reply


def show(items: list[Inbound]) -> None:
    for item in items:
        print(f"  text: {item.text}" if isinstance(item, TextLine) else f"  {item}")


def verdict(yes: bool, no: bool) -> str:
    return "yes" if yes else "no" if no else "unclear"


def run_check(transport: Transport, log_path: Path, listen_s: float) -> None:
    """Run the whole check over `transport` and save the byte log to `log_path`. Closing `transport` is the
    caller's job."""
    recording = RecordingTransport(transport)
    client = ArmClient(ReadOnlyTransport(recording))
    try:
        print(f"Listening for {listen_s} s before sending anything.")
        before = client.listen(listen_s)
        show(before)
        print(f"  {sum(isinstance(item, TextLine) for item in before)} text lines, {len(before)} items in all.")

        print("\nAsking, one at a time.")
        firmware = ask(client, ReadFirmwareVersion())
        battery = ask(client, ReadBattery())
        joints = ask(client, ReadJointPositions())
        pose = ask(client, ReadPose())
        servo = ask(client, ReadServoPosition(servo=1))
        unmatched = list(client.unmatched)
        print(f"Unmatched while asking: {len(unmatched)}")
        for name, count in Counter(type(item).__name__ for item in unmatched).items():
            print(f"  {count} {name}")
        show(unmatched)

        print(f"\nListening for {listen_s} s more, sending nothing.")
        after = client.listen(listen_s)
        show(after)
        print(f"  {len(after)} items arrived unrequested.")

        print()
        print("Joint counts:", " ".join(map(str, joints.positions)) if joints is not None else "no reply")

        arm_answered = any(reply is not None for reply in (firmware, battery, joints, pose))
        mismatched = any(isinstance(item, ChecksumMismatch) for item in unmatched)
        print("\nSummary")
        print(
            "  1. Did opening the port reset the board?",
            verdict(yes=any(isinstance(item, TextLine) for item in before), no=not before),
        )
        print(
            "  3. Does the arm send pose frames on its own?",
            verdict(
                yes=any(isinstance(item, Pose) for item in after),
                no=all(isinstance(item, TextLine) for item in after),
            ),
        )
        print(
            "  4. Does the arm pass servo frames to the servo and the reply back?",
            verdict(yes=servo is not None, no=arm_answered),
        )
        print(
            "  5. Do the arm's replies carry a correct checksum?",
            verdict(yes=arm_answered and not mismatched, no=mismatched and not arm_answered),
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
