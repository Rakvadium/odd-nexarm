# Web server

The web server, `odd_nexarm.web`, lets a browser drive the arm. It serves the drive page at `/`, and the API and stream below.

It reaches the arm only through `SafeArm` and `Mover`, so every command passes the safety checks. Torque off, coordinate moves, and every persistent command are not reachable from it.

## Start it

```sh
uv run python -m odd_nexarm.web --fake
```

`--fake` drives a fake arm that starts at the measured rest pose, turns its servos at their speed, and rests its elbow 17 counts short of every goal, as the real arm does.

```sh
uv run python -m odd_nexarm.web --port COM3
```

`--port` drives the real arm on that serial port. Only the owner starts it this way, with the arm in view. Agents never do.

The server listens on `http://127.0.0.1:8000`, on this computer only. `--http-port` changes the port.

## Open the drive page

The page takes its styles and behaviors from odd-design, so build odd-design once, and again after you pull it:

```sh
cd ../odd-design
bun install
bun run build
```

Start the server, then open http://127.0.0.1:8000/ (or the port you gave `--http-port`):

```sh
uv run python -m odd_nexarm.web --fake
```

The server looks for odd-design in `--odd-design DIR`, else in the folder the `ODD_DESIGN_DIR` environment variable names, else in `../odd-design` next to this repo. It serves that checkout's `src/css/` at `/odd-design/css/` and its built `dist/js/` at `/odd-design/js/`. If either is missing, the server prints what to do at startup, and the page does not work until you build odd-design and restart the server.

The page itself is `src/odd_nexarm/web/static/`: one HTML file, one script, `drive.js`, and a few layout rules in `drive.css`. There is no build step for it.

## What the page does

- **Header.** Badges show whether the arm is connected and what job runs. The Stop button sends `POST /api/stop`. Escape stops from anywhere on the page, and Space stops too unless you are typing in a field. Stop is never disabled. It shows pressed for a second after each stop. Hold holds the arm where it is.
- **Joints.** Each servo's reading, its goal, a bar for where it sits in its safe range, and a jog control. The buttons jog by 10 or 50 counts over 0.5 s. A typed number jogs toward it, at most 100 counts.
- **Pose.** The tool pose the arm reports, and how old it is.
- **Move to.** A slider per servo, a duration, and Move. Each slider follows the arm until you move it, and Move sends only the servos you moved, as `null` for the rest. Follow the arm resets the sliders.
- **Poses and sequences.** Play a saved pose over a duration, or a saved sequence. Record saves where the arm is under a name, and asks before it replaces a pose.
- **Log.** Every event from the stream, colored by kind. It shows the server's last 100 events again after each reconnect.

Every 409, 422, and 503 answer also shows as a toast with the server's reason. While the arm is disconnected or busy, Move, jog, Play, Hold, and Record are disabled. If the stream drops, the page reads "No server" and reconnects, waiting 0.5 s at first and up to 8 s.

## How it runs

One session owns the arm for the whole life of the server, so `SafeArm.goals` lasts between moves. A move starts from the goals the last one left, which keeps the elbow from sagging again on each move.

One worker thread does all arm I/O. It polls the arm, runs one job at a time, and publishes the state after each new pose, about 5 times a second. A request queues a job and returns once the job's first command goes out, or once the job ends if it sends nothing.

`POST /api/stop` stops a move at once, from the request's thread. The move holds the arm where it is. With nothing moving, stop queues a hold.

If the serial connection fails, the state reads `"connected": false`, and every command gets 503. Restart the server to reconnect.

## HTTP API

Every body is JSON. Counts are servo counts, servo 1 first. `null` in a target leaves that servo where it is. `duration_s` is more than 0 and at most 60.

| Request | Body | Does |
| --- | --- | --- |
| `GET /api/state` | | The state message below. |
| `GET /api/ranges` | | `{"ranges": [[341, 3755], ...]}`, each servo's safe range from the safety layer. |
| `POST /api/stop` | | Stops the move, or holds the arm. |
| `POST /api/hold` | | Holds the arm where it is. |
| `POST /api/move` | `{"targets": [2179, null, null, null, null, null], "duration_s": 2.0}` | A joint move. |
| `POST /api/jog` | `{"servo": 1, "delta_counts": -50, "duration_s": 0.5}` | Moves one servo by up to 100 counts from where it is. |
| `GET /api/poses` | | `{"poses": ["look-left", "rest"]}` |
| `GET /api/sequences` | | `{"sequences": ["look-around"]}` |
| `POST /api/poses/{name}/play` | `{"duration_s": 2.0}` | Moves to a saved pose. |
| `POST /api/sequences/{name}/play` | | Plays a saved sequence. |
| `POST /api/poses/{name}` | `{"overwrite": false}`, optional | Saves where the arm is as a pose, from `Mover.where()`. Returns `{"name": "wave", "counts": [...]}`. |

A command that started returns 200 and `{"action": "<name>"}`. Errors return `{"detail": "<why>"}`:

- 409 when the safety layer refuses, with its reason. For example, `servo 1 target 300 is outside its safe range 341..3755`.
- 409 when a job is already queued or running, as `busy with move`.
- 409 when a pose exists and the body lacks `"overwrite": true`.
- 422 for a body of the wrong shape, a jog over 100 counts, or a bad or missing pose or sequence name.
- 503 when the arm is disconnected.

A refusal after a move started, such as a servo that fell too far behind, ends the move and shows up as a `refused` event on the stream.

## The stream

`/ws` is a WebSocket. The server sends two kinds of message as JSON. It never reads from the client.

A state message goes out on connect, after each change, and at least once a second:

```json
{
  "type": "state",
  "connected": true,
  "busy": "move",
  "counts": [2079, 2078, 2032, 2113, 2048, 2048],
  "goals": [2129, null, null, null, null, null],
  "pose": {"x": 200, "y": 0, "z": 200, "pitch": 0.0, "roll": 0, "claw": 0},
  "pose_age_s": 0.04
}
```

- `busy` names the job queued or running, such as `move`, `jog servo 1`, `pose rest`, `sequence look-around`, `hold`, or `record wave`. It is `null` when idle.
- `counts` is what the arm last reported. `goals` is the last count sent to each servo, `null` for a servo sent nothing yet. `counts`, `pose`, and `pose_age_s` are `null` before the first pose.
- `pose` is the tool pose the arm reports. x, y, and z are in mm and pitch in degrees.
- `pose_age_s` is how long ago that pose arrived. The arm sends one every 200 ms.

An event message goes out once for each thing that happens:

```json
{"type": "event", "id": 7, "kind": "refused", "action": "move", "message": "servo 1 target 300 is outside its safe range 341..3755"}
```

`kind` is one of `started`, `finished`, `stopped`, `refused`, `error`, or `disconnected`. `id` counts up from 1. A new connection gets the last 100 events first.
