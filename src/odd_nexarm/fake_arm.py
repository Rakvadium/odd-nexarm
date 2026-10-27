"""A pretend arm that speaks the wire protocol, so nothing but a hardware check needs the real one."""

import struct
import time

from odd_nexarm.protocol import (
    ARM_ADDRESS,
    Command,
    Frame,
    MoveServo,
    ReadBattery,
    ReadFirmwareVersion,
    ReadJointPositions,
    ReadPose,
    ReadServoOffset,
    ReadServoPosition,
    SetServoTorque,
    SetTorque,
    decode_command,
)
from odd_nexarm.transport import Transport

ESP32_VERSION = (1, 2, 3)
AT32_VERSION = (4, 5, 6)
BATTERY_MILLIVOLTS = 7400
RESET_POSE = (200, 0, 200, 0, 0, 0)
"""x, y, z in mm, pitch in tenths of a degree, roll, claw. The pose the app's RESET button sends."""


class FakeArm(Transport):
    """A `Transport` that answers like the arm. Tests use it, and later the simulator and web UI work.

    It keeps six servo positions, each starting at 2048, and each servo's torque, starting on. Every frame written
    to it is decoded with `decode_command`, added to `received`, then acted on:

    - `MoveServo` sets that servo's position at once, to its goal less that servo's `sag`, which starts at 0. A
      loaded servo on the real arm rests that far short of every goal, because the gap is what holds its weight.
      With that servo's torque off it changes nothing, because a limp Feetech servo does not move to its goal.
      What the real servo does with that goal when torque comes back on is unknown until a hardware check, so the
      fake leaves the position where it is. `SetServoTorque` and `SetTorque` set torque.
    - A read command that has a reply type gets that reply, built from its layout in docs/protocol.md. The pose in
      a `ReadPose` reply is always `RESET_POSE`. A `ReadServoOffset` reply carries that servo's entry in
      `offsets`, which start at 0. The angles in a `ReadJointPositions` reply are
      `(position - 2048) * 360 / 4096` degrees, the app's servo page formula. The real arm sends other angles
      for servos 2 to 4. See "How counts become joint angles" in docs/protocol.md.
    - Everything else is only recorded. That includes `MoveTo` and `MoveBy`, which change no position, because
      the fake does no kinematics.

    Like the real arm, it also sends a pose frame every `pose_interval_s` seconds of real time without being asked,
    built like the `ReadPose` reply from the current positions. The first goes out on the first read, and after
    that `read` adds one whenever the interval has passed since the last, at most one per read. With
    `pose_interval_s=None` it sends nothing unasked, for tests that need a quiet arm.

    `emit` queues any bytes for the next reads, such as boot text or a stray byte. With `chunk_size`, each read
    returns at most that many bytes, so a reply arrives in pieces.

    A frame may arrive split over several writes. `write` raises ValueError for a frame with a bad header or
    checksum.
    """

    def __init__(self, *, chunk_size: int | None = None, pose_interval_s: float | None = 0.2) -> None:
        self.positions = [2048] * 6
        self.torque = [True] * 6
        self.sag = [0] * 6
        self.offsets = [0] * 6
        self.received: list[Command | Frame] = []
        self.closed = False
        self._chunk_size = chunk_size
        self._inbox = b""
        self._outbox = b""
        self._pose_interval_s = pose_interval_s
        self._next_pose_at = time.monotonic()

    def write(self, data: bytes) -> None:
        self._inbox += data
        while len(self._inbox) >= 4:
            size = self._inbox[3] + 4
            if len(self._inbox) < size:
                break
            raw, self._inbox = self._inbox[:size], self._inbox[size:]
            command = decode_command(raw)
            self.received.append(command)
            self._act_on(command)

    def read(self) -> bytes:
        if self._pose_interval_s is not None and time.monotonic() >= self._next_pose_at:
            self._next_pose_at = time.monotonic() + self._pose_interval_s
            self._send_pose()
        size = len(self._outbox) if self._chunk_size is None else self._chunk_size
        chunk, self._outbox = self._outbox[:size], self._outbox[size:]
        return chunk

    def emit(self, data: bytes) -> None:
        """Queue `data` for the next reads, after anything already queued."""
        self._outbox += data

    def close(self) -> None:
        self.closed = True

    def _act_on(self, command: Command | Frame) -> None:
        match command:
            case MoveServo(servo=servo, position=position) if self.torque[servo - 1]:
                self.positions[servo - 1] = position - self.sag[servo - 1]
            case SetServoTorque(servo=servo, on=on):
                self.torque[servo - 1] = on
            case SetTorque(on=on):
                self.torque = [on] * 6
            case ReadFirmwareVersion():
                self._reply(1, bytes(ESP32_VERSION + AT32_VERSION))
            case ReadBattery():
                self._reply(2, struct.pack("<H", BATTERY_MILLIVOLTS))
            case ReadPose():
                self._send_pose()
            case ReadServoOffset(servo=servo):
                self._reply(58, struct.pack("<Bh", servo, self.offsets[servo - 1]))
            case ReadJointPositions():
                pairs = [(position, round((position - 2048) * 3600 / 4096)) for position in self.positions]
                self._reply(65, struct.pack("<12h", *(value for pair in pairs for value in pair)))
            case ReadServoPosition(servo=servo):
                status = Frame(address=servo, code=0, data=struct.pack("<H", self.positions[servo - 1]))
                self.emit(status.to_bytes())
            case _:
                pass

    def _send_pose(self) -> None:
        self._reply(11, struct.pack("<12h", *RESET_POSE, *self.positions))

    def _reply(self, code: int, data: bytes) -> None:
        self.emit(Frame(address=ARM_ADDRESS, code=code, data=data).to_bytes())
