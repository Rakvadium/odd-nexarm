# Episodes

A Remotion project that turns one recorded run into a 1920 by 1080 episode: an intro card, the run sped up to about 90 seconds with overlays, and an end card with the scorecard. Overlays are plain React and CSS, drawn frame by frame.

## Make one

1. Record a run with the web server running, as in "Runs" in [docs/web.md](../docs/web.md):

   ```sh
   uv run python tools/record_run.py start --model "Opus 5.5" --task "Use the Robot Arm to ..."
   # give the agent its task, and let it finish
   uv run python tools/record_run.py stop --result success --notes "..."
   ```

2. Optionally add the agent's messages as `runs/RUN_ID/transcript.json`, a list of `{"at": ISO time, "role": "assistant", "text": "..."}`, so the episode shows what it was thinking. `tools/record_run.py transcript RUN_ID FILE` saves one through the server.
3. Prepare it. This re-encodes the camera videos as H.264 and writes `public/episode/`:

   ```sh
   uv run python tools/prepare_episode.py RUN_ID
   ```

4. In this folder, `npm install` once, then `npm run studio` to preview, or `npm run render` to write `out/episode.mp4`.

## What it shows

- The main shot: the `LongSide` camera for now. The phone's 4K clip replaces it once it is synced, by the beep at the start of the run.
- The `ShortSide` camera, live, top right.
- What the model sees: the last picture the agent took, with a flash each time it takes a new one.
- What it is thinking: its latest message, from the transcript.
- The clock, speed, motions, looks, refusals, and where the tip is, over a timeline marking each motion (yellow), look (blue), and refusal (red).

The speed is picked so the run lasts about 90 seconds. Pass `--props='{"speed": 2}'` to `remotion render` to choose it.
