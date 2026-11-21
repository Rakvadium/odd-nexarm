"""Prepare a recorded run for the video: turn its folder into what the Remotion project in video/ reads.

    uv run python tools/prepare_episode.py RUN_ID

It writes video/public/episode/: each camera's video re-encoded as H.264, which browsers and Remotion play (the
recorder writes MPEG-4 Part 2), the pictures the agent took, and episode.json, the run boiled down to what the
overlays draw. Then preview it with `npm run studio` in video/, or render it with `npm run render`.
"""

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
OUT = ROOT / "video" / "public" / "episode"
SHOWN_KINDS = {"started", "finished", "stopped", "replaced", "refused", "error", "scene", "sync_beep"}
"""Timeline events the overlays use, besides poses, looks, and requests."""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_id")
    args = parser.parse_args()
    run = RUNS / args.run_id
    if not (run / "run.json").is_file():
        print(f"no run {args.run_id} in {RUNS}", file=sys.stderr)
        return 1
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "looks").mkdir(parents=True)

    info = json.loads((run / "run.json").read_text(encoding="utf-8"))
    scorecard = json.loads((run / "scorecard.json").read_text(encoding="utf-8"))
    events = [json.loads(line) for line in (run / "timeline.jsonl").read_text(encoding="utf-8").splitlines()]

    cameras: list[str] = []
    for video in sorted((run / "video").glob("*.mp4")):
        print(f"re-encoding {video.name}")
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-c:v", "libx264", "-preset", "medium"]
            + ["-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT / video.name)],
            check=True,
        )
        cameras.append(video.stem)
    for look in sorted((run / "looks").glob("*.jpg")):
        shutil.copy(look, OUT / "looks" / look.name)

    messages = _messages(run, info)
    episode: dict[str, object] = {
        "model": info["model"],
        "task": info["task"],
        "scorecard": scorecard,
        "duration_s": scorecard["duration_s"],
        "cameras": cameras,
        "looks": [{"t": e["t"], "camera": e["camera"], "file": e["file"]} for e in events if e["kind"] == "look"],
        "requests": [e["t"] for e in events if e["kind"] == "request"],
        "poses": [
            {"t": e["t"], "x": e["x"], "y": e["y"], "z": e["z"], "claw": e["claw"]}
            for e in events
            if e["kind"] == "pose"
        ],
        "events": [
            {"t": e["t"], "kind": e["kind"], "action": e.get("action", ""), "message": e.get("message", "")}
            for e in events
            if e["kind"] in SHOWN_KINDS and e.get("action", "") != "beep"
        ],
        "messages": messages,
    }
    acted = [float(e["t"]) for e in events if e["kind"] in {"request", "look"}]
    start, end = _task_times(messages, acted, scorecard["duration_s"])
    episode["task_start_s"], episode["task_end_s"] = start, end
    (OUT / "episode.json").write_text(json.dumps(episode, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote {OUT}.")
    return 0


def _task_times(messages: list[dict[str, object]], acted: list[float], recorded_s: float) -> tuple[float, float]:
    """When the agent got its task and when it said it was done, in run seconds.

    The recording runs on before and after, until someone stops it, so its length is not the agent's time. With a
    transcript, the task starts at the user's message and ends at the agent's last message. Without one, it spans
    `acted`, the agent's motions and looks."""
    asked = [float(str(m["t"])) for m in messages if m["role"] == "user"]
    said = [float(str(m["t"])) for m in messages if m["role"] == "assistant"]
    start = asked[0] if asked else min(acted, default=0.0)
    end = said[-1] if said else max(acted, default=recorded_s)
    return round(max(0.0, start), 2), round(min(end, recorded_s), 2)


def _messages(run: Path, info: dict[str, object]) -> list[dict[str, object]]:
    """The transcript's messages, each placed on the run's clock by its `at` time, or [] without a transcript."""
    path = run / "transcript.json"
    if not path.is_file():
        return []
    started = info.get("started_unix")
    start = (
        float(started) if isinstance(started, int | float) else datetime.fromisoformat(str(info["started"])).timestamp()
    )
    messages: list[dict[str, object]] = []
    for message in json.loads(path.read_text(encoding="utf-8")):
        at = datetime.fromisoformat(str(message["at"])).timestamp()
        messages.append({"t": round(at - start, 2), "role": message["role"], "text": message["text"]})
    return messages


if __name__ == "__main__":
    sys.exit(main())
