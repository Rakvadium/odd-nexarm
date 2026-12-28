"""The arm as MCP tools, for any agent that speaks MCP: `python -m odd_nexarm.agent.mcp_server`.

Each tool is a thin call to `ArmApi`, which talks to a web server someone already started. This server never starts
that web server and never opens a serial port. The guide in guide.md goes to the agent as the server's
instructions.
"""

import json
from importlib.resources import files
from typing import Any, Literal

from mcp.server.mcpserver import Image, MCPServer

from .api import ArmApi, ArmError

GUIDE = files(__package__).joinpath("guide.md").read_text(encoding="utf-8")
INSTRUCTIONS = """These tools control a real six-joint robot arm on a table, watched by two webcams.
Call `guide` and read all of it before you move the arm. It says how the arm, the tool frame, and the cameras work."""
LOOK_WIDTH = 768
"""How wide each picture is by default, in pixels. Wide enough to see small objects, small enough to stay cheap."""

server = MCPServer(name="robot-arm", instructions=INSTRUCTIONS)
arm = ArmApi()

type Content = list[str | Image]


def _text(value: object) -> str:
    return json.dumps(value, indent=1)


def _pictures(camera: str, width: int) -> Content:
    names = [c["name"] for c in arm.cameras()] if camera == "both" else [camera]
    content: Content = []
    for name in names:
        try:
            shot = arm.look(name, width)
        except ArmError as error:
            content.append(f"{name}: {error}")
            continue
        content += [f"{name}, {shot.age_s:.2f} s old:", Image(data=shot.jpeg, format="jpeg")]
    return content


def _moved(answer: dict[str, Any], look: bool) -> Content:
    content: Content = [_text(answer)]
    if look:
        content += _pictures("both", LOOK_WIDTH)
    return content


def _call(action: Any) -> Any:
    try:
        return action()
    except ArmError as error:
        return f"Error: {error}"


@server.tool(structured_output=False)
def guide() -> str:
    """How to use the arm: its joints, the tool frame, the cameras, and how to work safely. Read it first."""
    return GUIDE


@server.tool(structured_output=False)
def get_state() -> str:
    """Where each joint is (`reading`) and was last sent (`goal`), where the tool is, and what the arm is doing."""
    return _call(lambda: _text(arm.state()))


@server.tool(structured_output=False)
def look(camera: str = "both", width: int = LOOK_WIDTH) -> Content:
    """Fresh pictures from the cameras. `camera` is a camera's name, or `both`. `width` is in pixels, up to 1280."""
    return _call(lambda: _pictures(camera, width))


@server.tool(structured_output=False)
def move_joints(
    joints: dict[Literal["base", "shoulder", "elbow", "wrist_pitch", "wrist_roll", "gripper"], int],
    duration_s: float = 1.0,
    relative: bool = False,
    wait: bool = True,
    look: bool = False,
) -> Content:
    """Move the named joints to these counts over `duration_s` seconds. Joints left out stay put.

    `relative` adds each count to where the joint is now. `wait` returns when the move ends. `look` adds camera
    pictures. Replaces any motion that is running.
    """
    keyframes = [{"at_s": duration_s, "joints": joints}]
    return _call(lambda: _moved(arm.trajectory(keyframes, relative, wait), look and wait))


@server.tool(structured_output=False)
def move_tool(
    x: float | None = None,
    y: float | None = None,
    z: float | None = None,
    pitch: float | None = None,
    roll: float | None = None,
    claw: float | None = None,
    duration_s: float = 1.0,
    relative: bool = False,
    wait: bool = True,
    look: bool = False,
) -> Content:
    """Move the gripper to a place by the arm's own kinematics, over `duration_s` seconds. x, y, z in mm, pitch and
    roll in degrees, claw is the gripper opening. Fields left out stay put.

    `relative` adds each value to where the tool is now, such as z=-20 for 2 cm down. `wait` returns when the move
    ends. `look` adds camera pictures. Replaces any motion that is running.
    """
    fields = {"x": x, "y": y, "z": z, "pitch": pitch, "roll": roll, "claw": claw}
    keyframes = [{"at_s": duration_s, "tool": {k: v for k, v in fields.items() if v is not None}}]
    return _call(lambda: _moved(arm.trajectory(keyframes, relative, wait), look and wait))


@server.tool(structured_output=False)
def trajectory(
    keyframes: list[dict[str, Any]], relative: bool = False, wait: bool = True, look: bool = False
) -> Content:
    """Glide through keyframes in one smooth motion. Each keyframe is `{"at_s": seconds from now, "joints": {...}}`
    or `{"at_s": ..., "tool": {...}}`, with `at_s` going up. A joint or tool field a keyframe leaves out keeps its
    value from the keyframe before.

    `relative` makes every value an amount added to where the arm was when the trajectory started. `wait` returns when
    it ends, else at once with its `id`. `look` adds camera pictures. Replaces any motion that is running.
    """
    return _call(lambda: _moved(arm.trajectory(keyframes, relative, wait), look and wait))


@server.tool(structured_output=False)
def grip(squeeze: int = 40, look: bool = False) -> Content:
    """Close the gripper gently on whatever is between the jaws: it closes until they meet something, then holds
    `squeeze` counts past that point, so it holds without crushing. `holding` in the answer says whether the jaws met
    anything. To let go, move the gripper open, such as `move_joints({"gripper": 1700})`."""
    return _call(lambda: _moved(arm.grip(squeeze), look))


@server.tool(structured_output=False)
def wait(trajectory_id: int, timeout_s: float = 10.0, look: bool = False) -> Content:
    """Wait up to `timeout_s` for a motion started with `wait: false` to end. `outcome` is null if it still runs."""
    return _call(lambda: _moved(arm.outcome(trajectory_id, timeout_s), look))


@server.tool(structured_output=False)
def stop() -> str:
    """Stop the arm where it is, now."""
    return _call(lambda: (arm.stop(), "stopped")[1])


@server.tool(structured_output=False)
def list_poses() -> str:
    """The names of the saved poses."""
    return _call(lambda: _text(arm.poses()))


@server.tool(structured_output=False)
def go_to_pose(name: str, duration_s: float = 1.5, wait: bool = True, look: bool = False) -> Content:
    """Move to the saved pose `name` over `duration_s` seconds."""
    return _call(lambda: _moved(arm.trajectory([{"at_s": duration_s, "joints": arm.pose(name)}], False, wait), look))


@server.tool(structured_output=False)
def save_pose(name: str, overwrite: bool = False) -> str:
    """Save where the arm is now as pose `name`: lowercase letters, digits, and hyphens."""
    return _call(lambda: _text(arm.save_pose(name, overwrite)))


@server.tool(structured_output=False)
def save_scene(name: str, notes: str) -> str:
    """Save a picture from each camera and `notes` as scene `name`, so the table can be put back this way later.
    In `notes`, say where each object is in mm, such as "red die at x 372, y 3". Replaces a scene of that name."""
    return _call(lambda: _text(arm.save_scene(name, notes)))


@server.tool(structured_output=False)
def list_scenes() -> str:
    """The names of the saved scenes."""
    return _call(lambda: _text(arm.scenes()))


@server.tool(structured_output=False)
def show_scene(name: str, width: int = LOOK_WIDTH) -> Content:
    """A saved scene: its notes and the pictures from each camera when it was saved."""

    def show() -> Content:
        scene = arm.scene(name)
        content: Content = [_text(scene)]
        for camera in scene["cameras"]:
            content += [f"{camera}, as saved:", Image(data=arm.scene_picture(name, camera, width), format="jpeg")]
        return content

    return _call(show)


# Games: several agents sharing the arm. See "Games" in the guide.


@server.tool(structured_output=False)
def join_game(name: str, referee_code: str = "") -> str:
    """Join the game that is running, as `name`, and get its rules. Join once; every call after carries who you
    are. Only a referee, who was given a referee code, passes `referee_code`."""
    return _call(lambda: _text(arm.join_game(name, referee_code)))


@server.tool(structured_output=False)
def game_status() -> str:
    """The game now: the rules, whose turn it is and how long is left, the turn order, the players, and any vote."""
    return _call(lambda: _text(arm.game_status()))


@server.tool(structured_output=False)
def wait_for_turn(timeout_s: float = 60.0) -> str:
    """Wait up to `timeout_s` seconds for your turn, then give the game's status. Check `turn` to see if it is
    yours. While you wait you can still look and talk."""
    return _call(lambda: _text(arm.wait_for_turn(timeout_s)))


@server.tool(structured_output=False)
def end_turn() -> str:
    """End your turn now and pass the arm to the next player."""
    return _call(lambda: _text(arm.end_turn()))


@server.tool(structured_output=False)
def say(text: str, to: str | None = None) -> str:
    """Send a message. With no `to` everyone reads it. With a player's name as `to`, only that player does. With
    `to` as "team", only your team does."""
    return _call(lambda: _text(arm.say(text, to)))


@server.tool(structured_output=False)
def read_messages() -> str:
    """The messages that reached you since you last read them: from whom, to whom, and the text."""
    return _call(lambda: _text(arm.read_messages()))


@server.tool(structured_output=False)
def vote(candidate: str) -> str:
    """Cast your secret vote in the open vote, for one of its candidates by name."""
    return _call(lambda: _text(arm.vote(candidate)))


@server.tool(structured_output=False)
def pause_game(reason: str = "") -> str:
    """Referee only: freeze the turn clock, so no player can move the arm, while you act."""
    return _call(lambda: _text(arm.pause_game(reason)))


@server.tool(structured_output=False)
def resume_game() -> str:
    """Referee only: start the turn clock again where it stopped."""
    return _call(lambda: _text(arm.resume_game()))


def _refuse_unknown_arguments() -> None:
    """Make every tool refuse arguments it does not take, instead of dropping them.

    The SDK ignores unknown arguments, so `move_tool(tool={"x": 300})` moved nowhere and still finished, and an agent
    concluded the tool was broken. Now such a call fails with an error naming the argument. The SDK has no option for
    this, so it reaches into the tool manager, which is private.
    """
    for tool in server._tool_manager.list_tools():  # pyright: ignore[reportPrivateUsage]
        model = tool.fn_metadata.arg_model
        model.model_config["extra"] = "forbid"
        model.model_rebuild(force=True)
        tool.parameters["additionalProperties"] = False


_refuse_unknown_arguments()


def main() -> None:
    server.run()


if __name__ == "__main__":
    main()
