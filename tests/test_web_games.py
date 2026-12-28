"""Games through the web server, over a `FakeArm`. No real port is opened."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from test_web import REST, settled

from odd_nexarm.agent.api import ArmApi, ArmError
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.runs import Recorder
from odd_nexarm.web.app import make_app
from odd_nexarm.web.session import Session

KEYFRAMES: list[dict[str, Any]] = [{"at_s": 0.2, "joints": {"base": 2100}}]
MOVE = {"keyframes": KEYFRAMES, "wait": True}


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
    app = make_app(Session(arm, Library(tmp_path)), recorder=Recorder(folder))
    with TestClient(app) as client:
        settled(client, lambda state: state["counts"] is not None)
        yield client


def as_player(token: str) -> dict[str, str]:
    return {"X-Nexarm-Player": token}


def new_game(client: TestClient, turn_s: float = 60) -> dict[str, Any]:
    answer = client.post("/api/game", json={"rules": "get your die to the middle", "turn_s": turn_s})
    assert answer.status_code == 200, answer.text
    return answer.json()


def join(client: TestClient, name: str, **extra: object) -> str:
    answer = client.post("/api/game/join", json={"name": name, **extra})
    assert answer.status_code == 200, answer.text
    return answer.json()["token"]


def test_without_a_game_the_arm_moves_as_before(client: TestClient) -> None:
    assert client.post("/api/trajectory", json=MOVE).status_code == 200


def test_during_a_game_only_the_turn_holder_moves_the_arm(client: TestClient) -> None:
    game = new_game(client)
    red, blue = join(client, "red"), join(client, "blue")
    client.post("/api/game/start", headers=as_player(game["host_token"]))
    no_token = client.post("/api/trajectory", json=MOVE)
    assert (no_token.status_code, "X-Nexarm-Player" in no_token.json()["detail"]) == (409, True)
    wrong = client.post("/api/trajectory", json=MOVE, headers=as_player(blue))
    assert (wrong.status_code, wrong.json()["detail"]) == (409, "it is red's turn, with 60 s left. Wait for yours.")
    assert client.post("/api/trajectory", json=MOVE, headers=as_player(red)).status_code == 200
    assert client.post("/api/stop").status_code == 200


def test_a_turn_runs_out_on_its_own_and_stops_the_motion_its_player_started(client: TestClient) -> None:
    game = new_game(client, turn_s=0.6)
    red, blue = join(client, "red"), join(client, "blue")
    client.post("/api/game/start", headers=as_player(game["host_token"]))
    long = {"keyframes": [{"at_s": 3.0, "joints": {"base": 2600}}]}
    started = client.post("/api/trajectory", json=long, headers=as_player(red)).json()
    status = client.get("/api/game/turn", params={"wait_s": 3}, headers=as_player(blue)).json()
    assert status["turn"] == "blue"
    ended = client.get(f"/api/trajectory/{started['id']}", params={"wait_s": 2}).json()["outcome"]
    assert ended["kind"] == "stopped"


def test_private_messages_reach_only_their_reader(client: TestClient) -> None:
    game = new_game(client)
    red, blue, green = join(client, "red"), join(client, "blue"), join(client, "green")
    client.post("/api/game/say", json={"text": "hi all"}, headers=as_player(red))
    client.post("/api/game/say", json={"text": "ally with me?", "to": "blue"}, headers=as_player(red))
    seen = {
        name: [m["text"] for m in client.get("/api/game/messages", headers=as_player(token)).json()["messages"]]
        for name, token in {"blue": blue, "green": green, "host": game["host_token"]}.items()
    }
    assert seen == {"blue": ["hi all", "ally with me?"], "green": ["hi all"], "host": ["hi all", "ally with me?"]}


def test_the_referee_moves_the_arm_during_a_pause_and_players_cannot(client: TestClient) -> None:
    game = new_game(client)
    red = join(client, "red")
    referee = join(client, "ref", role="referee", referee_code=game["referee_code"])
    assert client.post("/api/game/join", json={"name": "x", "role": "referee"}).status_code == 409
    client.post("/api/game/start", headers=as_player(game["host_token"]))
    client.post("/api/game/pause", json={"reason": "red finished"}, headers=as_player(referee))
    assert client.post("/api/trajectory", json=MOVE, headers=as_player(red)).status_code == 409
    assert client.post("/api/trajectory", json=MOVE, headers=as_player(referee)).status_code == 200
    assert client.post("/api/game/pause", headers=as_player(red)).status_code == 409


def test_turn_length_is_tunable_and_only_the_host_ends_the_game(client: TestClient) -> None:
    game = new_game(client)
    red = join(client, "red")
    host = as_player(game["host_token"])
    assert client.patch("/api/game", json={"turn_s": 90}, headers=host).json()["turn_s"] == 90
    assert client.patch("/api/game", json={"turn_s": 30}, headers=as_player(red)).status_code == 409
    assert client.delete("/api/game", headers=as_player(red)).status_code == 403
    assert client.delete("/api/game", headers=host).status_code == 200
    assert client.get("/api/game", headers=host).status_code == 404


def test_a_vote_through_the_server_is_revealed_by_the_host(client: TestClient) -> None:
    game = new_game(client)
    host = as_player(game["host_token"])
    tokens = {name: join(client, name) for name in ("a", "b", "c")}
    client.post("/api/game/vote/open", json={"question": "out?", "voters": ["a", "b", "c"],
                                             "candidates": ["a", "b", "c"]}, headers=host)  # fmt: skip
    for voter, candidate in [("a", "c"), ("b", "c"), ("c", "a")]:
        assert client.post("/api/game/vote", json={"candidate": candidate}, headers=as_player(tokens[voter])).is_success
    first = client.post("/api/game/vote/reveal", headers=host).json()
    assert first == {"tally": {"a": 1, "b": 0, "c": 2}, "ballot": {"voter": "a", "candidate": "c"}}


def test_game_events_are_recorded_in_a_running_run(client: TestClient, folder: Path) -> None:
    run = Path(client.post("/api/runs", json={"model": "five models", "task": "sabotage"}).json()["folder"])
    game = new_game(client)
    red = join(client, "red")
    join(client, "blue")
    client.post("/api/game/start", headers=as_player(game["host_token"]))
    client.post("/api/game/say", json={"text": "psst", "to": "blue"}, headers=as_player(red))
    client.post("/api/runs/stop", json={"result": "stopped"})
    lines = [json.loads(line) for line in (run / "timeline.jsonl").read_text().splitlines()]
    kinds = [line["kind"] for line in lines if line["kind"].startswith("game_")]
    assert kinds == ["game_created", "game_join", "game_join", "game_order", "game_turn", "game_message"]
    assert next(line for line in lines if line["kind"] == "game_message")["to"] == "blue"


def test_an_agent_client_carries_its_token_after_joining_and_reads_only_new_messages(client: TestClient) -> None:
    game = new_game(client)
    red = ArmApi(client=cast(httpx.Client, client))
    blue = ArmApi(client=cast(httpx.Client, client))
    red.join_game("red")
    blue.join_game("blue")
    client.post("/api/game/start", headers=as_player(game["host_token"]))
    assert red.trajectory(KEYFRAMES)["outcome"]["kind"] == "finished"
    with pytest.raises(ArmError, match="it is red's turn"):
        blue.trajectory(KEYFRAMES)
    red.say("deal: you go next", to="blue")
    assert [m["text"] for m in blue.read_messages()] == ["deal: you go next"]
    assert blue.read_messages() == []
    assert red.end_turn()["turn"] == "blue"
