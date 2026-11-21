"""Recording runs through the web server, over a `FakeArm` and a `FakeCamera`. No real port or webcam is opened."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import cv2
import pytest
from fastapi.testclient import TestClient
from test_web import REST, settled

from odd_nexarm.cameras import FakeCamera
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.protocol import Beep
from odd_nexarm.runs import Recorder
from odd_nexarm.scenes import Scenes
from odd_nexarm.web.app import make_app
from odd_nexarm.web.session import Session


@pytest.fixture
def arm() -> FakeArm:
    arm = FakeArm(pose_interval_s=0.05, speed_scale=1.0)
    arm.positions = list(REST)
    return arm


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "runs"


@pytest.fixture
def client(arm: FakeArm, folder: Path, tmp_path: Path) -> Iterator[TestClient]:
    camera = FakeCamera("ShortSide", width=640, height=360)
    session = Session(arm, Library(tmp_path))
    recorder = Recorder(folder, cameras=[camera], pose=lambda: {"x": 200, "z": 100})
    app = make_app(session, cameras=[camera], scenes=Scenes(tmp_path / "scenes"), recorder=recorder)
    with TestClient(app) as client:
        settled(client, lambda state: state["counts"] is not None)
        yield client


def timeline(run: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (run / "timeline.jsonl").read_text(encoding="utf-8").splitlines()]


def test_a_run_records_motions_looks_scenes_and_poses_and_ends_with_a_scorecard(
    client: TestClient, arm: FakeArm, folder: Path
) -> None:
    started = client.post("/api/runs", json={"model": "Opus 5.5", "task": "pick up the red die"}).json()
    run = Path(started["folder"])
    assert started["id"].endswith("-opus-5-5") and client.get("/api/runs").json()["recording"] == started["id"]
    assert any(isinstance(m, Beep) for m in arm.received)

    client.post("/api/trajectory", json={"keyframes": [{"at_s": 0.3, "joints": {"base": 2229}}], "wait": True})
    client.get("/api/cameras/ShortSide.jpg", params={"width": 320})
    client.get("/api/cameras/ShortSide.jpg", params={"grid": True})
    client.post("/api/scenes/start", json={"notes": "red die at x 300"})
    settled(client, lambda _: (run / "timeline.jsonl").read_text().count('"pose"') >= 2)
    scorecard = client.post("/api/runs/stop", json={"result": "success", "notes": "clean"}).json()

    kinds = [event["kind"] for event in timeline(run)]
    assert kinds[0] == "run_started" and kinds[-1] == "run_stopped"
    assert kinds.index("sync_beep") < kinds.index("request")
    motion = [e["kind"] for e in timeline(run) if e["kind"] == "request" or e.get("action") == "trajectory 1"]
    assert motion == ["request", "started", "finished"]
    assert next(e for e in timeline(run) if e["kind"] == "scene")["notes"] == "red die at x 300"
    assert (scorecard["result"], scorecard["motions"], scorecard["looks"], scorecard["refused"]) == ("success", 1, 1, 0)
    assert json.loads((run / "scorecard.json").read_text()) == scorecard
    assert [p.name for p in (run / "looks").iterdir()] == ["0001-ShortSide.jpg"]
    assert client.get("/api/runs").json() == {"recording": None, "runs": [started["id"]]}


def test_the_video_holds_a_frame_for_every_thirtieth_of_a_second(client: TestClient) -> None:
    run = Path(client.post("/api/runs", json={"model": "m", "task": "t"}).json()["folder"])
    settled(client, lambda _: (run / "timeline.jsonl").read_text().count('"pose"') >= 5)
    duration = client.post("/api/runs/stop", json={"result": "stopped"}).json()["duration_s"]
    video = cv2.VideoCapture(str(run / "video" / "ShortSide.mp4"))
    frames = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
    video.release()
    assert abs(frames - duration * 30) <= 3


def test_only_one_run_records_at_a_time_and_stopping_none_is_409(client: TestClient) -> None:
    client.post("/api/runs", json={"model": "m", "task": "t"})
    assert client.post("/api/runs", json={"model": "n", "task": "t"}).status_code == 409
    client.post("/api/runs/stop", json={"result": "failure"})
    assert client.post("/api/runs/stop", json={"result": "failure"}).status_code == 409


def test_a_transcript_is_saved_into_its_run_folder(client: TestClient) -> None:
    started = client.post("/api/runs", json={"model": "m", "task": "t"}).json()
    client.post("/api/runs/stop", json={"result": "success"})
    messages = [{"role": "user", "text": "pick up the die"}]
    assert client.post(f"/api/runs/{started['id']}/transcript", json=messages).json()["messages"] == 1
    assert json.loads((Path(started["folder"]) / "transcript.json").read_text()) == messages
    assert client.post("/api/runs/..%2Fescape/transcript", json=messages).status_code == 404


def test_nothing_is_written_while_no_run_records(client: TestClient, folder: Path) -> None:
    client.get("/api/cameras/ShortSide.jpg")
    client.post("/api/trajectory", json={"keyframes": [{"at_s": 0.2, "joints": {"base": 2100}}], "wait": True})
    assert not folder.exists()
