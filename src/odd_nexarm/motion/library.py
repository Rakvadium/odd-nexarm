"""Named poses and sequences, kept as JSON files so a person can read them, edit them by hand, and commit them.

A pose is `<folder>/poses/<name>.json`, six counts, servo 1 first. null leaves that servo where it is:

    [2029, 2078, 2032, 2113, 2048, 2048]

A sequence is `<folder>/sequences/<name>.json`, a list of steps. Each step names a pose or gives counts, and has a
`duration_s` and an optional `pause_s`:

    [
      {"pose": "look-left", "duration_s": 2.0, "pause_s": 1.0},
      {"counts": [2029, null, null, null, null, null], "duration_s": 2.0}
    ]

Every file is checked against the safety ranges when it is read and before it is written.
"""

import json
import re
from pathlib import Path
from typing import cast

from odd_nexarm.safety import DEFAULT_LIMITS, Limits

from .plan import Step, Target, out_of_range, per_servo

DEFAULT_FOLDER = Path(__file__).resolve().parents[3] / "moves"
"""`moves/` at the repo root."""
NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
"""Lowercase words joined by hyphens, such as `look-left`. Nothing else, so a name can never reach outside the
folder."""


class LibraryError(ValueError):
    """A pose or sequence that cannot be read or saved. The message names the file and says why."""


class Library:
    """The poses and sequences in `folder`."""

    def __init__(self, folder: Path = DEFAULT_FOLDER, limits: Limits = DEFAULT_LIMITS) -> None:
        self.folder = folder
        self.limits = limits

    def poses(self) -> list[str]:
        return self._names("poses")

    def sequences(self) -> list[str]:
        return self._names("sequences")

    def pose(self, name: str) -> Target:
        """The pose called `name`. Raises LibraryError if it is missing or invalid."""
        path = self._path("poses", name)
        return self._counts(_read(path), path)

    def sequence(self, name: str) -> list[Step]:
        """The sequence called `name`, with each pose name replaced by that pose's counts. Raises LibraryError if it
        is missing or invalid, or names a missing or invalid pose."""
        path = self._path("sequences", name)
        steps = _read(path)
        if not isinstance(steps, list):
            raise LibraryError(f"{path}: expected a list of steps")
        return [self._step(step, path) for step in cast(list[object], steps)]

    def save_pose(self, name: str, target: Target) -> None:
        self._counts(list(target), name)
        _write(self._path("poses", name), json.dumps(list(target)) + "\n")

    def save_sequence(self, name: str, steps: list[Step]) -> None:
        """Save `steps`, each with its counts. A pose name is not kept."""
        for step in steps:
            self._counts(list(step.target), name)
        lines = [
            json.dumps({"counts": list(step.target), "duration_s": step.duration_s, "pause_s": step.pause_s})
            for step in steps
        ]
        _write(self._path("sequences", name), "[\n  " + ",\n  ".join(lines) + "\n]\n")

    def _names(self, kind: str) -> list[str]:
        return sorted(path.stem for path in (self.folder / kind).glob("*.json"))

    def _path(self, kind: str, name: str) -> Path:
        if not NAME.fullmatch(name):
            raise LibraryError(f"{name!r} is not a name. Use lowercase letters, digits, and single hyphens.")
        return self.folder / kind / f"{name}.json"

    def _counts(self, value: object, where: object) -> Target:
        if not isinstance(value, list):
            raise LibraryError(f"{where}: expected a list of six counts, got {value!r}")
        counts = cast(list[object], value)
        for count in counts:
            if count is not None and type(count) is not int:
                raise LibraryError(f"{where}: expected a whole count or null, got {count!r}")
        try:
            target = per_servo(cast(list[int | None], counts))
        except ValueError as error:
            raise LibraryError(f"{where}: {error}") from None
        reason = out_of_range(target, self.limits)
        if reason is not None:
            raise LibraryError(f"{where}: {reason}")
        return target

    def _step(self, value: object, path: Path) -> Step:
        if not isinstance(value, dict):
            raise LibraryError(f"{path}: expected each step to be an object, got {value!r}")
        step = cast(dict[str, object], value)
        unknown = set(step) - {"pose", "counts", "duration_s", "pause_s"}
        if unknown or ("pose" in step) == ("counts" in step):
            raise LibraryError(f"{path}: a step needs a pose or counts, not both, and duration_s, got {step!r}")
        pose = step.get("pose")
        target = self.pose(pose) if isinstance(pose, str) else self._counts(step.get("counts"), path)
        duration_s, pause_s = step.get("duration_s"), step.get("pause_s", 0)
        if type(duration_s) not in (int, float) or type(pause_s) not in (int, float):
            raise LibraryError(f"{path}: duration_s and pause_s must be numbers of seconds, got {step!r}")
        try:
            return Step(target, cast(float, duration_s), cast(float, pause_s))
        except ValueError as error:
            raise LibraryError(f"{path}: {error}") from None


def _read(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise LibraryError(f"{path} does not exist") from None
    except json.JSONDecodeError as error:
        raise LibraryError(f"{path}: not valid JSON, {error}") from None


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
