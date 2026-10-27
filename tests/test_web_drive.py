"""Driving the arm live over `/ws`, against a `FakeArm` whose servos travel at their speed. No real port is opened."""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from test_web import REST, at_rest, base_moves, events_until, settled

from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.protocol import MoveServo
from odd_nexarm.web.app import make_app
from odd_nexarm.web.session import Session

STILL = [0, 0, 0, 0, 0, 0]


@pytest.fixture
def arm() -> FakeArm:
    arm = FakeArm(pose_interval_s=0.05, speed_scale=1.0)
    arm.positions = list(REST)
    return arm


@pytest.fixture
def client(arm: FakeArm, tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(make_app(Session(arm, Library(tmp_path)))) as client:
        settled(client, lambda state: state["counts"] is not None)
        yield client


def drive(socket: WebSocketTestSession, velocity: list[int], seconds: float) -> None:
    """Send `velocity` every 50 ms for `seconds`, as the page does while a key is down."""
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        socket.send_json({"type": "drive", "velocity": velocity})
        time.sleep(0.05)


def base_of(state: dict[str, object], key: str) -> int:
    return cast(list[int], state[key])[0]


def first_reply(socket: WebSocketTestSession) -> dict[str, object]:
    """The next message that is neither a state nor an event, which is a reply to a drive message."""
    while True:
        message: dict[str, object] = socket.receive_json()
        if message["type"] not in ("state", "event"):
            return message


def test_driving_turns_the_base_at_about_the_commanded_rate_and_release_holds_it(
    client: TestClient, arm: FakeArm
) -> None:
    with client.websocket_connect("/ws") as socket:
        drive(socket, [200, 0, 0, 0, 0, 0], 1.0)
        socket.send_json({"type": "drive", "velocity": STILL})
        events = events_until(socket, "finished")
    state = at_rest(client)
    moves = base_moves(arm)
    counts = cast(list[int], state["counts"])
    turned = counts[0] - REST[0]
    assert (events, counts[1:], base_of(state, "goals")) == (
        [("started", "drive"), ("finished", "drive")],
        REST[1:],
        counts[0],
    )
    assert 160 <= turned <= 210, f"turned {turned} counts in 1 s at 200 counts/s"
    # Each move runs half a second ahead and is topped up before the base gets there, so a 1 s drive is a handful
    # of moves, not one every poll.
    assert len(moves) <= 8, f"sent {len(moves)} moves in 1 s"


def test_a_drive_creeps_from_the_last_goal_so_a_sagging_elbow_does_not_drop(client: TestClient, arm: FakeArm) -> None:
    arm.sag[2] = 17
    with client.websocket_connect("/ws") as socket:
        drive(socket, [0, 0, 100, 0, 0, 0], 0.4)
        socket.send_json({"type": "drive", "velocity": STILL})
        events_until(socket, "finished")
        first = at_rest(client)
        drive(socket, [0, 0, 100, 0, 0, 0], 0.4)
        socket.send_json({"type": "drive", "velocity": STILL})
        events_until(socket, "finished")
    second = at_rest(client)
    elbow = [(cast(list[int], state["goals"])[2] - cast(list[int], state["counts"])[2]) for state in (first, second)]
    climbed = cast(list[int], second["goals"])[2] - cast(list[int], first["goals"])[2]
    assert elbow == [17, 17]
    assert 15 <= climbed <= 45, f"the second drive moved the elbow's goal {climbed} counts at 100 counts/s for 0.4 s"


def test_with_no_drive_message_for_300_ms_the_drive_ends_and_holds(client: TestClient, arm: FakeArm) -> None:
    with client.websocket_connect("/ws") as socket:
        drive(socket, [200, 0, 0, 0, 0, 0], 0.4)
        events = events_until(socket, "finished", timeout_s=1.0)
    state = at_rest(client)
    assert events == [("started", "drive"), ("finished", "drive")]
    assert REST[0] + 60 <= base_of(state, "counts") <= REST[0] + 150
    assert base_of(state, "goals") == base_of(state, "counts")


def test_stop_ends_a_drive_and_a_key_still_down_does_nothing_until_released(client: TestClient, arm: FakeArm) -> None:
    with client.websocket_connect("/ws") as socket:
        drive(socket, [200, 0, 0, 0, 0, 0], 0.3)
        client.post("/api/stop")
        drive(socket, [200, 0, 0, 0, 0, 0], 0.5)
        refused = first_reply(socket)
        held = at_rest(client)
        socket.send_json({"type": "drive", "velocity": STILL})
        drive(socket, [-200, 0, 0, 0, 0, 0], 0.3)
        socket.send_json({"type": "drive", "velocity": STILL})
        events_until(socket, "finished")
    again = at_rest(client)
    assert refused == {
        "type": "refused",
        "action": "drive",
        "message": "stopped. Let go of every key, button, and stick to drive again",
    }
    # 0.3 s at 200 counts/s is 60 counts. Another 0.5 s of driving after the stop would add about 100.
    assert base_of(held, "counts") <= REST[0] + 90
    assert base_of(again, "counts") < base_of(held, "counts") - 30


def test_after_a_stop_a_pause_in_drive_messages_also_lets_driving_start_again(client: TestClient) -> None:
    with client.websocket_connect("/ws") as socket:
        drive(socket, [200, 0, 0, 0, 0, 0], 0.2)
        client.post("/api/stop")
        stopped = at_rest(client)
        time.sleep(0.4)
        drive(socket, [200, 0, 0, 0, 0, 0], 0.3)
        socket.send_json({"type": "drive", "velocity": STILL})
        events_until(socket, "finished")
    assert base_of(at_rest(client), "counts") > base_of(stopped, "counts") + 30


def test_a_drive_while_a_move_runs_is_refused_as_busy(client: TestClient) -> None:
    client.post("/api/move", json={"targets": [2329, None, None, None, None, None], "duration_s": 1.5})
    with client.websocket_connect("/ws") as socket:
        socket.send_json({"type": "drive", "velocity": [0, 200, 0, 0, 0, 0]})
        reply = first_reply(socket)
    client.post("/api/stop")
    assert reply == {"type": "refused", "action": "drive", "message": "busy with move"}


def test_a_drive_stops_short_of_the_safe_range_edge(client: TestClient, arm: FakeArm) -> None:
    arm.positions[0] = 3700
    settled(client, lambda state: base_of(state, "counts") == 3700)
    with client.websocket_connect("/ws") as socket:
        drive(socket, [300, 0, 0, 0, 0, 0], 0.6)
        socket.send_json({"type": "drive", "velocity": STILL})
        events_until(socket, "finished")
    assert (max(base_moves(arm)), base_of(at_rest(client), "counts")) == (3735, 3735)


def test_a_drive_starts_from_where_a_servo_reads_when_it_is_far_from_its_last_goal(
    client: TestClient, arm: FakeArm
) -> None:
    client.post("/api/move", json={"targets": [2179, None, None, None, None, None], "duration_s": 0.3})
    at_rest(client)
    arm.positions[0] = 2600
    settled(client, lambda state: base_of(state, "counts") == 2600)
    sent = len(base_moves(arm))
    with client.websocket_connect("/ws") as socket:
        drive(socket, [300, 0, 0, 0, 0, 0], 0.2)
        socket.send_json({"type": "drive", "velocity": STILL})
        events_until(socket, "finished")
    # Creeping from the old goal, 2179, would swing the base back over 400 counts.
    assert min(base_moves(arm)[sent:]) >= 2600


def test_a_servo_held_back_by_its_load_keeps_its_goal_close_and_stops_where_it_reads(
    client: TestClient, arm: FakeArm
) -> None:
    arm.sag[0] = 80
    with client.websocket_connect("/ws") as socket:
        drive(socket, [300, 0, 0, 0, 0, 0], 1.0)
        socket.send_json({"type": "drive", "velocity": STILL})
        events_until(socket, "finished")
    state = at_rest(client)
    counts, goal = base_of(state, "counts"), base_of(state, "goals")
    # The base reads 80 short of every goal. Each goal runs at most 150 counts, half a second at 300, past where it
    # should be, and a carried reading keeps where it should be close to where it is.
    assert max(base_moves(arm)) - counts <= 80 + 150 + 30, f"a goal ran {max(base_moves(arm)) - counts} counts ahead"
    assert goal - counts == 80


def test_a_drive_faster_than_the_limit_is_refused_and_sends_nothing(client: TestClient, arm: FakeArm) -> None:
    with client.websocket_connect("/ws") as socket:
        socket.send_json({"type": "drive", "velocity": [1001, 0, 0, 0, 0, 0]})
        reply = first_reply(socket)
    assert (reply, [command for command in arm.received if isinstance(command, MoveServo)]) == (
        {"type": "refused", "action": "drive", "message": "Input should be less than or equal to 1000"},
        [],
    )
