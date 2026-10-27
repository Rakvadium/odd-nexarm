"""Pairs each command with its reply. Knows no command codes; each `Query` says which reply answers it."""

import time
from collections import deque
from typing import NamedTuple

from odd_nexarm.protocol import Command, Inbound, Pose, Query, Reply, ReplyReader, encode
from odd_nexarm.transport import Transport

UNMATCHED_LIMIT = 100


class SeenPose(NamedTuple):
    pose: Pose
    at: float
    """`time.monotonic()` when the read that brought it returned."""


class ArmClient:
    """Talks to the arm over `transport`, through one `ReplyReader` that sees every byte in arrival order.

    Every item `ask` reads that does not answer its query lands in `unmatched`: text lines, checksum mismatches,
    malformed replies, bare frames, replies nobody asked for, and the poses the arm streams. It keeps the newest
    `UNMATCHED_LIMIT` items and drops older ones, so a chatty arm cannot grow it without end. Callers read it or
    clear it when they like.

    Every read, from `ask`, `listen`, or `poll`, also updates `last_pose`.
    """

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._reader = ReplyReader()
        self._last_pose: SeenPose | None = None
        self.unmatched: deque[Inbound] = deque(maxlen=UNMATCHED_LIMIT)

    @property
    def last_pose(self) -> SeenPose | None:
        """The newest `Pose` read so far and when it arrived, or None before the first one."""
        return self._last_pose

    def send(self, command: Command) -> None:
        """Write `command` and return without waiting for anything.

        Nothing checks the command here. `SafeArm` in `odd_nexarm.safety` checks every command before it calls
        this, and ruff bans importing this module anywhere above the safety layer.
        """
        self._transport.write(encode(command))

    def ask[R: Reply](self, query: Query[R], timeout_s: float = 0.5) -> R:
        """Send `query` and return the first item that answers it.

        Everything already waiting is read into `unmatched` before the send, so nothing that arrived earlier can
        answer the query. A late reply to an earlier `ask` lands there too. Raises TimeoutError if no answer arrives
        within `timeout_s` seconds.
        """
        self.unmatched.extend(self.poll())
        deadline = time.monotonic() + timeout_s
        self.send(query)
        while time.monotonic() < deadline:
            items = self._read()
            for index, item in enumerate(items):
                answer = query.answered_by(item)
                if answer is not None:
                    self.unmatched.extend(items[index + 1 :])
                    return answer
                self.unmatched.append(item)
        raise TimeoutError(f"no reply to {query} within {timeout_s} s")

    def listen(self, seconds: float) -> list[Inbound]:
        """Read for `seconds` without sending, and return everything that arrived."""
        deadline = time.monotonic() + seconds
        items: list[Inbound] = []
        while time.monotonic() < deadline:
            items += self._read()
        return items

    def poll(self) -> list[Inbound]:
        """Read until a read returns nothing, and return everything that arrived.

        It waits only as long as the transport's short read timeout once the bytes stop.
        """
        items: list[Inbound] = []
        while chunk := self._transport.read():
            items += self._feed(chunk)
        return items

    def _read(self) -> list[Inbound]:
        return self._feed(self._transport.read())

    def _feed(self, chunk: bytes) -> list[Inbound]:
        items = self._reader.feed(chunk)
        poses = [item for item in items if isinstance(item, Pose)]
        if poses:
            self._last_pose = SeenPose(poses[-1], time.monotonic())
        return items
