"""The agent tools: `ArmApi` against the web app in-process, the `nexarm` command, and the rule that nothing in
`odd_nexarm.agent` can open a port or start the server."""

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import httpx
import pytest
from fastapi.testclient import TestClient
from test_web import REST, settled

import odd_nexarm.agent
from odd_nexarm import fake_arm
from odd_nexarm.agent import cli
from odd_nexarm.agent.api import ArmApi, ArmError
from odd_nexarm.cameras import FakeCamera
from odd_nexarm.fake_arm import FakeArm
from odd_nexarm.motion import Library
from odd_nexarm.web.app import make_app
from odd_nexarm.web.session import Session

AGENT = Path(odd_nexarm.agent.__file__).parent
ALLOWED = {"httpx", "mcp", "odd_nexarm.agent"}
"""What the agent package may import besides the standard library. It reaches the arm only over HTTP."""


@pytest.fixture
def api(tmp_path: Path) -> Iterator[ArmApi]:
    arm = FakeArm(pose_interval_s=0.05, speed_scale=1.0)
    arm.positions = list(REST)
    app = make_app(Session(arm, Library(tmp_path)), cameras=[FakeCamera("ShortSide")])
    with TestClient(app) as client:
        settled(client, lambda state: state["counts"] is not None)
        # TestClient speaks httpx's interface, though its type comes from a fork of httpx.
        yield ArmApi(client=cast(httpx.Client, client))


def test_nothing_in_the_agent_package_imports_beyond_httpx_mcp_and_itself() -> None:
    import sys

    found: set[str] = set()
    for path in AGENT.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found |= {alias.name for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                found.add(node.module)
    outside = {name for name in found if name.split(".")[0] not in sys.stdlib_module_names}
    assert {name for name in outside if not any(name == a or name.startswith(a + ".") for a in ALLOWED)} == set()


def test_the_state_names_each_joint(api: ArmApi) -> None:
    state = api.state()
    assert state["joints"]["base"] == {"reading": 2029, "goal": None}
    assert list(state["joints"]) == ["base", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper"]


def test_a_move_by_joint_name_waits_and_reports_how_it_ended(api: ArmApi) -> None:
    answer = api.trajectory([{"at_s": 0.3, "joints": {"gripper": 1600}}])
    assert answer["outcome"] == {"kind": "finished", "message": ""}
    assert answer["state"]["joints"]["gripper"] == {"reading": 1600, "goal": 1600}


def test_a_refusal_becomes_an_arm_error_with_the_reason(api: ArmApi) -> None:
    with pytest.raises(ArmError, match="409: servo 1 target 5000 is outside its safe range 0..4095"):
        api.trajectory([{"at_s": 0.3, "joints": {"base": 5000}}])


def test_a_bad_keyframe_becomes_one_readable_line(api: ArmApi) -> None:
    with pytest.raises(ArmError, match=r"^422: keyframes\.0\.at_s: "):
        api.trajectory([{"at_s": -1, "joints": {"base": 2000}}])


def test_a_snapshot_comes_back_as_jpeg_bytes(api: ArmApi) -> None:
    shot = api.look("ShortSide", 320)
    assert shot.jpeg[:2] == b"\xff\xd8" and shot.camera == "ShortSide"


def test_a_saved_pose_reads_back_by_joint_name(api: ArmApi) -> None:
    api.save_pose("start")
    assert api.pose("start") == dict(zip(cli.JOINTS, REST, strict=True))


def test_no_server_says_to_ask_the_person_and_never_to_start_it() -> None:
    api = ArmApi(client=httpx.Client(base_url="http://127.0.0.1:9", timeout=1))
    with pytest.raises(ArmError, match="Agents never start it themselves"):
        api.state()


def test_the_command_reads_name_value_pairs() -> None:
    assert cli._pairs(["base=2100", "gripper=1600"], cli.JOINTS, int) == {"base": 2100, "gripper": 1600}  # pyright: ignore[reportPrivateUsage]
    assert cli._pairs(["z=-20"], cli.TOOL_FIELDS, float) == {"z": -20.0}  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValueError, match="NAME one of x, y, z"):
        cli._pairs(["height=3"], cli.TOOL_FIELDS, float)  # pyright: ignore[reportPrivateUsage]


def test_the_guide_prints(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["guide"]) == 0
    assert capsys.readouterr().out.startswith("# Using the robot arm")


def test_grip_on_nothing_shuts_and_says_it_holds_nothing(api: ArmApi) -> None:
    answer = api.grip()
    assert answer["holding"] is False and answer["state"]["joints"]["gripper"]["reading"] == 2560


def test_grip_on_something_holds_a_little_past_where_the_jaws_stopped(tmp_path: Path) -> None:
    arm = FakeArm(pose_interval_s=0.05, speed_scale=1.0)
    arm.positions = list(REST)
    arm.sag[5] = 300
    """A die between the jaws stops them 300 counts short of each goal, as an object would."""
    with TestClient(make_app(Session(arm, Library(tmp_path)))) as client:
        settled(client, lambda state: state["counts"] is not None)
        answer = ArmApi(client=cast(httpx.Client, client)).grip(squeeze=40)
    assert answer["holding"] is True
    assert answer["state"]["joints"]["gripper"]["goal"] == 2560 - 300 + 40


def test_grip_low_over_the_table_warns_that_the_jaws_may_have_met_the_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fake_arm, "RESET_POSE", (200, 0, 10, -900, 0, 0))
    """The fake arm does no kinematics and always reports this tool pose, so put the tool 10 mm over the table."""
    arm = FakeArm(pose_interval_s=0.05, speed_scale=1.0)
    arm.positions = list(REST)
    arm.sag[5] = 300
    with TestClient(make_app(Session(arm, Library(tmp_path)))) as client:
        settled(client, lambda state: state["counts"] is not None)
        answer = ArmApi(client=cast(httpx.Client, client)).grip()
    assert answer["holding"] is True and "may have stopped on the table" in answer["warning"]


def test_every_mcp_tool_refuses_arguments_it_does_not_take() -> None:
    from odd_nexarm.agent import mcp_server

    tools = mcp_server.server._tool_manager.list_tools()  # pyright: ignore[reportPrivateUsage]
    assert tools and all(tool.parameters["additionalProperties"] is False for tool in tools)
    with pytest.raises(ValueError, match="Extra inputs are not permitted"):
        next(t for t in tools if t.name == "move_tool").fn_metadata.arg_model.model_validate({"tool": {"x": 300}})
