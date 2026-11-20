"""Trajectories, cameras, and pose reads through the web server, over a `FakeArm` whose servos travel at their speed
and a `FakeCamera`. No real port or webcam is opened."""

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_web import REST, settled

from odd_nexarm.cameras import FakeCamera
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.protocol import MoveServo, MoveTo
from odd_nexarm.scenes import Scenes
from odd_nexarm.web.app import make_app
from odd_nexarm.web.session import Session


@pytest.fixture
def arm() -> FakeArm:
    arm = FakeArm(pose_interval_s=0.05, speed_scale=1.0)
    arm.positions = list(REST)
    return arm


@pytest.fixture
def camera() -> FakeCamera:
    return FakeCamera("ShortSide", width=640, height=360)


@pytest.fixture
def client(arm: FakeArm, camera: FakeCamera, tmp_path: Path) -> Iterator[TestClient]:
    app = make_app(Session(arm, Library(tmp_path)), cameras=[camera], scenes=Scenes(tmp_path / "scenes"))
    with TestClient(app) as client:
        settled(client, lambda state: state["counts"] is not None)
        yield client


def trajectory(client: TestClient, keyframes: list[dict[str, Any]], **options: object) -> dict[str, Any]:
    response = client.post("/api/trajectory", json={"keyframes": keyframes, **options})
    assert response.status_code == 200, response.text
    return response.json()


def test_a_waited_trajectory_answers_when_it_finishes_with_the_arm_there(client: TestClient) -> None:
    answer = trajectory(client, [{"at_s": 0.4, "joints": {"base": 2229, "gripper": 1600}}], wait=True)
    assert (answer["id"], answer["outcome"]) == (1, {"kind": "finished", "message": ""})
    assert answer["state"]["counts"][0] == 2229 and answer["state"]["counts"][5] == 1600


def test_without_wait_it_answers_at_once_and_the_outcome_can_be_waited_for(client: TestClient) -> None:
    started = time.monotonic()
    answer = trajectory(client, [{"at_s": 0.5, "joints": {"base": 2229}}])
    assert answer["outcome"] is None and time.monotonic() - started < 0.4
    later = client.get(f"/api/trajectory/{answer['id']}", params={"wait_s": 3}).json()
    assert later["outcome"] == {"kind": "finished", "message": ""}


def test_a_new_trajectory_replaces_a_running_one_and_carries_on_from_where_it_was(
    client: TestClient, arm: FakeArm
) -> None:
    first = trajectory(client, [{"at_s": 1.0, "joints": {"base": 2829}}])
    time.sleep(0.4)
    second = trajectory(client, [{"at_s": 0.3, "joints": {"base": 50}}], relative=True, wait=True)
    replaced = client.get(f"/api/trajectory/{first['id']}").json()["outcome"]
    assert replaced == {"kind": "replaced", "message": f"by trajectory {second['id']}"}
    assert second["outcome"]["kind"] == "finished"
    base = [m.position for m in arm.received if isinstance(m, MoveServo) and m.servo == 1]
    assert 2029 < base[-1] < 2829 and base[-1] == second["state"]["goals"][0]


def test_tool_keyframes_reach_the_arm_as_move_to(client: TestClient, arm: FakeArm) -> None:
    trajectory(client, [{"at_s": 0.3, "tool": {"z": 150, "claw": -40}}], wait=True)
    last = [m for m in arm.received if isinstance(m, MoveTo)][-1]
    assert (last.x, last.y, last.z, last.claw) == (200, 0, 150, -40)


def test_a_stop_ends_a_trajectory_as_stopped(client: TestClient) -> None:
    answer = trajectory(client, [{"at_s": 2.0, "joints": {"base": 3000}}])
    time.sleep(0.2)
    client.post("/api/stop")
    assert client.get(f"/api/trajectory/{answer['id']}", params={"wait_s": 2}).json()["outcome"]["kind"] == "stopped"


def test_a_keyframe_outside_a_safe_range_is_409_and_sends_nothing(client: TestClient, arm: FakeArm) -> None:
    response = client.post("/api/trajectory", json={"keyframes": [{"at_s": 1, "joints": {"base": 5000}}]})
    assert (response.status_code, response.json()["detail"]) == (
        409,
        "servo 1 target 5000 is outside its safe range 0..4095",
    )
    assert not [m for m in arm.received if isinstance(m, MoveServo)]


@pytest.mark.parametrize(
    "keyframe",
    [{"at_s": 1}, {"at_s": 1, "joints": {"base": 2100}, "tool": {"z": 10}}, {"at_s": -1, "joints": {"base": 2100}}],
)
def test_a_keyframe_of_the_wrong_shape_is_422(client: TestClient, keyframe: dict[str, Any]) -> None:
    assert client.post("/api/trajectory", json={"keyframes": [keyframe]}).status_code == 422


def test_a_trajectory_while_the_page_drives_a_move_is_409_busy(client: TestClient) -> None:
    client.post("/api/move", json={"targets": [2600, None, None, None, None, None], "duration_s": 1.0})
    response = client.post("/api/trajectory", json={"keyframes": [{"at_s": 1, "joints": {"base": 2100}}]})
    assert (response.status_code, response.json()["detail"]) == (
        409,
        "busy with move. Stop it first, or wait for it to end",
    )


def test_a_snapshot_is_a_jpeg_scaled_to_the_width_asked(client: TestClient) -> None:
    response = client.get("/api/cameras/ShortSide.jpg", params={"width": 320})
    assert (response.status_code, response.headers["content-type"], response.content[:2]) == (
        200,
        "image/jpeg",
        b"\xff\xd8",
    )
    assert client.get("/api/cameras").json() == {
        "cameras": [{"name": "ShortSide", "problem": None, "calibrated": False}]
    }


def test_an_unknown_camera_is_404_naming_the_cameras(client: TestClient) -> None:
    response = client.get("/api/cameras/Top.jpg")
    assert (response.status_code, response.json()["detail"]) == (404, "no camera named Top. The cameras are ShortSide.")


def test_the_cameras_start_and_close_with_the_server(arm: FakeArm, camera: FakeCamera, tmp_path: Path) -> None:
    with TestClient(make_app(Session(arm, Library(tmp_path)), cameras=[camera])):
        assert camera.started and not camera.closed
    assert camera.closed


def test_a_saved_pose_reads_back_as_counts(client: TestClient) -> None:
    client.post("/api/poses/home")
    assert client.get("/api/poses/home").json() == {"name": "home", "counts": REST}


def test_an_unknown_trajectory_is_404(client: TestClient) -> None:
    response = client.get("/api/trajectory/7")
    assert (response.status_code, response.json()["detail"]) == (404, "no trajectory 7. The newest is 0.")


def test_a_scene_saves_each_cameras_picture_and_the_notes(client: TestClient) -> None:
    saved = client.post("/api/scenes/start", json={"notes": "red die at x 372, y 3"}).json()
    assert (saved["name"], saved["notes"], saved["cameras"]) == ("start", "red die at x 372, y 3", ["ShortSide"])
    assert client.get("/api/scenes").json() == {"scenes": ["start"]}
    assert client.get("/api/scenes/start/ShortSide.jpg", params={"width": 100}).content[:2] == b"\xff\xd8"
    assert client.get("/api/scenes/done").status_code == 404


def test_a_tool_keyframe_out_of_reach_is_409_before_anything_moves(client: TestClient, arm: FakeArm) -> None:
    response = client.post(
        "/api/trajectory", json={"keyframes": [{"at_s": 1, "tool": {"x": 400, "z": 30, "pitch": -90}}]}
    )
    assert response.status_code == 409 and "is out of reach" in response.json()["detail"]
    assert not [m for m in arm.received if isinstance(m, MoveTo)]


def test_a_first_keyframe_at_0_s_goes_right_away(client: TestClient) -> None:
    keyframes = [{"at_s": 0, "joints": {"gripper": 1700}}, {"at_s": 0.4, "joints": {"base": 2229}}]
    answer = trajectory(client, keyframes, wait=True)
    assert answer["outcome"]["kind"] == "finished" and answer["state"]["counts"][0] == 2229
