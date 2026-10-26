"""What the arm sends back, and the reader that finds it in a byte stream.

Replies are parsed by hand, one `parse` per class, because their layouts are irregular: optional tails,
interleaved pairs, and sign-magnitude numbers. The library never builds reply bytes. The fake arm writes its
own, straight from docs/protocol.md, so a parser test does not check this file against itself.
"""

import struct
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, NamedTuple, Self, dataclass_transform

from .frame import HEADER, MAX_LENGTH, Device, Frame, checksum

type PerServo[T] = tuple[T, T, T, T, T, T]
"""One value for each servo, servo 1 first."""

MAX_TEXT = 256
"""The longest text line the reader holds. A longer run of text without LF comes out in pieces of this size."""

_ARM_REPLIES: dict[int, type[Reply]] = {}


@dataclass_transform(frozen_default=True, kw_only_default=True)
class Reply(ABC):
    """Base for every typed reply. A subclass is a frozen, keyword-only dataclass.

    A reply from the arm gives `code=` on its class line, and that line registers it with the reader. The two
    servo replies give no code. A servo status frame goes to `ServoPosition` when its error byte is 0 and to
    `ServoError` otherwise.
    """

    def __init_subclass__(cls, *, code: int | None = None) -> None:
        super().__init_subclass__()
        dataclass(frozen=True, kw_only=True)(cls)
        if code is not None:
            if code in _ARM_REPLIES:
                raise TypeError(f"{cls.__name__} and {_ARM_REPLIES[code].__name__} both parse code {code}")
            _ARM_REPLIES[code] = cls

    @classmethod
    @abstractmethod
    def parse(cls, frame: Frame) -> Self:
        """Build the reply from a frame whose address and code already match. Raise ValueError if the data does not fit."""


def _unpack(fmt: str, frame: Frame) -> tuple[Any, ...]:
    """The values in `frame.data`, read with the `struct` format `fmt`. ValueError if the length is wrong."""
    size = struct.calcsize(fmt)
    if len(frame.data) != size:
        raise ValueError(f"expected {size} data bytes, got {len(frame.data)}")
    return struct.unpack(fmt, frame.data)


class Version(NamedTuple):
    major: int
    minor: int
    patch: int

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


class FirmwareVersion(Reply, code=1):
    """Data is three bytes of ESP32 version, then optionally three bytes of AT32 version."""

    esp32: Version
    at32: Version | None

    @classmethod
    def parse(cls, frame: Frame) -> Self:
        data = frame.data
        if len(data) not in (3, 6):
            raise ValueError(f"expected 3 or 6 data bytes, got {len(data)}")
        at32 = Version(data[3], data[4], data[5]) if len(data) == 6 else None
        return cls(esp32=Version(data[0], data[1], data[2]), at32=at32)


class Battery(Reply, code=2):
    millivolts: int

    @classmethod
    def parse(cls, frame: Frame) -> Self:
        (millivolts,) = _unpack("<H", frame)
        return cls(millivolts=millivolts)


class Pose(Reply, code=11):
    """The tool pose and every servo position, in one frame. The arm may also send this unasked.

    The app accepts 24 data bytes or more. This takes exactly 24, so a longer reply nobody has seen surfaces as a
    `MalformedReply` instead of parsing quietly.
    """

    x: int
    y: int
    z: int
    pitch: float
    """Degrees. The wire carries tenths."""
    roll: int
    claw: int
    positions: PerServo[int]

    @classmethod
    def parse(cls, frame: Frame) -> Self:
        x, y, z, pitch, roll, claw, *positions = _unpack("<12h", frame)
        return cls(x=x, y=y, z=z, pitch=pitch / 10, roll=roll, claw=claw, positions=tuple(positions))


class ServoOffset(Reply, code=58):
    servo: int
    offset: int
    """Counts, -2047 to 2047."""

    @classmethod
    def parse(cls, frame: Frame) -> Self:
        servo, offset = _unpack("<Bh", frame)
        if not -2047 <= offset <= 2047:
            # The app reads an out-of-range value as 12-bit sign and magnitude (CommManager._decode_servo_offset).
            size = offset & 0x7FF
            offset = -size if offset & 0x800 else size
        return cls(servo=servo, offset=offset)


class JointPositions(Reply, code=65):
    positions: PerServo[int]
    """Counts."""
    angles: PerServo[float]
    """Degrees, as the arm reports them. The wire carries tenths."""

    @classmethod
    def parse(cls, frame: Frame) -> Self:
        values = _unpack("<12h", frame)
        return cls(positions=values[0::2], angles=tuple(angle / 10 for angle in values[1::2]))


class ServoPosition(Reply):
    """A servo's answer to a position read, with no error. A Feetech status frame whose error byte is 0."""

    servo: int
    position: int
    """Counts, 0 to 4095."""

    @classmethod
    def parse(cls, frame: Frame) -> Self:
        (position,) = _unpack("<H", frame)
        if position > 4095:
            raise ValueError(f"position {position} is outside 0..4095")
        return cls(servo=frame.address, position=position)


class ServoError(Reply):
    """A Feetech status frame whose error byte is not 0. `data` is whatever the servo sent with it."""

    servo: int
    error: int
    """Feetech error bits, 1 to 255. A frame with error 0 is never a `ServoError`."""
    data: bytes

    def __post_init__(self) -> None:
        if not 1 <= self.error <= 0xFF:
            raise ValueError(f"error {self.error} is outside 1..255")

    @classmethod
    def parse(cls, frame: Frame) -> Self:
        return cls(servo=frame.address, error=frame.code, data=frame.data)


@dataclass(frozen=True)
class TextLine:
    """One line of plain text from the firmware, such as ESP32 boot messages. Not a reply."""

    text: str


@dataclass(frozen=True)
class ChecksumMismatch:
    """Bytes that looked like a frame but failed the checksum. Never parsed into a reply.

    docs/protocol.md open question 5 asks whether the arm's checksums are right at all. If they are not, every reply
    shows up here on the first hardware check, instead of wrong data reaching the motion layer.
    """

    raw: bytes


@dataclass(frozen=True)
class MalformedReply:
    """A frame with a good checksum whose data the matching reply class rejected. `reason` says why."""

    frame: Frame
    reason: str


type Inbound = Reply | Frame | TextLine | ChecksumMismatch | MalformedReply
"""Everything the reader can hand back. A bare `Frame` is a good frame that no reply class handles."""


class ReplyReader:
    """Finds replies in the bytes that come from the arm, over serial or Wi-Fi.

    Feed it each chunk in arrival order, however the bytes were split. Feeding the same bytes in any split gives the
    same items in the same order. Between calls it keeps at most one partial frame and one partial text line, so its
    memory stays bounded.

    A window is the `length + 4` bytes that start at a header. Before it reads a window, the reader looks inside it
    for a good frame from a device the arm has, at address 1 to 6, 5A, or FF. If it finds one, the bytes before that
    frame are dropped, with no `ChecksumMismatch`. So a stray `FF`, or a frame cut short, never holds back a good frame
    that follows it, even when no more bytes come. A frame from any other address does not count. Every arm reply
    has a second header one byte in, made of its second `FF` and its address `FF`, and that must not split it.

    Some bytes read two ways, and nothing in them says which is right. The reader picks one by rule.

    - A window and a frame inside it both pass their checksums. `FF FF FF 04 02 DD 1C 01` is a battery reply of
      7389 mV. It is also a stray `FF`, an error status from servo 4, and a stray `01`. The reader takes the frame
      inside, here the servo error. It cannot wait to see whether the window is good, because the frame inside may be
      the last bytes the arm sends. Deciding the same way when the whole window has arrived keeps the result
      independent of the split.
    - A window passes its checksum, and a frame starts inside it but ends after it. The reader takes the window,
      because taking the later frame would mean holding a good window until more bytes come.

    Bytes outside frames become `TextLine` items, filtered the way the app filters its log (see "Text lines" in
    docs/protocol.md). Two choices differ from the app.

    - The app hides all text in a read that also holds an `FF` byte. This reader still yields text that comes
      before a header, so boot messages are not lost when a frame follows them in the same read.
    - The app filters each read. This reader filters each line, so the result does not depend on how the bytes were
      split. A line that holds only `Z` and spaces yields nothing.
    """

    def __init__(self) -> None:
        self._pending = b""
        self._text = b""

    def feed(self, chunk: bytes) -> list[Inbound]:
        """Add `chunk` and return every item that is now complete.

        The scan works on local copies and stores them only at the end. If it raises, the reader is as it was
        before the call, so feeding the same chunk again loses and repeats nothing.
        """
        pending = self._pending + chunk
        text = self._text
        out: list[Inbound] = []
        while True:
            start = pending.find(HEADER)
            if start == -1:
                # A trailing FF may be the first byte of a header that the next chunk completes.
                keep = 1 if pending.endswith(b"\xff") else 0
                text = _cut_lines(text + pending[: len(pending) - keep], out)
                pending = pending[len(pending) - keep :]
                break
            text = _cut_lines(text + pending[:start], out)
            pending = pending[start:]
            if len(pending) < 4:
                break
            length = pending[3]
            if not 2 <= length <= MAX_LENGTH:
                pending = pending[1:]
                continue
            window = pending[: length + 4]
            inner = _good_frame_inside(window)
            if inner is not None:
                pending = pending[inner:]
                continue
            if len(window) < length + 4:
                break
            if not _is_good(window):
                # Drop one byte, not the whole frame, so a false header inside text cannot swallow a real frame.
                out.append(ChecksumMismatch(window))
                pending = pending[1:]
                continue
            out.append(classify(Frame(address=window[2], code=window[4], data=window[5:-1])))
            pending = pending[length + 4 :]
        self._pending = pending
        self._text = text
        return out


def classify(frame: Frame) -> Reply | Frame | MalformedReply:
    """The typed reply for a frame with a good checksum.

    Gives `frame` itself when no reply class handles it, and `MalformedReply` when the class rejects its data.
    """
    parser: type[Reply] | None
    match Device.at(frame.address):
        case Device.ARM:
            parser = _ARM_REPLIES.get(frame.code)
        case Device.SERVO:
            parser = ServoPosition if frame.code == 0 else ServoError
        case None:
            parser = None
    if parser is None:
        return frame
    try:
        return parser.parse(frame)
    except ValueError as error:
        return MalformedReply(frame=frame, reason=str(error))


def _is_good(raw: bytes) -> bool:
    """True if `raw` is exactly one frame, with a length the reader accepts and a good checksum."""
    if len(raw) < 6 or raw[:2] != HEADER or raw[3] > MAX_LENGTH or raw[3] != len(raw) - 4:
        return False
    return raw[-1] == checksum(raw[2:-1])


def _good_frame_inside(window: bytes) -> int | None:
    """Where the first good frame from a known device starts inside `window`, after its first byte, or None.

    The frame must end inside `window`, so a window that has not fully arrived is searched only as far as it goes.
    """
    for start in range(1, len(window) - 5):
        if window[start : start + 2] != HEADER or Device.at(window[start + 2]) is None:
            continue
        if _is_good(window[start : start + window[start + 3] + 4]):
            return start
    return None


def _cut_lines(text: bytes, out: list[Inbound]) -> bytes:
    """Cut `text` at each LF, or every `MAX_TEXT` bytes when no LF comes sooner. Return the unfinished rest.

    Each line is decoded as UTF-8 with invalid bytes dropped, then loses every character below 32, CR included.
    What is left goes into `out` as a `TextLine`, unless it is empty or holds only `Z` and spaces.
    """
    while True:
        end = text.find(b"\n", 0, MAX_TEXT)
        if end != -1:
            line, text = text[:end], text[end + 1 :]
        elif len(text) >= MAX_TEXT:
            line, text = text[:MAX_TEXT], text[MAX_TEXT:]
        else:
            return text
        visible = "".join(char for char in line.decode("utf-8", errors="ignore") if char >= " ")
        if _has_text(visible):
            out.append(TextLine(visible))


def _has_text(line: str) -> bool:
    """False for a line that is empty or holds only `Z` and spaces. The app hides those lines.

    Why the app hides `Z` is unconfirmed.
    """
    return any(char not in "Z " for char in line)
