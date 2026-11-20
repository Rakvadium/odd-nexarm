"""The web server through FastAPI's `TestClient`, over a `FakeArm` whose servos travel at their speed. No real port
is opened."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.protocol import MoveServo
from odd_nexarm.web.app import make_app
from odd_nexarm.web.session import Busy, Session

REST = [2029, 2078, 2032, 2113, 2048, 2048]


class Unpluggable(FakeArm):
    """A fake arm whose cable can be pulled: after `unplug`, every read raises, as pyserial does."""

    unplugged = False

    def read(self) -> bytes:
        if self.unplugged:
            raise OSError("the device is gone")
        return super().read()


@pytest.fixture
def arm() -> Unpluggable:
    arm = Unpluggable(pose_interval_s=0.05, speed_scale=1.0)
    arm.positions = list(REST)
    return arm


@pytest.fixture
def client(arm: Unpluggable, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(make_app(Session(arm, Library(tmp_path)))) as client:
        settled(client, lambda state: state["counts"] is not None)
        yield client


def idle(state: dict[str, object]) -> bool:
    return state["busy"] is None


def settled(
    client: TestClient, done: Callable[[dict[str, object]], bool] = idle, timeout_s: float = 5.0
) -> dict[str, object]:
    """Poll `/api/state` until `done(state)`, or for `timeout_s`, and return the last state."""
    deadline = time.monotonic() + timeout_s
    while True:
        state: dict[str, object] = client.get("/api/state").json()
        if done(state) or time.monotonic() > deadline:
            return state
        time.sleep(0.02)


def at_rest(client: TestClient) -> dict[str, object]:
    """Wait until the arm is idle and its counts have stopped changing, and return that state.

    A move ends once each servo reads within 30 counts of its goal, so a servo may still be turning when it does.
    """
    state = settled(client)
    while True:
        time.sleep(0.15)
        later = settled(client)
        if later["counts"] == state["counts"]:
            return later
        state = later


def events_until(socket: WebSocketTestSession, last_kind: str, timeout_s: float = 5.0) -> list[tuple[str, str]]:
    """Read the stream until an event of `last_kind`, or for `timeout_s`, and return every event's kind and action.

    The stream sends the state at least once a second, so the timeout ends the wait even when nothing happens.
    """
    deadline = time.monotonic() + timeout_s
    events: list[tuple[str, str]] = []
    while (not events or events[-1][0] != last_kind) and time.monotonic() < deadline:
        message = socket.receive_json()
        if message["type"] == "event":
            events.append((message["kind"], message["action"]))
    return events


def base_moves(arm: FakeArm) -> list[int]:
    return [command.position for command in arm.received if isinstance(command, MoveServo) and command.servo == 1]


def test_the_websocket_streams_the_arms_counts_and_pose(client: TestClient) -> None:
    with client.websocket_connect("/ws") as socket:
        state = socket.receive_json()
    age = state.pop("pose_age_s")
    assert state == {
        "type": "state",
        "connected": True,
        "busy": None,
        "counts": REST,
        "goals": [None] * 6,
        "pose": {"x": 200, "y": 0, "z": 200, "pitch": 0.0, "roll": 0, "claw": 0},
    }
    assert 0 <= age < 0.5


def test_a_move_goes_out_as_one_command_and_reports_when_it_finishes(client: TestClient, arm: FakeArm) -> None:
    with client.websocket_connect("/ws") as socket:
        response = client.post("/api/move", json={"targets": [2179, None, None, None, None, None], "duration_s": 0.6})
        events = events_until(socket, "finished")
    state = at_rest(client)
    assert (response.status_code, response.json()) == (200, {"action": "move"})
    assert events == [("started", "move"), ("finished", "move")]
    assert (base_moves(arm), state["counts"], state["goals"]) == (
        [2179],
        [2179, *REST[1:]],
        [2179, None, None, None, None, None],
    )


def test_stop_from_a_request_holds_the_base_partway_through_a_move(client: TestClient, arm: FakeArm) -> None:
    client.post("/api/move", json={"targets": [2329, None, None, None, None, None], "duration_s": 1.5})
    time.sleep(0.4)
    with client.websocket_connect("/ws") as socket:
        stopped = client.post("/api/stop")
        events = events_until(socket, "stopped")
    state = at_rest(client)
    base, goal = cast(list[int], state["counts"])[0], cast(list[int], state["goals"])[0]
    assert (stopped.status_code, events[-1], goal) == (200, ("stopped", "move"), base)
    assert 2029 < base < 2329


def test_stop_with_nothing_moving_holds_the_arm(client: TestClient, arm: FakeArm) -> None:
    assert client.post("/api/stop").status_code == 200
    assert settled(client, lambda state: state["goals"] != [None] * 6)["goals"] == REST


def test_a_move_that_lands_just_after_an_idle_stop_is_busy_and_the_hold_still_runs(
    arm: FakeArm, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Session(arm, Library(tmp_path))
    with TestClient(make_app(session)) as client:
        settled(client, lambda state: state["counts"] is not None)
        late: list[str] = []

        def another_request_lands() -> None:
            try:
                session.move((2179, None, None, None, None, None), 0.6)
                late.append("not busy")
            except Busy as error:
                late.append(str(error))

        mover = session._mover  # pyright: ignore[reportPrivateUsage]
        safe_arm = session._arm  # pyright: ignore[reportPrivateUsage]
        hold = safe_arm.hold

        def slow_hold() -> None:
            time.sleep(0.3)
            hold()

        def stop_after_another_request() -> None:
            # Mover.stop runs after stop() lets go of its lock, so this is where a second request could slip in.
            if not late:
                another_request_lands()
            mover.stop()

        monkeypatch.setattr(safe_arm, "hold", slow_hold)
        monkeypatch.setattr(session, "_mover", SimpleNamespace(stop=stop_after_another_request, move=mover.move))
        client.post("/api/stop")
        state = settled(client, lambda state: state["goals"] != [None] * 6 and idle(state))
    assert (late, state["goals"], base_moves(arm)) == (["busy with hold"], REST, [2029])


def test_a_refused_move_is_409_with_the_reason_and_sends_nothing(client: TestClient, arm: FakeArm) -> None:
    response = client.post("/api/move", json={"targets": [5000, None, None, None, None, None], "duration_s": 1.0})
    assert (response.status_code, response.json(), base_moves(arm)) == (
        409,
        {"detail": "servo 1 target 5000 is outside its safe range 0..4095"},
        [],
    )


def test_a_command_while_a_move_runs_is_409_busy(client: TestClient) -> None:
    client.post("/api/move", json={"targets": [2329, None, None, None, None, None], "duration_s": 1.5})
    busy = client.post("/api/jog", json={"servo": 2, "delta_counts": 10, "duration_s": 0.5})
    client.post("/api/stop")
    assert (busy.status_code, busy.json()) == (409, {"detail": "busy with move"})


@pytest.mark.parametrize(
    "body",
    [
        {"servo": 1, "delta_counts": 101, "duration_s": 0.5},
        {"servo": 1, "delta_counts": -101, "duration_s": 0.5},
        {"servo": 7, "delta_counts": 10, "duration_s": 0.5},
        {"servo": 1, "delta_counts": 10, "duration_s": 0},
        {"servo": 1, "delta_counts": "10", "duration_s": 0.5},
    ],
)
def test_a_jog_out_of_bounds_is_422_and_sends_nothing(client: TestClient, arm: FakeArm, body: object) -> None:
    assert (client.post("/api/jog", json=body).status_code, arm.received) == (422, [])


def test_a_jog_moves_one_servo_from_where_it_is(client: TestClient) -> None:
    response = client.post("/api/jog", json={"servo": 1, "delta_counts": -50, "duration_s": 0.3})
    assert (response.json(), at_rest(client)["counts"]) == ({"action": "jog servo 1"}, [1979, *REST[1:]])


def test_a_recorded_pose_plays_back_and_is_not_overwritten_without_the_flag(client: TestClient) -> None:
    client.post("/api/move", json={"targets": [2129, None, None, None, None, None], "duration_s": 0.3})
    at_rest(client)
    recorded = client.post("/api/poses/turned", json={})
    again = client.post("/api/poses/turned")
    client.post("/api/move", json={"targets": [2029, None, None, None, None, None], "duration_s": 0.3})
    at_rest(client)
    played = client.post("/api/poses/turned/play", json={"duration_s": 0.3})
    assert (recorded.status_code, recorded.json()) == (200, {"name": "turned", "counts": [2129, *REST[1:]]})
    assert (again.status_code, again.json()) == (
        409,
        {"detail": "pose turned exists. Send overwrite: true to replace it."},
    )
    assert (played.json(), at_rest(client)["counts"]) == ({"action": "pose turned"}, [2129, *REST[1:]])
    assert client.get("/api/poses").json() == {"poses": ["turned"]}
    assert client.post("/api/poses/turned", json={"overwrite": True}).status_code == 200


def test_a_bad_or_missing_pose_name_is_422(client: TestClient) -> None:
    bad = client.post("/api/poses/Bad Name", json={})
    missing = client.post("/api/poses/nowhere/play", json={"duration_s": 1.0})
    assert (bad.status_code, missing.status_code, client.get("/api/poses").json()) == (422, 422, {"poses": []})


def test_a_dropped_connection_reads_disconnected_and_refuses_commands(client: TestClient, arm: Unpluggable) -> None:
    with client.websocket_connect("/ws") as socket:
        arm.unplugged = True
        events = events_until(socket, "disconnected")
    state = settled(client, lambda state: not state["connected"])
    move = client.post("/api/move", json={"targets": [2129, None, None, None, None, None], "duration_s": 0.3})
    assert (events, state["connected"], state["busy"]) == ([("disconnected", "")], False, None)
    assert (move.status_code, move.json()) == (503, {"detail": "the arm is disconnected"})
    assert client.post("/api/stop").status_code == 200


def test_the_page_and_its_scripts_are_checked_for_changes_on_every_load(client: TestClient) -> None:
    # A browser that cached an old drive.js kept the Home button doing nothing after the server was updated.
    pages = [client.get(path) for path in ("/", "/static/drive.js")]
    assert [(page.status_code, page.headers.get("cache-control")) for page in pages] == [(200, "no-cache")] * 2
