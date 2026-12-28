"""The HTTP API and the `/ws` state stream, over one `Session`. Message shapes are in docs/web.md.

Every handler is thin. It checks the request's shape, asks the session, and turns the session's errors into status
codes. The safety layer decides what reaches the arm, so nothing here repeats its rules.
"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from odd_nexarm.calibration import Projection, draw_grid, draw_tool
from odd_nexarm.cameras import Camera, Frame, jpeg, rescale
from odd_nexarm.motion import LibraryError
from odd_nexarm.motion.drive import MAX_VELOCITY
from odd_nexarm.motion.plan import per_servo
from odd_nexarm.motion.trajectory import JOINTS, JointKey, Key, ToolKey, Trajectory
from odd_nexarm.motion.trajectory import MAX_DURATION_S as MAX_TRAJECTORY_S
from odd_nexarm.runs import Recorder, RunError
from odd_nexarm.safety import DEFAULT_LIMITS, Refused
from odd_nexarm.scenes import Scene, SceneError, Scenes

from .games_api import GameHost, game_routes
from .session import Busy, Disconnected, Event, Session, State

MAX_JOG_COUNTS = 100
"""The furthest one jog goes. A move goes further."""
MAX_DURATION_S = 60.0
FIRST_KEY_S = 0.05
"""When a first keyframe at 0 s goes, as soon as the next goal can."""
LIVE_EVERY_S = 0.1
"""How often a live camera stream sends a frame."""
PART_HEADER = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
"""What starts each frame of a live camera stream, a multipart response the browser shows as video."""
PART_END = bytes([13, 10])
"""What ends each frame: a carriage return and a line feed."""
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


type Joint = Literal["base", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper"]


class Lax(BaseModel):
    """A request body that takes 2100.0 for 2100, for callers such as language models. Unknown fields are refused."""

    model_config = ConfigDict(extra="forbid")


class ToolPose(Lax):
    x: float | None = None
    y: float | None = None
    z: float | None = None
    pitch: float | None = None
    roll: float | None = None
    claw: float | None = None


class Keyframe(Lax):
    at_s: Annotated[float, Field(ge=0, le=MAX_TRAJECTORY_S)]
    joints: dict[Joint, int] | None = None
    tool: ToolPose | None = None

    def key(self) -> Key:
        if (self.joints is None) == (self.tool is None):
            raise ValueError(f"the keyframe at {self.at_s:g} s needs joints or tool, and not both")
        if self.joints is not None:
            joints = self.joints
            return JointKey(self.at_s, per_servo(joints.get(name) for name in JOINTS))  # pyright: ignore[reportArgumentType]
        assert self.tool is not None
        t = self.tool
        return ToolKey(self.at_s, (t.x, t.y, t.z, t.pitch, t.roll, t.claw))


class RunRequest(Strict):
    model: Annotated[str, Field(min_length=1)]
    task: Annotated[str, Field(min_length=1)]


class StopRunRequest(Strict):
    result: Literal["success", "failure", "stopped"]
    notes: str = ""


class SceneRequest(Lax):
    notes: str = ""


def scene_message(scene: Scene) -> dict[str, object]:
    return {"name": scene.name, "saved_at": scene.saved_at, "notes": scene.notes, "cameras": scene.cameras}


class TrajectoryRequest(Lax):
    keyframes: Annotated[list[Keyframe], Field(min_length=1)]
    relative: bool = False
    wait: bool = False
    """Answer once the trajectory ends, instead of once it is handed over."""


type CountsPerSecond = Annotated[float, Field(ge=-MAX_VELOCITY, le=MAX_VELOCITY)]


class DriveMessage(Strict):
    """What the page sends on `/ws` while a key, button, or stick is held, and once with all zeros on release."""

    type: Literal["drive"]
    velocity: Annotated[list[CountsPerSecond], Field(min_length=6, max_length=6)]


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


def drive_refused(message: str) -> dict[str, object]:
    return {"type": "refused", "action": "drive", "message": message}


def odd_design_problem(folder: Path) -> str | None:
    """What keeps the drive page from loading odd-design out of `folder`, or None when nothing does."""
    if not (folder / "src" / "css" / "index.css").is_file():
        return f"No odd-design at {folder}. Pass --odd-design with the folder of an odd-design checkout."
    if not (folder / "dist" / "js" / "enhance.js").is_file():
        return f"odd-design at {folder} is not built. Run `bun run build` in that folder, then restart this server."
    return None


def outcome_message(event: Event | None) -> dict[str, object] | None:
    return {"kind": event.kind, "message": event.message} if event else None


def make_app(
    session: Session,
    odd_design: Path | None = None,
    cameras: Sequence[Camera] = (),
    scenes: Scenes | None = None,
    projections: dict[str, Projection] | None = None,
    recorder: Recorder | None = None,
) -> FastAPI:
    """The app over `session`. It starts the session and `cameras` when the server starts and closes them when the
    server stops. `scenes` keeps saved scenes, in `scenes/` by default. `projections` are the cameras' calibrations,
    by camera name, for drawing the table grid on their pictures. `recorder` records runs, in `runs/` by default.

    `odd_design` is the odd-design checkout the drive page loads its styles and behaviors from. Without it the
    page cannot load them.
    """
    by_name = {camera.name: camera for camera in cameras}
    saved = scenes or Scenes()
    grids = projections or {}

    def pose_now() -> dict[str, object] | None:
        pose = session.state.pose
        if pose is None:
            return None
        return {"x": pose.x, "y": pose.y, "z": pose.z, "pitch": pose.pitch, "roll": pose.roll, "claw": pose.claw}

    runs = recorder or Recorder(cameras=cameras, pose=pose_now)
    session.listeners.append(lambda event: runs.event(event.kind, action=event.action, message=event.message))
    games = GameHost(on_event=lambda kind, data: runs.event(kind, **data), on_turn=session.stop)
    turn = [Depends(games.guard)]
    """While a game runs, only the player whose turn it is may move the arm."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        session.start()
        for camera in cameras:
            camera.start()
        ticker = asyncio.create_task(games.run_ticker())
        yield
        ticker.cancel()
        if runs.current is not None:
            runs.stop("stopped", "the server stopped")
        for camera in cameras:
            camera.close()
        session.close()

    app = FastAPI(title="odd-nexarm", lifespan=lifespan)
    app.include_router(game_routes(games))

    @app.middleware("http")
    async def revalidate(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        """Tell the browser to check every file with the server before it uses its copy, so the page never runs an
        old script after an update. Without a header, a browser may reuse a cached script for hours."""
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(Refused)
    @app.exception_handler(Busy)
    async def conflict(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(Disconnected)
    async def disconnected(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=503)

    @app.exception_handler(SceneError)
    async def bad_scene(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=404 if "no scene" in str(error) else 422)

    @app.exception_handler(RunError)
    async def bad_run(_: Request, error: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, status_code=404 if "no run" in str(error) else 409)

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

    @app.post("/api/move", dependencies=turn)
    def move(request: MoveRequest) -> dict[str, object]:
        targets = request.targets
        session.move((targets[0], targets[1], targets[2], targets[3], targets[4], targets[5]), request.duration_s)
        return {"action": "move"}

    @app.post("/api/jog", dependencies=turn)
    def jog(request: JogRequest) -> dict[str, object]:
        session.jog(request.servo, request.delta_counts, request.duration_s)
        return {"action": f"jog servo {request.servo}"}

    @app.get("/api/poses")
    def poses() -> dict[str, object]:
        return {"poses": session.library.poses()}

    @app.get("/api/sequences")
    def sequences() -> dict[str, object]:
        return {"sequences": session.library.sequences()}

    @app.get("/api/poses/{name}")
    def pose(name: str) -> dict[str, object]:
        """The counts saved as pose `name`, servo 1 first, null for a servo it leaves alone."""
        return {"name": name, "counts": list(session.library.pose(name))}

    @app.post("/api/poses/{name}/play", dependencies=turn)
    def play_pose(name: str, request: PlayRequest) -> dict[str, object]:
        session.play_pose(name, request.duration_s)
        return {"action": f"pose {name}"}

    @app.post("/api/sequences/{name}/play", dependencies=turn)
    def play_sequence(name: str) -> dict[str, object]:
        session.play_sequence(name)
        return {"action": f"sequence {name}"}

    @app.post("/api/poses/{name}")
    def record_pose(name: str, request: RecordRequest | None = None) -> dict[str, object]:
        if name in session.library.poses() and not (request and request.overwrite):
            raise HTTPException(409, f"pose {name} exists. Send overwrite: true to replace it.")
        return {"name": name, "counts": list(session.record_pose(name))}

    @app.post("/api/trajectory", dependencies=turn)
    def trajectory(request: TrajectoryRequest) -> dict[str, object]:
        """Play keyframes from now, replacing any running trajectory. See docs/web.md."""
        try:
            keys = tuple(keyframe.key() for keyframe in request.keyframes)
            if keys[0].at_s == 0:
                # "Start here, now" is a natural first keyframe, so it goes right away instead of being refused.
                keys = (replace(keys[0], at_s=FIRST_KEY_S), *keys[1:])
            plan = Trajectory(keys, relative=request.relative)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        runs.event("request", keyframes=[k.model_dump(exclude_none=True) for k in request.keyframes])
        number = session.play(plan)
        ended = session.outcome(number, plan.end_s + 10) if request.wait else None
        return {"id": number, "outcome": outcome_message(ended), "state": state_message(session.state)}

    @app.get("/api/trajectory/{number}")
    def trajectory_outcome(
        number: int, wait_s: Annotated[float, Query(ge=0, le=MAX_TRAJECTORY_S)] = 0
    ) -> dict[str, object]:
        """How trajectory `number` ended, waiting up to `wait_s` for it. `outcome` is null while it runs."""
        try:
            ended = session.outcome(number, wait_s)
        except KeyError as error:
            raise HTTPException(404, error.args[0]) from error
        return {"id": number, "outcome": outcome_message(ended), "state": state_message(session.state)}

    def overlay(frame: Frame, projection: Projection) -> Frame:
        """`frame` with the table grid, and the ring under the gripper when a pose has come."""
        picture = draw_grid(frame, projection)
        pose = session.state.pose
        return draw_tool(picture, projection, pose.x, pose.y, pose.z) if pose is not None else picture

    @app.get("/api/cameras")
    def camera_list() -> dict[str, object]:
        return {
            "cameras": [
                {"name": camera.name, "problem": camera.problem, "calibrated": camera.name in grids}
                for camera in cameras
            ]
        }

    @app.get("/api/cameras/{name}.jpg")
    def snapshot(name: str, width: Annotated[int | None, Query(ge=32, le=4096)] = None, grid: bool = False) -> Response:
        """The newest frame from camera `name` as a JPEG, scaled down to `width` pixels wide. With `grid`, a
        calibrated camera's picture carries the table grid in mm."""
        camera = by_name.get(name)
        if camera is None:
            raise HTTPException(404, f"no camera named {name}. The cameras are {', '.join(by_name) or 'none'}.")
        latest = camera.latest()
        if latest is None:
            raise HTTPException(503, f"camera {name} has no picture yet: {camera.problem}")
        frame, at = latest
        if grid and name in grids:
            frame = overlay(frame, grids[name])
        headers = {"X-Frame-Age-S": f"{time.monotonic() - at:.3f}"}
        picture = jpeg(frame, width)
        if not grid:
            # Agents look with plain pictures, so a run keeps each one as the agent saw it.
            runs.look(name, picture)
        return Response(picture, media_type="image/jpeg", headers=headers)

    @app.get("/api/cameras/{name}.mjpg")
    async def live(name: str, width: Annotated[int, Query(ge=32, le=4096)] = 960, grid: bool = False) -> Response:
        """Camera `name` as a live MJPEG stream at about 10 frames a second, to watch in a browser. The server holds
        the webcams, so other programs cannot open them while it runs."""
        camera = by_name.get(name)
        if camera is None:
            raise HTTPException(404, f"no camera named {name}. The cameras are {', '.join(by_name) or 'none'}.")

        async def frames() -> AsyncGenerator[bytes]:
            while True:
                latest = camera.latest()
                if latest is not None:
                    frame = overlay(latest[0], grids[name]) if grid and name in grids else latest[0]
                    picture = await asyncio.to_thread(jpeg, frame, width)
                    yield PART_HEADER + picture + PART_END
                await asyncio.sleep(LIVE_EVERY_S)

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")

    @app.get("/api/scenes")
    def scene_list() -> dict[str, object]:
        return {"scenes": saved.names()}

    @app.post("/api/scenes/{name}")
    def save_scene(name: str, request: SceneRequest | None = None) -> dict[str, object]:
        """Save a picture from every camera that has one, and the notes, as scene `name`."""
        pictures = {camera.name: jpeg(latest[0]) for camera in cameras if (latest := camera.latest()) is not None}
        scene = saved.save(name, request.notes if request else "", pictures)
        runs.event("scene", name=scene.name, notes=scene.notes)
        return scene_message(scene)

    @app.get("/api/scenes/{name}")
    def scene(name: str) -> dict[str, object]:
        return scene_message(saved.get(name))

    @app.get("/api/scenes/{name}/{camera}.jpg")
    def scene_picture(name: str, camera: str, width: Annotated[int | None, Query(ge=32, le=4096)] = None) -> Response:
        picture = saved.picture(name, camera)
        if width is not None:
            picture = rescale(picture, width)
        return Response(picture, media_type="image/jpeg")

    @app.get("/api/runs")
    def run_list() -> dict[str, object]:
        """Every recorded run, and the one recording now, if any."""
        current = runs.current
        return {"recording": current.id if current else None, "runs": runs.runs()}

    @app.post("/api/runs")
    def start_run(request: RunRequest) -> dict[str, object]:
        """Start recording a run, then beep once so a camera that records sound can line its clip up with it."""
        run = runs.start(request.model, request.task)
        try:
            session.beep()
            runs.event("sync_beep")
        except (Busy, Disconnected, Refused) as error:
            runs.event("sync_beep_failed", message=str(error))
        return {"id": run.id, "folder": str(run.folder)}

    @app.post("/api/runs/stop")
    def stop_run(request: StopRunRequest) -> dict[str, object]:
        return runs.stop(request.result, request.notes)

    @app.post("/api/runs/{run_id}/transcript")
    def save_transcript(run_id: str, messages: list[dict[str, object]]) -> dict[str, object]:
        """Save an agent's messages as the run's transcript, for the video's thinking panel."""
        return {"id": run_id, "path": str(runs.transcript(run_id, messages)), "messages": len(messages)}

    def drive(text: str) -> dict[str, object] | None:
        """Pass one drive message to the session. A `refused` reply for the sender alone, or None when it went in."""
        try:
            session.drive(per_servo(DriveMessage.model_validate_json(text).velocity))
        except ValidationError as error:
            return drive_refused(". ".join(problem["msg"] for problem in error.errors()))
        except (Busy, Refused, Disconnected) as error:
            return drive_refused(str(error))
        return None

    async def send_updates(socket: WebSocket) -> None:
        """Send the state now and on every change, and each new event once."""
        version, event_id = -1, 0
        while True:
            state = await asyncio.to_thread(session.wait, version, HEARTBEAT_S)
            for event in session.events_after(event_id):
                await socket.send_json(event_message(event))
                event_id = event.id
            await socket.send_json(state_message(state))
            version = state.version

    @app.websocket("/ws")
    async def stream(socket: WebSocket) -> None:
        """Stream updates to the page, and read its drive messages meanwhile."""
        await socket.accept()
        sending = asyncio.create_task(send_updates(socket))
        try:
            while True:
                reply = drive(await socket.receive_text())
                if reply is not None:
                    await socket.send_json(reply)
        except WebSocketDisconnect:
            pass
        finally:
            sending.cancel()
            # Collects the sender's error too, such as a send after the page went away, so nothing logs it as lost.
            await asyncio.gather(sending, return_exceptions=True)

    return app
