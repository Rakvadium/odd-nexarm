"""The HTTP API and the `/ws` state stream, over one `Session`. Message shapes are in docs/web.md.

Every handler is thin. It checks the request's shape, asks the session, and turns the session's errors into status
codes. The safety layer decides what reaches the arm, so nothing here repeats its rules.
"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from odd_nexarm.motion import LibraryError
from odd_nexarm.safety import DEFAULT_LIMITS, Refused

from .session import Busy, Disconnected, Event, Session, State

MAX_JOG_COUNTS = 100
"""The safety layer's step limit. A longer jog would be refused anyway."""
MAX_DURATION_S = 60.0
HEARTBEAT_S = 1.0
"""How often `/ws` sends the state when nothing changed, so `pose_age_s` keeps counting up."""

type Seconds = Annotated[float, Field(gt=0, le=MAX_DURATION_S)]

STATIC = Path(__file__).parent / "static"
"""The drive page: `index.html`, `drive.js`, and `drive.css`."""

log = logging.getLogger(__name__)


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class MoveRequest(Strict):
    targets: Annotated[list[int | None], Field(min_length=6, max_length=6)]
    duration_s: Seconds


class JogRequest(Strict):
    servo: Annotated[int, Field(ge=1, le=6)]
    delta_counts: Annotated[int, Field(ge=-MAX_JOG_COUNTS, le=MAX_JOG_COUNTS)]
    duration_s: Seconds


class PlayRequest(Strict):
    duration_s: Seconds


class RecordRequest(Strict):
    overwrite: bool = False


def state_message(state: State) -> dict[str, object]:
    pose = state.pose
    return {
        "type": "state",
        "connected": state.connected,
        "busy": state.busy,
        "counts": list(pose.positions) if pose else None,
        "goals": list(state.goals),
        "pose": {"x": pose.x, "y": pose.y, "z": pose.z, "pitch": pose.pitch, "roll": pose.roll, "claw": pose.claw}
        if pose
        else None,
        "pose_age_s": round(time.monotonic() - state.pose_at, 3) if state.pose_at is not None else None,
    }


def event_message(event: Event) -> dict[str, object]:
    return {"type": "event", "id": event.id, "kind": event.kind, "action": event.action, "message": event.message}


def odd_design_problem(folder: Path) -> str | None:
    """What keeps the drive page from loading odd-design out of `folder`, or None when nothing does."""
    if not (folder / "src" / "css" / "index.css").is_file():
        return f"No odd-design at {folder}. Pass --odd-design with the folder of an odd-design checkout."
    if not (folder / "dist" / "js" / "enhance.js").is_file():
        return f"odd-design at {folder} is not built. Run `bun run build` in that folder, then restart this server."
    return None


def make_app(session: Session, odd_design: Path | None = None) -> FastAPI:
    """The app over `session`. It starts the session when the server starts and closes it when the server stops.

    `odd_design` is the odd-design checkout the drive page loads its styles and behaviors from. Without it the
    page cannot load them.
    """

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        session.start()
        yield
        session.close()

    app = FastAPI(title="odd-nexarm", lifespan=lifespan)

    @app.exception_handler(Refused)
    @app.exception_handler(Busy)
    async def conflict(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(Disconnected)
    async def disconnected(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=503)

    @app.exception_handler(LibraryError)
    async def bad_library_input(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    if odd_design is not None:
        if problem := odd_design_problem(odd_design):
            log.warning(problem)
        for kind, folder in [("css", odd_design / "src" / "css"), ("js", odd_design / "dist" / "js")]:
            if folder.is_dir():
                app.mount(f"/odd-design/{kind}", StaticFiles(directory=folder), name=f"odd-design-{kind}")

    @app.get("/api/ranges")
    def ranges() -> dict[str, object]:
        """The safe range of each servo, servo 1 first, as `[low, high]` counts."""
        return {"ranges": [list(pair) for pair in DEFAULT_LIMITS.ranges]}

    @app.get("/api/state")
    def get_state() -> dict[str, object]:
        return state_message(session.state)

    @app.post("/api/stop")
    def stop() -> dict[str, object]:
        session.stop()
        return {"action": "stop"}

    @app.post("/api/hold")
    def hold() -> dict[str, object]:
        session.hold()
        return {"action": "hold"}

    @app.post("/api/move")
    def move(request: MoveRequest) -> dict[str, object]:
        targets = request.targets
        session.move((targets[0], targets[1], targets[2], targets[3], targets[4], targets[5]), request.duration_s)
        return {"action": "move"}

    @app.post("/api/jog")
    def jog(request: JogRequest) -> dict[str, object]:
        session.jog(request.servo, request.delta_counts, request.duration_s)
        return {"action": f"jog servo {request.servo}"}

    @app.get("/api/poses")
    def poses() -> dict[str, object]:
        return {"poses": session.library.poses()}

    @app.get("/api/sequences")
    def sequences() -> dict[str, object]:
        return {"sequences": session.library.sequences()}

    @app.post("/api/poses/{name}/play")
    def play_pose(name: str, request: PlayRequest) -> dict[str, object]:
        session.play_pose(name, request.duration_s)
        return {"action": f"pose {name}"}

    @app.post("/api/sequences/{name}/play")
    def play_sequence(name: str) -> dict[str, object]:
        session.play_sequence(name)
        return {"action": f"sequence {name}"}

    @app.post("/api/poses/{name}")
    def record_pose(name: str, request: RecordRequest | None = None) -> dict[str, object]:
        if name in session.library.poses() and not (request and request.overwrite):
            raise HTTPException(409, f"pose {name} exists. Send overwrite: true to replace it.")
        return {"name": name, "counts": list(session.record_pose(name))}

    @app.websocket("/ws")
    async def stream(socket: WebSocket) -> None:
        """Send the state now and on every change, and each new event once."""
        await socket.accept()
        version, event_id = -1, 0
        try:
            while True:
                state = await asyncio.to_thread(session.wait, version, HEARTBEAT_S)
                for event in session.events_after(event_id):
                    await socket.send_json(event_message(event))
                    event_id = event.id
                await socket.send_json(state_message(state))
                version = state.version
        except WebSocketDisconnect:
            pass

    return app
