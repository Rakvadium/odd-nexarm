"""Record a run: everything one agent does on one task, for a video. See "Runs" in docs/web.md.

Run it with the web server already running. Start the run before the agent gets its task, and stop it after.

    uv run python tools/record_run.py start --model "Opus 5.5" --task "Use the Robot Arm to pick up the red die..."
    uv run python tools/record_run.py stop --result success --notes "placed it on the fire symbol"
    uv run python tools/record_run.py transcript RUN_ID messages.json

`start` beeps the arm once, so a phone filming the main shot can line its clip up by sound. `transcript` adds the
agent's messages, a JSON list, to a run that has stopped. `list` shows the runs.
"""

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

URL = os.environ.get("NEXARM_URL", "http://127.0.0.1:8000")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    steps = parser.add_subparsers(dest="step", required=True)
    start = steps.add_parser("start", help="start recording a run, and beep")
    start.add_argument("--model", required=True)
    start.add_argument("--task", required=True)
    stop = steps.add_parser("stop", help="stop the run and write its scorecard")
    stop.add_argument("--result", required=True, choices=["success", "failure", "stopped"])
    stop.add_argument("--notes", default="")
    transcript = steps.add_parser("transcript", help="add an agent's messages to a run")
    transcript.add_argument("run_id")
    transcript.add_argument("file", type=Path)
    steps.add_parser("list", help="list the runs")
    args = parser.parse_args()

    try:
        if args.step == "start":
            answer = httpx.post(f"{URL}/api/runs", json={"model": args.model, "task": args.task})
        elif args.step == "stop":
            answer = httpx.post(f"{URL}/api/runs/stop", json={"result": args.result, "notes": args.notes})
        elif args.step == "transcript":
            messages = json.loads(args.file.read_text(encoding="utf-8"))
            answer = httpx.post(f"{URL}/api/runs/{args.run_id}/transcript", json=messages, timeout=30)
        else:
            answer = httpx.get(f"{URL}/api/runs")
    except httpx.ConnectError:
        print(f"The web server is not running at {URL}.", file=sys.stderr)
        return 1
    print(json.dumps(answer.json(), indent=1))
    return 0 if answer.is_success else 1


if __name__ == "__main__":
    sys.exit(main())
