"""The frame layout that every message shares, in both directions.

See "One frame layout for everything" in docs/protocol.md. Nothing in this file knows what any command means.
"""

from dataclasses import dataclass
from enum import Enum

HEADER = b"\xff\xff"
ARM_ADDRESS = 0xFF
AT32_ADDRESS = 0x5A

MAX_LENGTH = 64
"""The largest length byte a frame may carry.

The longest frame in docs/protocol.md has length 44 (command 5). A cap keeps the reader from waiting for up to
259 bytes after a false header such as `FF FF FF FF`, while a real reply sits behind it in the buffer.
"""


class Device(Enum):
    """What sits at a frame's address."""

    ARM = "arm"
    """The ESP32 at address FF. Replies can also come from its AT32 chip at address 5A."""

    SERVO = "servo"
    """One bus servo, address 1 to 6. The code byte is a Feetech instruction, or the error byte in a reply."""

    @staticmethod
    def at(address: int) -> Device | None:
        """The device a frame with this address talks to or comes from, or None for any other address."""
        if address in (ARM_ADDRESS, AT32_ADDRESS):
            return Device.ARM
        if 1 <= address <= 6:
            return Device.SERVO
        return None


@dataclass(frozen=True)
class Frame:
    """One frame, without its header, length byte, and checksum.

    `address` is byte 2. `code` is byte 4. `data` is every byte between `code` and the checksum.
    A `Frame` is also how the library hands back a well-formed frame it has no type for.

    `__post_init__` checks that `address` and `code` fit in a byte, and that `len(data) + 2 <= MAX_LENGTH`.
    """

    address: int
    code: int
    data: bytes = b""

    def __post_init__(self) -> None:
        for name, value in (("address", self.address), ("code", self.code)):
            if not 0 <= value <= 0xFF:
                raise ValueError(f"{name} {value} does not fit in one byte")
        if len(self.data) + 2 > MAX_LENGTH:
            raise ValueError(f"{len(self.data)} data bytes is more than one frame carries")

    def to_bytes(self) -> bytes:
        """The whole frame: `FF FF`, address, length, code, data, checksum."""
        body = bytes([self.address, len(self.data) + 2, self.code]) + self.data
        return HEADER + body + bytes([checksum(body)])

    @classmethod
    def from_bytes(cls, raw: bytes) -> Frame:
        """Read exactly one whole frame.

        Raises ValueError if the header, the length byte, or the checksum is wrong, or if bytes are left over.
        """
        if len(raw) < 6 or raw[:2] != HEADER:
            raise ValueError("a frame starts with FF FF and is at least 6 bytes long")
        if raw[3] != len(raw) - 4:
            raise ValueError(f"length byte {raw[3]} does not match the {len(raw) - 4} bytes after it")
        if raw[-1] != checksum(raw[2:-1]):
            raise ValueError(f"checksum {raw[-1]:02X} should be {checksum(raw[2:-1]):02X}")
        return cls(address=raw[2], code=raw[4], data=bytes(raw[5:-1]))


def checksum(body: bytes) -> int:
    """NOT of the sum of `body`, low 8 bits. `body` runs from the address byte through the last data byte.

    The address counts even when it is FF, so an arm frame's third FF is in the sum.
    """
    return ~sum(body) & 0xFF
