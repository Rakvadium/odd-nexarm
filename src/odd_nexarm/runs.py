"""Runs: everything that happened while an agent did one task, recorded so a video can be made from it later.

A person or the main session starts a run before an agent gets its task, and stops it after. Agents cannot start or
stop one. Each run is a folder under `runs/`:

- `run.json`: the model, the task, and when it started.
- `timeline.jsonl`: one event per line, each with `t`, its time in seconds since the run started and `kind`. Each
  motion asked for (`request`), the session's events for it (`started`, `finished`, `stopped`, `replaced`,
  `refused`, ...), each picture an agent looked at (`look`), scenes saved (`scene`), the arm's pose five times a
  second (`pose`), and the sync beep (`sync_beep`).
- `video/NAME.mp4`: each camera at a steady `FPS`, so a frame's time in the video is its time in the run.
- `looks/`: every picture an agent was handed, exactly as it got it.
- `scorecard.json`: written at the stop, the numbers for the end of an episode.
- `transcript.json`: the agent's messages, added afterwards from its thread.

At the start the arm beeps once, logged as `sync_beep`. A camera that records sound, such as a phone filming the
main shot, hears it, so its clip lines up with the timeline.
"""

import json
import re
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from odd_nexarm.cameras import Camera

DEFAULT_FOLDER = Path(__file__).resolve().parents[2] / "runs"
FPS = 30
POSE_EVERY_S = 0.2
VIDEO_SIZE = (1280, 720)


class RunError(Exception):
    """A run could not start or stop: one is already running, or none is."""


@dataclass
class Run:
    id: str
    folder: Path
    model: str
    task: str
    started_at: float
    """`time.monotonic()` at the start. Every `t` in the timeline counts from here."""
    counts: dict[str, int] = field(default_factory=dict[str, int])
    """How many of each event kind so far, for the scorecard."""


class Recorder:
    """Records at most one run at a time into `folder`. `pose` gives the tool's pose now, or None before one came."""

    def __init__(
        self,
        folder: Path = DEFAULT_FOLDER,
        cameras: Sequence[Camera] = (),
        pose: Callable[[], dict[str, object] | None] = lambda: None,
    ) -> None:
        self.folder = folder
        self._cameras = cameras
        self._pose = pose
        self._lock = threading.Lock()
        self._run: Run | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    @property
    def current(self) -> Run | None:
        return self._run

    def start(self, model: str, task: str) -> Run:
        """Start recording a run of `model` doing `task`. Raises RunError if one is running."""
        with self._lock:
            if self._run is not None:
                raise RunError(f"run {self._run.id} is still recording. Stop it first.")
            run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + _slug(model)
            folder = self.folder / run_id
            (folder / "video").mkdir(parents=True)
            (folder / "looks").mkdir()
            run = Run(run_id, folder, model, task, time.monotonic())
            info: dict[str, object] = {
                "id": run_id,
                "model": model,
                "task": task,
                "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "started_unix": round(time.time(), 3),
                # The wall clock at the start, to place things timed by the clock, such as an agent's messages.
            }
            (folder / "run.json").write_text(json.dumps(info, indent=1) + "\n", encoding="utf-8")
            self._run = run
            self._stop.clear()
            self._threads = [
                threading.Thread(target=self._record_camera, args=(run, c), daemon=True) for c in self._cameras
            ]
            self._threads.append(threading.Thread(target=self._record_pose, args=(run,), daemon=True))
            for thread in self._threads:
                thread.start()
        self.event("run_started", model=model, task=task)
        return run

    def stop(self, result: str, notes: str = "") -> dict[str, object]:
        """Stop the run, write its scorecard, and return it. Raises RunError if none is running."""
        with self._lock:
            run = self._run
            if run is None:
                raise RunError("nothing is recording")
        self.event("run_stopped", result=result, notes=notes)
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=5)
        with self._lock:
            self._run = None
        scorecard: dict[str, object] = {
            "model": run.model,
            "task": run.task,
            "result": result,
            "notes": notes,
            "duration_s": round(time.monotonic() - run.started_at, 1),
            "motions": run.counts.get("request", 0),
            "refused": run.counts.get("refused", 0),
            "looks": run.counts.get("look", 0),
        }
        (run.folder / "scorecard.json").write_text(json.dumps(scorecard, indent=1) + "\n", encoding="utf-8")
        return scorecard

    def event(self, kind: str, **data: object) -> None:
        """Add an event to the running run's timeline. Does nothing when no run is recording."""
        with self._lock:
            run = self._run
            if run is None:
                return
            run.counts[kind] = run.counts.get(kind, 0) + 1
            line = {"t": round(time.monotonic() - run.started_at, 3), "kind": kind, **data}
            with (run.folder / "timeline.jsonl").open("a", encoding="utf-8") as timeline:
                timeline.write(json.dumps(line) + "\n")

    def look(self, camera: str, jpeg: bytes) -> None:
        """Keep a picture an agent was handed, and log it. Does nothing when no run is recording."""
        run = self._run
        if run is None:
            return
        number = run.counts.get("look", 0) + 1
        name = f"{number:04d}-{camera}.jpg"
        (run.folder / "looks" / name).write_bytes(jpeg)
        self.event("look", camera=camera, file=f"looks/{name}")

    def transcript(self, run_id: str, messages: object) -> Path:
        """Save an agent's messages as the transcript of run `run_id`, and return where. Raises RunError if there is
        no such run."""
        folder = self.folder / run_id
        if run_id not in self.runs():
            raise RunError(f"no run {run_id}")
        path = folder / "transcript.json"
        path.write_text(json.dumps(messages, indent=1) + "\n", encoding="utf-8")
        return path

    def runs(self) -> list[str]:
        """Every recorded run's id, oldest first."""
        if not self.folder.is_dir():
            return []
        return sorted(f.name for f in self.folder.iterdir() if (f / "run.json").is_file())

    def _record_camera(self, run: Run, camera: Camera) -> None:
        """Write `camera` to video at a steady `FPS`, repeating or skipping frames to keep video time on run time."""
        path = run.folder / "video" / f"{camera.name}.mp4"
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"mp4v"), FPS, VIDEO_SIZE)
        frame_number = 0
        try:
            while not self._stop.is_set():
                due = run.started_at + frame_number / FPS
                wait = due - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                latest = camera.latest()
                # Black until the camera's first frame, so frame N is always at N / FPS seconds.
                frame = latest[0] if latest is not None else np.zeros((VIDEO_SIZE[1], VIDEO_SIZE[0], 3), np.uint8)
                if (frame.shape[1], frame.shape[0]) != VIDEO_SIZE:
                    frame = cv2.resize(frame, VIDEO_SIZE)
                writer.write(frame)
                frame_number += 1
        finally:
            writer.release()

    def _record_pose(self, run: Run) -> None:
        while not self._stop.wait(POSE_EVERY_S):
            pose = self._pose()
            if pose is not None:
                self.event("pose", **pose)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "run"
