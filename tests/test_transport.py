"""`SerialTransport` on pyserial's `loop://` port, which echoes every write back and needs no hardware.

`loop://?logging=info` logs each line state at the moment the port applies it. So the log shows the states the port
opened with, and would also show any state applied before the transport set its own.
"""

import time

import pytest

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.protocol import ReadBattery, encode
from odd_nexarm.transport import RecordingTransport, SerialTransport

MOVE_SERVO_1_TO_2048 = bytes.fromhex("FF FF 01 0A 03 29 64 00 08 00 00 D0 07 85")


def read_until(transport: SerialTransport, size: int) -> bytes:
    received = b""
    for _ in range(50):
        received += transport.read()
        if len(received) >= size:
            break
    return received


def test_written_bytes_come_back_on_a_loop_port() -> None:
    with SerialTransport("loop://") as transport:
        transport.write(MOVE_SERVO_1_TO_2048)
        assert read_until(transport, len(MOVE_SERVO_1_TO_2048)) == MOVE_SERVO_1_TO_2048


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, ["_update_dtr_state(False) -> state of DSR", "_update_rts_state(False) -> state of CTS"]),
        (
            {"dtr": True, "rts": False},
            ["_update_dtr_state(True) -> state of DSR", "_update_rts_state(False) -> state of CTS"],
        ),
    ],
)
def test_port_opens_with_the_chosen_line_states(
    options: dict[str, bool], expected: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="pySerial.loop")
    with SerialTransport("loop://?logging=info", **options):
        pass
    assert [record.message for record in caplog.records if record.message.startswith("_update_")] == expected


def test_read_with_nothing_waiting_returns_nothing_promptly() -> None:
    with SerialTransport("loop://") as transport:
        start = time.monotonic()
        received = transport.read()
        elapsed = time.monotonic() - start
    assert received == b""
    assert elapsed < 0.2


def test_recording_logs_each_write_and_each_read_that_returned_bytes() -> None:
    arm = FakeArm(pose_interval_s=None)
    with RecordingTransport(arm) as recording:
        recording.write(encode(ReadBattery()))
        assert recording.read() == bytes.fromhex("FF FF FF 04 02 E8 1C F6")
        assert recording.read() == b""
    lines = recording.log_text().splitlines()
    milliseconds = [float(line.split(" ms  ")[0]) for line in lines]
    assert [line.split(" ms  ")[1] for line in lines] == ["tx  FF FF FF 02 02 FC", "rx  FF FF FF 04 02 E8 1C F6"]
    assert 0 <= milliseconds[0] <= milliseconds[1] < 100
    assert arm.closed is True


class BrokenCable(FakeArm):
    def write(self, data: bytes) -> None:
        raise OSError("write timeout")


def test_recording_logs_a_failed_write_as_failed_not_as_sent() -> None:
    recording = RecordingTransport(BrokenCable())
    with pytest.raises(OSError):
        recording.write(encode(ReadBattery()))
    assert [line.split(" ms  ")[1] for line in recording.log_text().splitlines()] == [
        "tx failed (OSError('write timeout'))  FF FF FF 02 02 FC"
    ]
