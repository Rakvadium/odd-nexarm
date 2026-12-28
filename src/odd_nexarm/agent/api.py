"""The arm for an agent, over the web server's HTTP API. Shared by the MCP server and the `nexarm` command.

This package talks HTTP to a web server someone already started, and nothing else. It never opens a serial port and
never starts the server, so an agent cannot reach the arm except through the server's safety layer. A test checks
that nothing here imports the transport, the session, or the server's entry point.
"""

import os
from dataclasses import dataclass
from typing import Any

import httpx

JOINTS = ("base", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper")
DEFAULT_URL = "http://127.0.0.1:8000"
GRIPPER_SHUT = 2560
"""The gripper's count with the jaws shut on nothing, measured on the arm."""
GRIP_CLOSE_S = 0.8
GRIP_SQUEEZE = 40
"""How far past the point where the jaws stopped `grip` holds them, in counts. Enough to hold a small object."""
TABLE_NEAR_MM = 12
"""A grip with the tool this low may have stopped on the table. Measured: jaws tilted at pitch -73 met the mat at z 6
to 13 on 2026-11-20."""
GRIP_MARGIN = 60
"""Jaws that stop this far short of shut met something."""


class ArmError(Exception):
    """The server refused a request, or could not be reached. The message says why, in words an agent can act on."""


@dataclass(frozen=True)
class Snapshot:
    camera: str
    jpeg: bytes
    age_s: float


class ArmApi:
    """Requests to the web server at `url`, by default `$NEXARM_URL` or http://127.0.0.1:8000."""

    def __init__(self, url: str | None = None, client: httpx.Client | None = None) -> None:
        self._http = client or httpx.Client(base_url=url or os.environ.get("NEXARM_URL", DEFAULT_URL), timeout=None)
        self.player_token: str | None = os.environ.get("NEXARM_PLAYER") or None
        """The token from joining a game, sent with every request. `$NEXARM_PLAYER` sets it for a new process."""
        self._read_up_to = 0
        """The newest game message already handed to the agent, so `read_messages` gives only new ones."""

    def state(self) -> dict[str, Any]:
        """What the arm is doing, with each joint by name."""
        return named_state(self._get("/api/state"))

    def trajectory(self, keyframes: list[dict[str, Any]], relative: bool = False, wait: bool = True) -> dict[str, Any]:
        """Play `keyframes`, replacing any trajectory that is running. See docs/web.md for their shape."""
        body = {"keyframes": keyframes, "relative": relative, "wait": wait}
        answer = self._post("/api/trajectory", body)
        answer["state"] = named_state(answer["state"])
        return answer

    def outcome(self, number: int, wait_s: float = 0) -> dict[str, Any]:
        answer = self._get(f"/api/trajectory/{number}", params={"wait_s": wait_s})
        answer["state"] = named_state(answer["state"])
        return answer

    def grip(self, squeeze: int = GRIP_SQUEEZE) -> dict[str, Any]:
        """Close the gripper until the jaws meet something, then hold `squeeze` counts past where they stopped, so it
        holds without crushing. The answer's `holding` says whether the jaws met anything before shutting."""
        closing = self.trajectory([{"at_s": GRIP_CLOSE_S, "joints": {"gripper": GRIPPER_SHUT}}])
        stopped = closing["state"]["joints"]["gripper"]["reading"]
        if stopped is None or stopped >= GRIPPER_SHUT - GRIP_MARGIN:
            closing["holding"] = False
            return closing
        held = self.trajectory([{"at_s": 0.3, "joints": {"gripper": stopped + squeeze}}])
        held["holding"] = True
        tool = held["state"]["tool"]
        if tool is not None and tool["z"] <= TABLE_NEAR_MM:
            held["warning"] = (
                f"the tool is at z {tool['z']}, close enough to the table that the jaws may have stopped on the table "
                "instead of on an object. Lift a little and check the pictures before you trust this grip."
            )
        return held

    def stop(self) -> None:
        self._post("/api/stop", None)

    def cameras(self) -> list[dict[str, Any]]:
        return self._get("/api/cameras")["cameras"]

    def look(self, camera: str, width: int | None = None) -> Snapshot:
        """The newest picture from `camera`, as the camera sees it, with nothing drawn on it."""
        response = self._send("GET", f"/api/cameras/{camera}.jpg", params={"width": width} if width else None)
        return Snapshot(camera, response.content, float(response.headers.get("X-Frame-Age-S", "0")))

    def poses(self) -> list[str]:
        return self._get("/api/poses")["poses"]

    def pose(self, name: str) -> dict[str, int]:
        """The joints saved as pose `name`, by joint name. A joint the pose leaves alone is missing."""
        counts = self._get(f"/api/poses/{name}")["counts"]
        return {joint: count for joint, count in zip(JOINTS, counts, strict=True) if count is not None}

    def save_pose(self, name: str, overwrite: bool = False) -> dict[str, int]:
        counts = self._post(f"/api/poses/{name}", {"overwrite": overwrite})["counts"]
        return dict(zip(JOINTS, counts, strict=True))

    def scenes(self) -> list[str]:
        return self._get("/api/scenes")["scenes"]

    def save_scene(self, name: str, notes: str) -> dict[str, Any]:
        return self._post(f"/api/scenes/{name}", {"notes": notes})

    def scene(self, name: str) -> dict[str, Any]:
        return self._get(f"/api/scenes/{name}")

    def scene_picture(self, name: str, camera: str, width: int | None = None) -> bytes:
        params = {"width": width} if width else None
        return self._send("GET", f"/api/scenes/{name}/{camera}.jpg", params=params).content

    # Games. See "Games" in the guide.

    def join_game(self, name: str, referee_code: str = "") -> dict[str, Any]:
        """Join the running game as `name`, and keep the token for every request after."""
        role = "referee" if referee_code else "player"
        answer = self._post("/api/game/join", {"name": name, "role": role, "referee_code": referee_code})
        self.player_token = answer["token"]
        self._read_up_to = 0
        return answer

    def game_status(self) -> dict[str, Any]:
        return self._get("/api/game")

    def wait_for_turn(self, wait_s: float = 60) -> dict[str, Any]:
        """Wait up to `wait_s` for this player's turn, and give the game's status either way."""
        return self._get("/api/game/turn", params={"wait_s": wait_s})

    def end_turn(self) -> dict[str, Any]:
        return self._post("/api/game/turn/end", None)

    def say(self, text: str, to: str | None = None) -> dict[str, Any]:
        """Send `text` to everyone, to one player by name privately, or to your team with `to="team"`."""
        return self._post("/api/game/say", {"text": text, "to": to})

    def read_messages(self, after: int | None = None) -> list[dict[str, Any]]:
        """The game messages that reached this player since the last call, or newer than message `after`."""
        after = self._read_up_to if after is None else after
        messages = self._get("/api/game/messages", params={"after": after})["messages"]
        if messages:
            self._read_up_to = messages[-1]["id"]
        return messages

    def vote(self, candidate: str) -> dict[str, Any]:
        return self._post("/api/game/vote", {"candidate": candidate})

    def pause_game(self, reason: str = "") -> dict[str, Any]:
        return self._post("/api/game/pause", {"reason": reason})

    def resume_game(self) -> dict[str, Any]:
        return self._post("/api/game/resume", None)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._send("GET", path, params=params).json()

    def _post(self, path: str, body: dict[str, Any] | None) -> dict[str, Any]:
        return self._send("POST", path, json=body).json()

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            headers = {"X-Nexarm-Player": self.player_token} if self.player_token else None
            response = self._http.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as error:
            raise ArmError(
                f"could not reach the arm's web server at {self._http.base_url}: {error}. "
                "Ask the person you work for to start it. Agents never start it themselves."
            ) from error
        if response.is_error:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            raise ArmError(f"{response.status_code}: {_words(detail)}")
        return response


def named_state(state: dict[str, Any]) -> dict[str, Any]:
    """The server's state message with each joint by name: where it reads and the last goal sent to it."""
    counts = state.get("counts") or [None] * 6
    goals = state.get("goals") or [None] * 6
    return {
        "connected": state["connected"],
        "busy": state["busy"],
        "joints": {
            joint: {"reading": count, "goal": goal} for joint, count, goal in zip(JOINTS, counts, goals, strict=True)
        },
        "tool": state["pose"],
        "pose_age_s": state["pose_age_s"],
    }


def _words(detail: object) -> str:
    """FastAPI's validation errors as one readable line."""
    if isinstance(detail, list):
        parts: list[str] = []
        for problem in detail:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(problem, dict):
                where = ".".join(str(p) for p in problem.get("loc", []) if p != "body")  # pyright: ignore[reportUnknownArgumentType, reportUnknownMemberType, reportUnknownVariableType]
                parts.append(f"{where}: {problem.get('msg')}")  # pyright: ignore[reportUnknownMemberType]
        return "; ".join(parts)
    return str(detail)
