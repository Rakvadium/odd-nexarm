"""Host a game that several agents play on the arm. See "Games" in docs/web.md.

Run it with the web server already running. `new` creates the game and saves the host token and referee code in
logs/game.json, which agents never get. The other steps read them from there.

    uv run python tools/host_game.py new --rules-file rules.md --turn-s 60
    uv run python tools/host_game.py start [--order red blue green]
    uv run python tools/host_game.py status
    uv run python tools/host_game.py turn-s 90
    uv run python tools/host_game.py pause --reason "red reached the middle" | resume
    uv run python tools/host_game.py say "Round 2 starts now"
    uv run python tools/host_game.py messages
    uv run python tools/host_game.py vote --question "Who goes home?" --voters a b c --candidates a b c
    uv run python tools/host_game.py reveal
    uv run python tools/host_game.py out NAME
    uv run python tools/host_game.py end
"""

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

URL = os.environ.get("NEXARM_URL", "http://127.0.0.1:8000")
SECRETS = Path(__file__).resolve().parents[1] / "logs" / "game.json"


def main() -> int:
    args = _parser().parse_args()
    try:
        answer = _run(args)
    except httpx.ConnectError:
        print(f"The web server is not running at {URL}.", file=sys.stderr)
        return 1
    print(json.dumps(answer.json(), indent=1))
    return 0 if answer.is_success else 1


def _run(args: argparse.Namespace) -> httpx.Response:
    if args.step == "new":
        rules = Path(args.rules_file).read_text(encoding="utf-8") if args.rules_file else args.rules
        answer = httpx.post(f"{URL}/api/game", json={"rules": rules, "turn_s": args.turn_s})
        if answer.is_success:
            SECRETS.parent.mkdir(exist_ok=True)
            SECRETS.write_text(json.dumps(answer.json(), indent=1) + "\n", encoding="utf-8")
            print(f"Saved the host token and referee code in {SECRETS}. Give the referee code only to the referee.")
        return answer
    headers = {"X-Nexarm-Player": json.loads(SECRETS.read_text(encoding="utf-8"))["host_token"]}

    def post(path: str, body: dict[str, Any] | None = None) -> httpx.Response:
        return httpx.post(f"{URL}/api/game{path}", json=body, headers=headers)

    match args.step:
        case "start":
            return post("/start", {"order": args.order})
        case "status":
            return httpx.get(f"{URL}/api/game", headers=headers)
        case "turn-s":
            return httpx.patch(f"{URL}/api/game", json={"turn_s": args.seconds}, headers=headers)
        case "pause":
            return post("/pause", {"reason": args.reason})
        case "resume":
            return post("/resume")
        case "say":
            return post("/say", {"text": args.text, "to": args.to})
        case "messages":
            return httpx.get(f"{URL}/api/game/messages", headers=headers)
        case "vote":
            return post("/vote/open", {"question": args.question, "voters": args.voters, "candidates": args.candidates})
        case "reveal":
            return post("/vote/reveal")
        case "out":
            return post("/eliminate", {"name": args.name})
        case _:
            return httpx.delete(f"{URL}/api/game", headers=headers)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = parser.add_subparsers(dest="step", required=True)
    new = steps.add_parser("new", help="create the game")
    new.add_argument("--rules", default="", help="the rules, shown to every player")
    new.add_argument("--rules-file", help="a file holding the rules")
    new.add_argument("--turn-s", type=float, default=60.0, help="seconds per turn (default 60)")
    start = steps.add_parser("start", help="start the turns")
    start.add_argument("--order", nargs="+", help="player names in turn order (default: the order they joined)")
    steps.add_parser("status", help="the game as the host sees it")
    turn_s = steps.add_parser("turn-s", help="change the turn length, from the next turn")
    turn_s.add_argument("seconds", type=float)
    pause = steps.add_parser("pause", help="freeze the turn clock")
    pause.add_argument("--reason", default="")
    steps.add_parser("resume", help="start the turn clock again")
    say = steps.add_parser("say", help="post a message as the host")
    say.add_argument("text")
    say.add_argument("--to", help="a player's name for a private message")
    steps.add_parser("messages", help="every message, private ones too")
    vote = steps.add_parser("vote", help="open a secret vote")
    vote.add_argument("--question", required=True)
    vote.add_argument("--voters", nargs="+", required=True)
    vote.add_argument("--candidates", nargs="+", required=True)
    steps.add_parser("reveal", help="reveal the next ballot and the tally so far")
    out = steps.add_parser("out", help="take a player out of the game")
    out.add_argument("name")
    steps.add_parser("end", help="end the game")
    return parser


if __name__ == "__main__":
    sys.exit(main())
