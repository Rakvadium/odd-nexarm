"""Every command we can send, and how a command becomes bytes.

How one command becomes bytes. Take `SetTorque`. Its class line is
`class SetTorque(Command, code=61, safety=Safety.MOTION)`, which is its row from docs/protocol.md. The code is
the command byte, and the safety class is what the safety layer reads later. Python passes those keywords to
`Command.__init_subclass__`, which runs once, when the class is defined. It makes the class a frozen dataclass,
records the code and the safety class, and adds the class to the registry that `decode_command` searches.

Each field is one param, in wire order. Its type is an alias such as `Flag` or `Position`. An alias like
`Annotated[int, Wire("H", 0, 4095)]` is still a plain `int` to Python and to pyright. The `Wire` inside is extra
data that only this file reads. It names the `struct` format code, the lowest and highest wire value, and a
scale.

`dataclass_transform` on `Command` tells pyright that every subclass is a frozen dataclass with keyword-only
fields. So pyright checks a call such as `SetTorque(on=True)` against the fields, and nobody writes a decorator.

Building a command runs `Command.__post_init__`, which checks every field against its `Wire` and raises
ValueError for a value that does not fit. A field typed `int` or `bool` also refuses a fraction such as 2048.6,
because values will arrive as JSON from callers that may not round them. A command that exists has passed those
checks, so `encode` cannot fail. `encode` walks the same fields in order, scales each value, packs them with
`struct`, and hands the bytes to `Frame`, which adds the header, the length, and the checksum.

To add a command, copy the nearest class with the same shape and change the class line and the fields.
"""

import inspect
import math
import struct
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, fields
from enum import StrEnum
from typing import Annotated, Any, ClassVar, Literal, dataclass_transform, get_args, get_type_hints, overload

from .frame import ARM_ADDRESS, Device, Frame
from .replies import (
    Battery,
    FirmwareVersion,
    Inbound,
    JointPositions,
    Pose,
    Reply,
    ServoError,
    ServoOffset,
    ServoPosition,
)


class Safety(StrEnum):
    """The safety class from docs/protocol.md. The safety layer reads it from `command.safety`."""

    READ = "read"
    """No motion and no stored change."""
    MOTION = "motion"
    """Moves the arm, or starts or stops movement. Torque off counts, because the arm can fall."""
    PERSISTENT = "persistent"
    """Changes something that survives a power cycle."""
    UNKNOWN = "unknown"
    """The app's code does not say which. Treat as persistent."""


@dataclass(frozen=True)
class Wire:
    """How one field travels, and which values it accepts.

    `fmt` is a `struct` format code. `low` and `high` are the lowest and highest numbers on the wire, so a value
    must lie in `low / scale` to `high / scale`. The value times `scale`, rounded to the nearest integer, goes on the
    wire. Python ints and floats carry no size, so this is where a size comes from.
    """

    fmt: str
    low: int
    high: int
    scale: int = 1

    def to_wire(self, value: float) -> int:
        return round(value * self.scale)

    def from_wire(self, number: Any) -> Any:
        return number / self.scale if self.scale != 1 else number

    def accepts(self, value: float) -> bool:
        return math.isfinite(value) and self.from_wire(self.low) <= value <= self.from_wire(self.high)


U8 = Annotated[int, Wire("B", 0, 0xFF)]
U16 = Annotated[int, Wire("H", 0, 0xFFFF)]
U32 = Annotated[int, Wire("I", 0, 0xFFFF_FFFF)]
I16 = Annotated[int, Wire("h", -0x8000, 0x7FFF)]
Flag = Annotated[bool, Wire("?", 0, 1)]
"""On or off. One byte, 1 or 0."""

ServoId = Annotated[int, Wire("B", 1, 6)]
BusId = Annotated[int, Wire("B", 1, 254)]
"""A servo bus ID, where 254 means every servo. Only for commands that really take any ID."""
Position = Annotated[int, Wire("H", 0, 4095)]
"""Servo counts in 12 bits. One turn is 4096 counts, and 2048 is the middle."""
ServoSpeed = Annotated[int, Wire("H", 10, 3400)]
"""Likely counts per second. The app clamps to 10..3400 (ServoTab._calc_time_based_speed). Feetech reads 0 as no limit."""
ServoAcceleration = Annotated[int, Wire("B", 1, 254)]
"""Unit unconfirmed. 0 is excluded because Feetech reads it as no ramp (inferred, not in the app)."""
Millimeters = I16
Degrees = I16
"""Whole degrees."""
Decidegrees = Annotated[float, Wire("h", -0x8000, 0x7FFF, scale=10)]
"""Degrees as a float. The wire carries tenths, so 12.3 goes out as 123.

The value is rounded with `round()`, so 12.37 goes out as 124. The app truncates with `int()` and sends 123, so
this library differs from the app by one tenth there, by choice. `round()` sends an exact half to the even tenth,
so 12.25 goes out as 122.
"""
Milliseconds = U16
"""At most 65535. A longer move must be split by the caller. The app crashes or wraps here instead."""


def fixed[T](value: T, *, init: Literal[False] = False) -> T:
    """A param the caller never sets, such as the register a servo write starts at.

    It still goes on the wire in its place. `encode` sends this value, never what the object holds, so changing the
    object with `object.__setattr__` cannot change the bytes. `decode_command` takes a frame only if it carries this
    exact value.
    """
    return field(default=value, init=init, repr=False)


@dataclass(frozen=True)
class _Param:
    """One field of a command class, with the `Wire` its type carries."""

    name: str
    wire: Wire
    whole: bool
    """True when the field's type is `int` or `bool`, so a value with a fraction is refused."""
    fixed_value: Any
    """The value of a `fixed()` param, which the constructor does not take. None for a param the caller sets."""
    is_address: bool
    """True for the `servo` field of a servo bus command. It is the frame's address, not a param."""


_REGISTRY: dict[tuple[Device, int], list[type[Command]]] = {}
_PARAMS: dict[type[Command], tuple[_Param, ...]] = {}
_sealed = False
"""Set True at the end of this file. After that, no class can register as a command."""


@dataclass_transform(frozen_default=True, kw_only_default=True, field_specifiers=(fixed,))
class Command(ABC):
    """Base for every command. A subclass is a frozen, keyword-only dataclass; it needs no decorator.

    The class line must give `code` and `safety`. Pyright flags a class line that gives only one of them, and a
    class without both raises TypeError when it is defined, so no command can go unregistered. Only the abstract
    bases in this file, such as `Query`, leave both out.

    Every command is defined in this file. Once the file has run, defining another command class anywhere raises
    TypeError, so a caller cannot add a command or give an existing code a second safety class. Two classes in this
    file that send the same device and code must also have the same safety class.

    A `device=Device.SERVO` command must have a `servo: ServoId` field. That field is the frame's address, not a
    param. Every other field is a param, in the order the class declares it, and its type must carry a `Wire`.
    """

    code: ClassVar[int]
    safety: ClassVar[Safety]
    device: ClassVar[Device]

    @overload
    def __init_subclass__(cls) -> None: ...
    @overload
    def __init_subclass__(cls, *, code: int, safety: Safety, device: Device = Device.ARM) -> None: ...
    def __init_subclass__(
        cls, *, code: int | None = None, safety: Safety | None = None, device: Device = Device.ARM
    ) -> None:
        super().__init_subclass__()
        dataclass(frozen=True, kw_only=True)(cls)
        if code is None and safety is None and cls.__module__ == __name__ and inspect.isabstract(cls):
            return
        if code is None or safety is None:
            raise TypeError(f"{cls.__name__} must give both code= and safety= on its class line")
        hints = get_type_hints(cls, include_extras=True)
        params: list[_Param] = []
        for each in fields(cls):  # pyright: ignore[reportArgumentType]
            wires = [extra for extra in get_args(hints[each.name])[1:] if isinstance(extra, Wire)]
            if not wires:
                raise TypeError(f"{cls.__name__}.{each.name} needs a type that carries a Wire, such as U8")
            is_address = device is Device.SERVO and each.name == "servo"
            whole = issubclass(get_args(hints[each.name])[0], int)
            params.append(_Param(each.name, wires[0], whole, None if each.init else each.default, is_address))
        if device is Device.SERVO and not any(param.is_address for param in params):
            raise TypeError(f"{cls.__name__} goes to a servo, so it needs a servo field")
        for other in _REGISTRY.get((device, code), []):
            if other.safety is not safety:
                raise TypeError(
                    f"{cls.__name__} says {safety}, but {other.__name__} sends the same code and says {other.safety}"
                )
        if _sealed:
            raise TypeError(
                f"{cls.__name__} is not in odd_nexarm/protocol/commands.py, the only file that defines commands"
            )
        cls.code = code
        cls.safety = safety
        cls.device = device
        _PARAMS[cls] = tuple(params)
        _REGISTRY.setdefault((device, code), []).append(cls)

    def __post_init__(self) -> None:
        """Raise ValueError naming the field and the value, for any value the field cannot take.

        A field typed `int` or `bool` refuses a fraction. Every field refuses a value its Wire cannot carry, and that
        message also gives the allowed range.
        """
        for param in _PARAMS[type(self)]:
            value = getattr(self, param.name)
            if param.whole and not _is_whole(value):
                raise ValueError(f"{param.name} {value!r} is not a whole number")
            if not param.wire.accepts(value):
                low, high = param.wire.from_wire(param.wire.low), param.wire.from_wire(param.wire.high)
                raise ValueError(f"{param.name} {value!r} is outside {low:g}..{high:g}")


def _is_whole(value: float) -> bool:
    """True for an int, or a float with nothing after the point, such as 2048.0 from JSON."""
    return isinstance(value, int) or float(value).is_integer()


class Query[R: Reply](Command):
    """A command the arm answers with one reply of type `R`.

    The arm client sends a query and waits for the first inbound item that `answered_by` accepts. The pairing rule
    lives here, next to the command, so the client knows no command codes.
    """

    @abstractmethod
    def answered_by(self, item: Inbound) -> R | None:
        """Return `item` if it is the reply to this query, else None."""


# Commands to the arm, address FF. Sorted by code.


class ReadFirmwareVersion(Query[FirmwareVersion], code=1, safety=Safety.READ):
    def answered_by(self, item: Inbound) -> FirmwareVersion | None:
        return item if isinstance(item, FirmwareVersion) else None


class ReadBattery(Query[Battery], code=2, safety=Safety.READ):
    def answered_by(self, item: Inbound) -> Battery | None:
        return item if isinstance(item, Battery) else None


class StopActionGroup(Command, code=4, safety=Safety.MOTION):
    """Stop an action group stored on the arm. It does not stop a move from `MoveTo` or `MoveServo`."""


class MoveTo(Command, code=8, safety=Safety.MOTION):
    """Move the tool to a pose with the arm's inverse kinematics, over `time_ms`. Pitch comes first on the wire."""

    pitch: Decidegrees
    x: Millimeters
    y: Millimeters
    z: Millimeters
    roll: Degrees
    claw: I16
    """Unit unconfirmed. The app's box allows -90 to 90."""
    time_ms: Milliseconds


class Beep(Command, code=9, safety=Safety.READ):
    """Sound the buzzer. Class `read` because it moves and stores nothing, but it is audible. Never poll with it."""

    on_ms: U32
    off_ms: U32
    count: U16
    frequency_hz: U16


class ReadPose(Query[Pose], code=11, safety=Safety.READ):
    def answered_by(self, item: Inbound) -> Pose | None:
        return item if isinstance(item, Pose) else None


class StopMotors(Command, code=14, safety=Safety.MOTION):
    """Stop the chassis motors. The arm itself has no stop command in docs/protocol.md."""


class SetFaceTracking(Command, code=41, safety=Safety.MOTION):
    on: Flag


class MoveBy(Command, code=50, safety=Safety.MOTION):
    """Move the tool by a step from where it is. The field order differs from `MoveTo`, with pitch fourth."""

    dx: Millimeters
    dy: Millimeters
    dz: Millimeters
    dpitch: Decidegrees
    droll: Degrees
    dclaw: I16
    time_ms: Milliseconds


class ReadServoOffset(Query[ServoOffset], code=58, safety=Safety.READ):
    """Goes to the arm, which answers for the servo. Not a servo bus frame."""

    servo: ServoId

    def answered_by(self, item: Inbound) -> ServoOffset | None:
        return item if isinstance(item, ServoOffset) and item.servo == self.servo else None


class SetTorque(Command, code=61, safety=Safety.MOTION):
    """Torque on or off for every servo. Off lets every joint go limp, and the arm can fall."""

    on: Flag


class ReadKinematics(Command, code=64, safety=Safety.READ):
    """No reply type yet, so this is not a Query. The reply arrives as a bare Frame."""


class ReadJointPositions(Query[JointPositions], code=65, safety=Safety.READ):
    def answered_by(self, item: Inbound) -> JointPositions | None:
        return item if isinstance(item, JointPositions) else None


class WriteServoBaud(Command, code=74, safety=Safety.PERSISTENT):
    """Change a servo's bus baud rate. A wrong value leaves the servo unreachable."""

    servo: BusId
    baud_code: U8


class ReadCoordinateLimits(Command, code=80, safety=Safety.READ):
    """No reply type yet, so this is not a Query. The reply arrives as a bare Frame."""


class FactoryReset(Command, code=84, safety=Safety.PERSISTENT):
    pass


class ReadChassis(Command, code=86, safety=Safety.READ):
    """No reply type yet, so this is not a Query. The reply arrives as a bare Frame."""


class ScanWifiChannels(Command, code=87, safety=Safety.READ):
    """No reply type yet, so this is not a Query. The reply arrives as a bare Frame."""


class ReadActionEdit(Command, code=127, safety=Safety.READ):
    """No reply type yet, so this is not a Query. The reply arrives as a bare Frame."""


class ReadSyncTeach(Command, code=135, safety=Safety.READ):
    """No reply type yet, so this is not a Query. The reply arrives as a bare Frame."""


# Servo bus frames, address 1 to 6. The code is a Feetech instruction.

WRITE = 0x03
READ = 0x02


class MoveServo(Command, code=WRITE, safety=Safety.MOTION, device=Device.SERVO):
    """Move one servo. Writes seven bytes from register 41: acceleration, goal position, goal time, goal speed."""

    servo: ServoId
    register: U8 = fixed(41)
    acceleration: ServoAcceleration
    position: Position
    goal_time: U16 = fixed(0)
    speed: ServoSpeed


class SetServoTorque(Command, code=WRITE, safety=Safety.MOTION, device=Device.SERVO):
    """Torque on or off for one servo. Off lets the joint go limp."""

    servo: ServoId
    register: U8 = fixed(40)
    on: Flag


class ReadServoPosition(Query[ServoPosition | ServoError], code=READ, safety=Safety.READ, device=Device.SERVO):
    """Ask one servo for its present position. That the ESP32 passes this on to the bus is unconfirmed.

    A servo that reports an error has still answered, so a `ServoError` from the same servo answers this too.
    """

    servo: ServoId
    register: U8 = fixed(56)
    byte_count: U8 = fixed(2)

    def answered_by(self, item: Inbound) -> ServoPosition | ServoError | None:
        return item if isinstance(item, ServoPosition | ServoError) and item.servo == self.servo else None


_sealed = True


def encode(command: Command) -> bytes:
    """The whole frame for `command`, ready for the transport."""
    address = ARM_ADDRESS
    fmt = "<"
    values: list[int] = []
    for param in _PARAMS[type(command)]:
        value = getattr(command, param.name) if param.fixed_value is None else param.fixed_value
        number = param.wire.to_wire(value)
        if param.is_address:
            address = number
        else:
            fmt += param.wire.fmt
            values.append(number)
    return Frame(address=address, code=command.code, data=struct.pack(fmt, *values)).to_bytes()


def decode_command(raw: bytes) -> Command | Frame:
    """The command in one whole frame, or the bare `Frame` when no command class takes it.

    A class takes the frame only if the command it builds encodes back to exactly `raw`. That one rule checks the
    address, every `fixed()` param, and every value. The fake arm uses this to understand what it was sent.
    Raises ValueError if `raw` is not one well-formed frame.
    """
    frame = Frame.from_bytes(raw)
    device = Device.at(frame.address)
    candidates = _REGISTRY.get((device, frame.code), []) if device is not None else []
    for cls in candidates:
        params = _PARAMS[cls]
        body = [param for param in params if not param.is_address]
        fmt = "<" + "".join(param.wire.fmt for param in body)
        if struct.calcsize(fmt) != len(frame.data):
            continue
        numbers = dict(zip((param.name for param in body), struct.unpack(fmt, frame.data), strict=True))
        kwargs = {
            param.name: frame.address if param.is_address else param.wire.from_wire(numbers[param.name])
            for param in params
            if param.fixed_value is None
        }
        try:
            command = cls(**kwargs)
        except ValueError:
            continue
        if encode(command) == raw:
            return command
    return frame
