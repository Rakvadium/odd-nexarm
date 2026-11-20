"""Scenes: how the table looked at a moment, so an agent can put it back that way later.

A scene is a folder under `scenes/`: one JPEG per camera and `notes.txt`, the agent's own words about where things
were, such as "red die at x 372, y 3". Saving one before changing the table means a later task can be "put the
table back the way it was in scene `start`".
"""

import re
import time
from dataclasses import dataclass
from pathlib import Path

DEFAULT_FOLDER = Path(__file__).resolve().parents[2] / "scenes"
NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


class SceneError(ValueError):
    """A bad scene name, or a scene that does not exist."""


@dataclass(frozen=True)
class Scene:
    name: str
    saved_at: str
    """Local time, as `2026-11-20 12:34:56`."""
    notes: str
    cameras: list[str]


class Scenes:
    """The scenes saved in `folder`."""

    def __init__(self, folder: Path = DEFAULT_FOLDER) -> None:
        self.folder = folder

    def names(self) -> list[str]:
        if not self.folder.is_dir():
            return []
        return sorted(path.name for path in self.folder.iterdir() if (path / "notes.txt").is_file())

    def save(self, name: str, notes: str, pictures: dict[str, bytes]) -> Scene:
        """Save `pictures`, JPEG bytes by camera name, and `notes` as scene `name`, replacing one of that name."""
        folder = self._folder(name)
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("*.jpg"):
            old.unlink()
        for camera, jpeg in pictures.items():
            (folder / f"{camera}.jpg").write_bytes(jpeg)
        saved_at = time.strftime("%Y-%m-%d %H:%M:%S")
        (folder / "notes.txt").write_text(f"{saved_at}\n{notes}", encoding="utf-8")
        return self.get(name)

    def get(self, name: str) -> Scene:
        folder = self._folder(name)
        if not (folder / "notes.txt").is_file():
            raise SceneError(f"no scene named {name}. The scenes are {', '.join(self.names()) or 'none'}.")
        saved_at, _, notes = (folder / "notes.txt").read_text(encoding="utf-8").partition("\n")
        return Scene(name, saved_at, notes, sorted(path.stem for path in folder.glob("*.jpg")))

    def picture(self, name: str, camera: str) -> bytes:
        path = self._folder(name) / f"{camera}.jpg"
        if not path.is_file():
            raise SceneError(f"scene {name} has no picture from camera {camera}")
        return path.read_bytes()

    def _folder(self, name: str) -> Path:
        if not NAME.fullmatch(name):
            raise SceneError(f"{name!r} is not a name. Use lowercase letters, digits, and single hyphens.")
        return self.folder / name
