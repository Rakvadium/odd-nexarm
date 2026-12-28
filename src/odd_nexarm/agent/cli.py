"""The arm from a shell, for agents that run commands: `uv run nexarm --help`.

Each command is a thin call to `ArmApi`, which talks to a web server someone already started. Nothing here starts
that server or opens a serial port. Pictures are saved as JPEG files, and their paths are printed, so an agent opens
them with its file reading tool.

    nexarm guide                                  how to use the arm
    nexarm state
    nexarm look [--camera NAME] [--width 768]
    nexarm joints base=2100 gripper=1500 [--duration 1] [--relative] [--no-wait] [--look]
    nexarm tool z=-20 --relative [--duration 1] [--no-wait] [--look]
    nexarm trajectory '[{"at_s": 1, "joints": {"base": 2100}}, ...]' [--relative] [--no-wait] [--look]
    nexarm grip [--squeeze 40] [--look]          close gently on what is between the jaws
    nexarm wait ID [--timeout 10] [--look]
    nexarm stop
    nexarm poses | pose NAME [--duration 1.5] | save NAME [--overwrite]
    nexarm scenes | scene NAME | save-scene NAME "notes about where things are"
    nexarm game join NAME | status | wait | end-turn | say TEXT [--to NAME] | messages [--after N] | vote NAME
"""

import argparse
import json
import sys
import tempfile
import time
from importlib.resources import files
from pathlib import Path
from typing import Any

from .api import JOINTS, ArmApi, ArmError

TOOL_FIELDS = ("x", "y", "z", "pitch", "roll", "claw")
LOOK_WIDTH = 768
LOOK_FOLDER = Path(tempfile.gettempdir()) / "nexarm-looks"


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        _run(ArmApi(), args)
    except (ArmError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


def _run(arm: ArmApi, args: argparse.Namespace) -> None:
    match args.command:
        case "guide":
            print(files(__package__).joinpath("guide.md").read_text(encoding="utf-8"))
        case "state":
            _show(arm.state())
        case "look":
            _look(arm, args.camera, args.width)
        case "joints":
            _moved(arm, [{"at_s": args.duration, "joints": _pairs(args.values, JOINTS, int)}], args)
        case "tool":
            _moved(arm, [{"at_s": args.duration, "tool": _pairs(args.values, TOOL_FIELDS, float)}], args)
        case "trajectory":
            _moved(arm, json.loads(args.keyframes), args)
        case "grip":
            _show(arm.grip(args.squeeze))
            if args.look:
                _look(arm, None, LOOK_WIDTH)
        case "wait":
            _show(arm.outcome(args.id, args.timeout))
            if args.look:
                _look(arm, None, LOOK_WIDTH)
        case "stop":
            arm.stop()
            print("stopped")
        case "poses":
            _show(arm.poses())
        case "pose":
            _moved(arm, [{"at_s": args.duration, "joints": arm.pose(args.name)}], args)
        case "save":
            _show(arm.save_pose(args.name, args.overwrite))
        case "scenes":
            _show(arm.scenes())
        case "save-scene":
            _show(arm.save_scene(args.name, args.notes))
        case "scene":
            scene = arm.scene(args.name)
            _show(scene)
            LOOK_FOLDER.mkdir(exist_ok=True)
            for camera in scene["cameras"]:
                path = LOOK_FOLDER / f"scene-{args.name}-{camera}.jpg"
                path.write_bytes(arm.scene_picture(args.name, camera, LOOK_WIDTH))
                print(f"{camera}, as saved: {path}")
        case "game":
            _game(arm, args)
        case _:
            raise ValueError(f"unknown command {args.command}")


def _game(arm: ArmApi, args: argparse.Namespace) -> None:
    """The game commands. Each run of `nexarm` is a new process, so the player token goes in `$NEXARM_PLAYER`."""
    match args.action:
        case "join":
            answer = arm.join_game(args.name, args.referee_code)
            _show(answer["status"])
            print(f"Joined as {args.name}. Set NEXARM_PLAYER={answer['token']} for every nexarm command after this.")
        case "status":
            _show(arm.game_status())
        case "wait":
            _show(arm.wait_for_turn(args.timeout))
        case "end-turn":
            _show(arm.end_turn())
        case "say":
            _show(arm.say(args.text, args.to))
        case "messages":
            _show(arm.read_messages(args.after))
        case "vote":
            _show(arm.vote(args.candidate))
        case "pause":
            _show(arm.pause_game(args.reason))
        case "resume":
            _show(arm.resume_game())
        case _:
            raise ValueError(f"unknown game command {args.action}")


def _moved(arm: ArmApi, keyframes: list[dict[str, Any]], args: argparse.Namespace) -> None:
    wait = not args.no_wait
    _show(arm.trajectory(keyframes, getattr(args, "relative", False), wait))
    if args.look and wait:
        _look(arm, None, LOOK_WIDTH)


def _look(arm: ArmApi, camera: str | None, width: int) -> None:
    names = [camera] if camera else [c["name"] for c in arm.cameras()]
    LOOK_FOLDER.mkdir(exist_ok=True)
    stamp = time.strftime("%H%M%S")
    for name in names:
        shot = arm.look(name, width)
        path = LOOK_FOLDER / f"{stamp}-{name}.jpg"
        path.write_bytes(shot.jpeg)
        print(f"{name} ({shot.age_s:.2f} s old): {path}")
    print("Open each picture with a tool that shows you images. If you cannot see them, stop and say so.")


def _pairs[T](values: list[str], names: tuple[str, ...], kind: type[T]) -> dict[str, T]:
    """`name=value` arguments as a dict, such as `base=2100` or `z=-20`."""
    pairs: dict[str, T] = {}
    for text in values:
        name, sep, value = text.partition("=")
        if not sep or name not in names:
            raise ValueError(f"expected NAME=VALUE with NAME one of {', '.join(names)}, not {text!r}")
        pairs[name] = kind(value)  # pyright: ignore[reportCallIssue]
    return pairs


def _show(value: object) -> None:
    print(json.dumps(value, indent=1))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="nexarm", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("guide", help="how to use the arm")
    commands.add_parser("state", help="joints, tool pose, and what the arm is doing")
    look = commands.add_parser("look", help="save a picture from each camera and print the paths")
    look.add_argument("--camera", help="one camera by name (default: all)")
    look.add_argument("--width", type=int, default=LOOK_WIDTH)
    for name, values_help in [("joints", "JOINT=COUNT, such as base=2100"), ("tool", "FIELD=VALUE, such as z=-20")]:
        move = commands.add_parser(name, help=f"move to {values_help}")
        move.add_argument("values", nargs="+", help=values_help)
        move.add_argument("--duration", type=float, default=1.0, help="seconds (default 1)")
        _motion_flags(move, relative=True)
    path = commands.add_parser("trajectory", help="glide through keyframes given as JSON")
    path.add_argument("keyframes")
    _motion_flags(path, relative=True)
    grip = commands.add_parser("grip", help="close the gripper gently on what is between the jaws")
    grip.add_argument("--squeeze", type=int, default=40)
    grip.add_argument("--look", action="store_true")
    wait = commands.add_parser("wait", help="wait for a motion started with --no-wait")
    wait.add_argument("id", type=int)
    wait.add_argument("--timeout", type=float, default=10.0)
    wait.add_argument("--look", action="store_true")
    commands.add_parser("stop", help="stop the arm where it is")
    commands.add_parser("poses", help="list saved poses")
    pose = commands.add_parser("pose", help="go to a saved pose")
    pose.add_argument("name")
    pose.add_argument("--duration", type=float, default=1.5)
    _motion_flags(pose, relative=False)
    save = commands.add_parser("save", help="save where the arm is as a pose")
    save.add_argument("name")
    save.add_argument("--overwrite", action="store_true")
    commands.add_parser("scenes", help="list saved scenes")
    scene = commands.add_parser("scene", help="show a saved scene: its notes and pictures")
    scene.add_argument("name")
    save_scene = commands.add_parser("save-scene", help="save the cameras' pictures and notes as a scene")
    save_scene.add_argument("name")
    save_scene.add_argument("notes", help="where each object is, in mm")
    game = commands.add_parser("game", help="play a game that shares the arm: join, wait, say, vote, and more")
    actions = game.add_subparsers(dest="action", required=True)
    join = actions.add_parser("join", help="join the running game as NAME and print your token")
    join.add_argument("name")
    join.add_argument("--referee-code", default="", help="only for the referee")
    actions.add_parser("status", help="rules, whose turn it is, time left, players, and any vote")
    wait_turn = actions.add_parser("wait", help="wait for your turn")
    wait_turn.add_argument("--timeout", type=float, default=60.0)
    actions.add_parser("end-turn", help="pass the arm to the next player now")
    say = actions.add_parser("say", help="send a message to everyone, one player (--to NAME), or your team")
    say.add_argument("text")
    say.add_argument("--to", help="a player's name for a private message, or team")
    messages = actions.add_parser("messages", help="messages that reached you, newer than --after")
    messages.add_argument("--after", type=int, default=0, help="the id of the newest message you already read")
    vote = actions.add_parser("vote", help="cast your secret vote")
    vote.add_argument("candidate")
    pause = actions.add_parser("pause", help="referee only: freeze the turn clock")
    pause.add_argument("--reason", default="")
    actions.add_parser("resume", help="referee only: start the turn clock again")
    return parser


def _motion_flags(parser: argparse.ArgumentParser, relative: bool) -> None:
    if relative:
        parser.add_argument("--relative", action="store_true", help="add each value to where the arm is now")
    parser.add_argument("--no-wait", action="store_true", help="return at once instead of when the motion ends")
    parser.add_argument("--look", action="store_true", help="save camera pictures when the motion ends")


if __name__ == "__main__":
    sys.exit(main())
