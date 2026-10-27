"""Moving bytes to and from the arm. Nothing here knows what the bytes mean.

See "Transport" in docs/protocol.md.
"""

import time
from typing import Protocol, Self

import serial


class Transport(Protocol):
    """A two-way byte pipe to the arm, or to something standing in for it.

    Use it in a `with` block to close it at the end. A class gets that by naming `Transport` as its base.
    """

    def write(self, data: bytes) -> None:
        """Send `data`."""
        ...

    def read(self) -> bytes:
        """Whatever has arrived since the last read, possibly nothing. Waits at most a short timeout."""
        ...

    def close(self) -> None: ...

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class SerialTransport(Transport):
    """The arm's USB serial port, opened with the app's settings: 8N1, no flow control, 20 ms read timeout,
    200 ms write timeout.

    `port` is a port name such as `COM3`, or a pyserial URL. Tests use `loop://`, which echoes writes back and
    needs no hardware.

    `dtr` and `rts` are the line states the port opens with. pyserial would assert both, which may reset the
    ESP32 (open question 1 in docs/protocol.md). The defaults leave both lines off. That they prevent a reset is
    inferred from the two-transistor auto-reset circuit that esptool drives, which most ESP32 boards copy. In that
    circuit, RTS on with DTR off holds the chip in reset, and DTR on with RTS off holds the boot pin low, which
    picks download mode at the next reset. With both off, the circuit holds neither pin low. The hardware check
    for open question 1 confirms it: open the port with these defaults and watch for ESP32 boot text, which the
    chip prints after every reset.
    """

    def __init__(self, port: str, *, baudrate: int = 1_000_000, dtr: bool = False, rts: bool = False) -> None:
        self._serial = serial.serial_for_url(port, baudrate=baudrate, timeout=0.02, write_timeout=0.2, do_not_open=True)
        self._serial.dtr = dtr
        self._serial.rts = rts
        self._serial.open()

    def write(self, data: bytes) -> None:
        self._serial.write(data)

    def read(self) -> bytes:
        return self._serial.read(self._serial.in_waiting or 1)

    def close(self) -> None:
        self._serial.close()


class RecordingTransport(Transport):
    """Passes everything to `inner` and records every byte that goes either way.

    Each entry in `entries` is seconds since this wrapper was made, a label, and the bytes. The label is `"tx"` for
    a write that returned, `"rx"` for a read, or `"tx failed (<error>)"` for a write that raised, whose bytes may not
    have left. A read that returns nothing adds no entry.
    """

    def __init__(self, inner: Transport) -> None:
        self._inner = inner
        self._start = time.monotonic()
        self.entries: list[tuple[float, str, bytes]] = []

    def write(self, data: bytes) -> None:
        try:
            self._inner.write(data)
        except BaseException as error:
            self.entries.append((time.monotonic() - self._start, f"tx failed ({error!r})", data))
            raise
        self.entries.append((time.monotonic() - self._start, "tx", data))

    def read(self) -> bytes:
        data = self._inner.read()
        if data:
            self.entries.append((time.monotonic() - self._start, "rx", data))
        return data

    def close(self) -> None:
        self._inner.close()

    def log_text(self) -> str:
        """One line per entry: elapsed milliseconds, label, then the bytes in hex, such as
        `    12.3 ms  tx  FF FF FF 02 02 FC`."""
        return "".join(
            f"{seconds * 1000:8.1f} ms  {label}  {data.hex(' ').upper()}\n" for seconds, label, data in self.entries
        )
