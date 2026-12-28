"""Webcams that watch the arm. Each stays open on its own thread, so a snapshot is the newest frame with no wait.

Opening a webcam takes seconds, so each `Webcam` opens its device once and reads frames in a loop, keeping only the
newest. If the device is missing or another program holds it, the thread tries again every `RETRY_S`, and `problem`
says what is wrong meanwhile.

Windows renumbers webcams when one is plugged in or out, so a `Webcam` finds its device by USB id, name, or device
path each time it opens it. Two webcams of the same model share a USB id and a name, so only the path tells them
apart. `FakeCamera` stands in for tests.
"""

import threading
import time
from collections.abc import Iterable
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
BLACK_MAX = 8
"""A picture whose brightest value, out of 255, is no more than this is black. A failing webcam sends all zeros, and
even a dark room has brighter spots."""


@dataclass(frozen=True)
class CameraSpec:
    """A webcam to open as `name`. `match` is its USB id, such as `046D:08E5`, or part of its name or device path."""

    name: str
    match: str

    @classmethod
    def parse(cls, text: str) -> CameraSpec:
        """`NAME=MATCH`, as `--camera ShortSide=046D:08E5` gives it."""
        name, sep, match = text.partition("=")
        if not sep or not name or not match:
            raise ValueError(f"expected NAME=MATCH, such as ShortSide=046D:08E5, not {text!r}")
        return cls(name, match)


class WebcamInfo(Protocol):
    """What `enumerate_cameras` says about one webcam."""

    index: int
    name: str
    path: str | None
    vid: int | None
    pid: int | None


def find_webcam(match: str, webcams: Iterable[WebcamInfo]) -> int:
    """The index of the one webcam that `match` fits. Raises LookupError if none fits, or if more than one does, since
    a guess could show the wrong side of the table."""
    wanted = match.lower()
    webcams = list(webcams)
    found = [
        webcam
        for webcam in webcams
        if wanted == f"{webcam.vid or 0:04x}:{webcam.pid or 0:04x}"
        or wanted in webcam.name.lower()
        or wanted in (webcam.path or "").lower()
    ]
    if len(found) == 1:
        return found[0].index
    listed = ", ".join(f"{webcam.name} at {webcam.path or 'no path'}" for webcam in found or webcams) or "none"
    if found:
        raise LookupError(f"{len(found)} webcams match {match}. Use part of one's path instead: {listed}")
    raise LookupError(f"no webcam matches {match}. Connected: {listed}")


def is_black(frame: Frame) -> bool:
    return bool(np.all(frame <= BLACK_MAX))


class Camera(Protocol):
    name: str

    def latest(self) -> tuple[Frame, float] | None:
        """The newest frame and the `time.monotonic()` time it arrived, or None before the first."""
        ...

    @property
    def problem(self) -> str | None:
        """Why there are no new frames to see, or None while good frames arrive."""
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
            try:
                index = find_webcam(self._spec.match, enumerate_cameras(cv2.CAP_DSHOW))
            except LookupError as error:
                self._problem = str(error)
            else:
                self._read_from(index)
            self._quit.wait(RETRY_S)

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
                self._frame = (frame, time.monotonic())
                self._problem = f"webcam {self._spec.match} sends only black. Replug it." if is_black(frame) else None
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
