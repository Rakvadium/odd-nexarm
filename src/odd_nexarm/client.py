"""Pairs each command with its reply. Knows no command codes; each `Query` says which reply answers it."""

import time
from collections import deque

from odd_nexarm.protocol import Command, Inbound, Query, Reply, ReplyReader, encode
from odd_nexarm.transport import Transport

UNMATCHED_LIMIT = 100


class ArmClient:
    """Talks to the arm over `transport`, through one `ReplyReader` that sees every byte in arrival order.

    Every item `ask` reads that does not answer its query lands in `unmatched`: text lines, checksum mismatches,
    malformed replies, bare frames, and replies nobody asked for. It keeps the newest `UNMATCHED_LIMIT` items and
    drops older ones, so a chatty arm cannot grow it without end. Callers read it or clear it when they like.
    """

    def __init__(self, transport: Transport) -> None:
        self._transport = transport
        self._reader = ReplyReader()
        self.unmatched: deque[Inbound] = deque(maxlen=UNMATCHED_LIMIT)

    def send(self, command: Command) -> None:
        """Write `command` and return without waiting for anything.

        Nothing checks the command here. The safety layer, a later unit, will sit in front of this method. Until it
        exists, only the operator-attended hardware check script may reach the real arm.
        """
        self._transport.write(encode(command))

    def ask[R: Reply](self, query: Query[R], timeout_s: float = 0.5) -> R:
        """Send `query` and return the first item that answers it.

        A reply that arrives after an earlier `ask` gave up still counts, if it is the kind this query takes.
        Raises TimeoutError if no answer arrives within `timeout_s` seconds.
        """
        deadline = time.monotonic() + timeout_s
        self.send(query)
        while time.monotonic() < deadline:
            items = self._reader.feed(self._transport.read())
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
            items += self._reader.feed(self._transport.read())
        return items
