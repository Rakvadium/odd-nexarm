"""Webcams that watch the arm. Each stays open on its own thread, so a snapshot is the newest frame with no wait.

Opening a webcam takes seconds, so each `Webcam` opens its device once and reads frames in a loop, keeping only the
newest. If the device is missing or another program holds it, the thread tries again every `RETRY_S`, and `problem`
says what is wrong meanwhile.

Windows renumbers webcams when one is plugged in or out, so a `Webcam` finds its device by USB id or by name each
time it opens it. `FakeCamera` stands in for tests.
"""

import threading
import time
from dataclasses import dataclass
from typing import Protocol

import cv2
import numpy as np
from cv2.typing import MatLike
from cv2_enumerate_cameras import enumerate_cameras  # pyright: ignore[reportMissingTypeStubs]

type Frame = MatLike
"""One picture, height by width by 3 colors, in OpenCV's blue-green-red order."""

CAPTURE_WIDTH = 1280
CAPTURE_HEIGHT = 720
RETRY_S = 2.0
JPEG_QUALITY = 85


@dataclass(frozen=True)
class CameraSpec:
    """A webcam to open as `name`. `match` is its USB id, such as `046D:08E5`, or part of its device name."""

    name: str
    match: str

    @classmethod
    def parse(cls, text: str) -> CameraSpec:
        """`NAME=MATCH`, as `--camera ShortSide=046D:08E5` gives it."""
        name, sep, match = text.partition("=")
        if not sep or not name or not match:
            raise ValueError(f"expected NAME=MATCH, such as ShortSide=046D:08E5, not {text!r}")
        return cls(name, match)


class Camera(Protocol):
    name: str

    def latest(self) -> tuple[Frame, float] | None:
        """The newest frame and the `time.monotonic()` time it arrived, or None before the first."""
        ...

    @property
    def problem(self) -> str | None:
        """Why there are no new frames, or None while frames arrive."""
        ...

    def start(self) -> None: ...

    def close(self) -> None: ...


class Webcam:
    """A real webcam, found by `spec.match` among the devices DirectShow lists."""

    def __init__(self, spec: CameraSpec) -> None:
        self.name = spec.name
        self._spec = spec
        self._frame: tuple[Frame, float] | None = None
        self._problem: str | None = "starting"
        self._quit = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"camera-{spec.name}", daemon=True)

    def latest(self) -> tuple[Frame, float] | None:
        return self._frame

    @property
    def problem(self) -> str | None:
        return self._problem

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._quit.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._quit.is_set():
            index = self._find()
            if index is None:
                self._problem = f"no webcam matches {self._spec.match}"
            else:
                self._read_from(index)
            self._quit.wait(RETRY_S)

    def _find(self) -> int | None:
        match = self._spec.match.lower()
        for info in enumerate_cameras(cv2.CAP_DSHOW):
            usb_id = f"{info.vid or 0:04x}:{info.pid or 0:04x}"
            if match == usb_id or match in info.name.lower():
                return info.index
        return None

    def _read_from(self, index: int) -> None:
        capture = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        try:
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, CAPTURE_WIDTH)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, CAPTURE_HEIGHT)
            while not self._quit.is_set():
                ok, frame = capture.read()
                if not ok:
                    self._problem = f"webcam {self._spec.match} would not give a picture. Another program may hold it."
                    return
                self._frame, self._problem = (frame, time.monotonic()), None
        finally:
            capture.release()


class FakeCamera:
    """A camera for tests: a flat gray picture of `width` by `height`, new on every call."""

    def __init__(self, name: str, width: int = 640, height: int = 360) -> None:
        self.name = name
        self.problem: str | None = None
        self._size = (height, width, 3)
        self.started = False
        self.closed = False

    def latest(self) -> tuple[Frame, float] | None:
        return np.full(self._size, 128, dtype=np.uint8), time.monotonic()

    def start(self) -> None:
        self.started = True

    def close(self) -> None:
        self.closed = True


def jpeg(frame: Frame, width: int | None = None) -> bytes:
    """`frame` as JPEG bytes, scaled to `width` pixels wide if it is wider."""
    height, frame_width = frame.shape[:2]
    if width is not None and width < frame_width:
        frame = cv2.resize(frame, (width, round(height * width / frame_width)), interpolation=cv2.INTER_AREA)
    ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise ValueError("the frame would not encode as JPEG")
    return data.tobytes()


def rescale(picture: bytes, width: int) -> bytes:
    """A JPEG scaled down to `width` pixels wide, if it is wider."""
    frame = cv2.imdecode(np.frombuffer(picture, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None:
        raise ValueError("the picture is not a JPEG")
    return jpeg(frame, width)
