# Episodes

A Remotion project that turns one recorded run into a 1920 by 1080 episode: an intro card, the run with overlays, and an end card with the scorecard. Overlays are plain React and CSS, drawn frame by frame.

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

4. In this folder, `npm install` once, then `npm run studio` to preview, or `npm run render` to write `out/Multiview.mp4`. `npm run render:broadcast` writes the Broadcast layout instead.

## Layouts

Multiview is the layout in use. Broadcast is kept as an option. Each is its own composition with its own look. They share the run data, the timing, and the camera tiles.

- `Multiview`: a control-room grid. The main camera has the top-left three quarters with nothing over it, the other cameras stack on the right, and a strip along the bottom holds the model's view, its words, and the clock. Flat black, hairline gaps, one typeface.
- `Broadcast`: the main camera fills the frame. A score bug sits top left, a rail of small feeds runs down the right, and captions run along the bottom. Solid blocks, a condensed face, square corners.

The main camera is `LongSide` until the phone is synced in. Beside it are the model's last picture from each camera and each camera live, from `SIDE` in `src/Camera.tsx`. A camera with no file shows as an empty "Not connected" tile.

## Timing

The clock shows the agent's time on the task, from the user's message to its last message, and stops there. The end card's task time is the same span. The run section shows the task with 1.5 seconds before and 2.5 after, not the whole recording, since a run is usually stopped a while after the agent is done. Without a transcript, the task spans the agent's first to last motion or look.

Within that, nothing is cut. The arm's motions play at 1.5×, and the stretches where it sits still, such as while the model thinks, fast-forward at 6× or more, so each lasts about 2.5 seconds on screen. Speed changes ease in and out. `src/warp.ts` holds the numbers.
