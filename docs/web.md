# Web server

The web server, `odd_nexarm.web`, lets a browser drive the arm. It serves the drive page at `/`, and the API and stream below.

It reaches the arm only through `SafeArm`, so every command passes the safety checks. Torque off and every persistent command are not reachable from it. Agents use it through `odd_nexarm.agent`, described in [agent.md](agent.md).

## Start it

```sh
uv run python -m odd_nexarm.web --fake
```

`--fake` drives a fake arm that starts at the measured rest pose, turns its servos at their speed, and rests its elbow 17 counts short of every goal, as the real arm does.

```sh
uv run python -m odd_nexarm.web --port COM3
```

`--port` drives the real arm on that serial port. Only the owner, or the agent session the owner is working in directly, starts it this way, from a terminal. Nothing an agent reaches through a tool starts it.

The server also serves the webcams. `--camera NAME=MATCH`, repeated, names each one by USB id, or by part of its device name or Windows device path. Two webcams of the same model share a USB id and a name, so use the path, in quotes: `--camera "LongSide=7&31c36fd9"`. If a match fits no webcam or more than one, `/api/cameras` says so in `problem` and lists the paths. It also reports a webcam that sends only black. The default is the owner's two, `LongSide` and `ShortSide`. `--fake-cameras` serves gray pictures instead. If `calibration.json` exists, the server loads it at startup, so calibrated cameras can draw the table grid.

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

The page itself is `src/odd_nexarm/web/static/`: one HTML file, two scripts, and a few layout rules in `drive.css`. `drive.js` shows the state and sends the API calls. `live.js` drives the arm live from keys, hold buttons, and a gamepad. There is no build step for it.

## What the page does

- **Header.** Badges show whether the arm is connected and what job runs. The Stop button sends `POST /api/stop`. Escape stops from anywhere on the page, and Space stops too unless you are typing in a field. Stop is never disabled. It shows pressed for a second after each stop. Home plays the `rest` pose over 1 s, like the All Home button in Hiwonder's app. Hold holds the arm where it is.
- **Joints.** Each servo's reading, its goal, a bar for where it sits in its safe range, and a jog control. The buttons jog by 10 or 50 counts over 0.5 s. A typed number jogs toward it, at most 100 counts.
- **Pose.** The tool pose the arm reports, and how old it is.
- **Drive.** Moves the arm live while you hold keys, the hold buttons, or a gamepad's sticks. See [Drive live](#drive-live).
- **Move to.** A slider per servo, a duration, and Move. Each slider follows the arm until you move it, and Move sends only the servos you moved, as `null` for the rest. Follow the arm resets the sliders.
- **Poses and sequences.** Play a saved pose over a duration, or a saved sequence. Record saves where the arm is under a name, and asks before it replaces a pose.
- **Log.** Every event from the stream, colored by kind. It shows the server's last 100 events again after each reconnect.

Every 409, 422, and 503 answer also shows as a toast with the server's reason. While the arm is disconnected or busy, Move, jog, Play, Hold, and Record are disabled. If the stream drops, the page reads "No server" and reconnects, waiting 0.5 s at first and up to 8 s.

## Drive live

Hold a key and the joint keeps turning until you let go. Hold several keys to move several joints at once.

| Joint | Keys, − and + | Gamepad |
| --- | --- | --- |
| Base | A and Q | Left stick across |
| Shoulder | S and W | Left stick up and down |
| Elbow | D and E | Right stick up and down |
| Wrist pitch | F and R | LT and RT |
| Wrist roll | G and T | Right stick across |
| Gripper | H and Y | LB and RB |

+ turns a servo's count up. For the base that turns the arm toward the back wall, -y in the tool frame, which is the arm's own right (checked on the arm on 2026-11-20, against both cameras). A note from 2026-10-26 said the opposite. For the gripper, + closes the jaws. Which way + turns the other joints is easier to use through the tool frame in [agent.md](agent.md). A stick pushed right or up, and RT and RB, are +.

- **Speed.** 100% turns a joint 1000 counts a second, about 88°. The setting goes from 10% to 100%. A stick or trigger pushed partway drives that much slower. A stick within 0.15 of center counts as centered. A stick let go springs back past center for a moment, so a gamepad push the other way within 200 ms of the last push one way is ignored, and letting go only stops the joint.
- **Hold buttons.** Each joint has a − and a + button. Pressing one drives, and lifting the pointer, or sliding it off the button, lets go.
- **Gamepad.** The page reads the first gamepad with the standard mapping, and the badge shows its name. B stops the arm. Unplugging the gamepad lets go of everything it held.
- **Letting go.** The joint stops where it was commanded to be when you let go, and never turns back. Switching to another window or tab also lets go of everything at once.
- **Stop.** Stop, Escape, Space, and B stop a drive at once. Keys, buttons, and sticks still held at a stop do nothing until you let go of all of them, so the arm does not start again by itself.
- **Typing.** Drive keys do nothing while you type in a field.

While any key, button, or stick is held, the page sends a drive message on `/ws` every 50 ms, and one with every velocity 0 when everything is let go. The first message starts a drive job, and the state reads `"busy": "drive"`. A drive while another job runs is refused as busy. Let go and try again once it ends.

The server keeps a commanded position for each pushed servo. It moves on at the pushed velocity, and it never comes from a reading, which is up to 200 ms old, or from a guess of where the servo is. The servo gets it as its goal at the pushed speed, at most every 50 ms, as Hiwonder's app sends a dragged slider. The servo trails its goal, and its own controller brakes into it, so it never passes a goal it was sent. A servo let go gets its commanded position one last time if that was not sent yet, and stops there. Its goal only ever moved its way, so it slows to a stop without turning back. The commanded position stops 20 counts inside the servo's safe range, and runs at most 80 counts plus 0.2 s at its velocity, plus the pose's age, ahead of the servo's reading, `LEASH_S` in `odd_nexarm.motion.drive`. So a servo held back by a load or an obstacle is not left pushing toward a goal far beyond it. A drive starts from where each servo is, its last goal if it reads within 80 counts of it, as a move does. So a sagging elbow does not drop when a drive starts, and a servo pushed far from its goal does not swing back to it.

The drive ends when all velocities are 0, when no drive message has come for 300 ms, or at a stop. It sends no hold. A hold goes out at speed 100 and acceleration 20, gentler than the drive's 50, so a servo still braking would run past it and turn back. That is the likely reason the gripper opened a little after closing, and the wrist dropped a little after lifting, on the real arm on 2026-10-28. A stop sends nothing more, so each servo stops at the last goal it was sent. The 300 ms wait is a deadman: a page that freezes or loses its connection cannot leave the arm moving.

If the page or the server dies mid-drive, each servo stops at the last goal it was sent. The constants are in `odd_nexarm.motion.drive`. Until 2026-10-28 the drive sent goals half a second ahead and, on letting go, a stop where the servo should be by then. That stop was a guess from a pose up to 200 ms old, and it went out with the hold's gentler speed and acceleration, so servos ran past it and turned back.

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

| `POST /api/trajectory` | See [Trajectories](#trajectories) | Plays keyframes, replacing any running trajectory. |
| `GET /api/trajectory/{id}` | `?wait_s=5`, optional | How trajectory `id` ended, waiting up to `wait_s`. |
| `GET /api/poses/{name}` | | `{"name": "rest", "counts": [...]}`, the saved pose. |
| `GET /api/cameras` | | `{"cameras": [{"name": "LongSide", "problem": null, "calibrated": true}]}` |
| `GET /api/cameras/{name}.jpg` | `?width=768&grid=true`, optional | The newest frame as a JPEG. `grid` draws the table grid on a calibrated camera's picture. The `X-Frame-Age-S` header says how old the frame is. |
| `GET /api/cameras/{name}.mjpg` | `?width=960&grid=true`, optional | A live stream of the camera for a browser, about 10 frames a second. |
| `GET /api/scenes` | | `{"scenes": ["start"]}` |
| `POST /api/scenes/{name}` | `{"notes": "red die at x 372, y 3"}` | Saves a picture from each camera and the notes as a scene. |
| `GET /api/scenes/{name}` | | The scene's `notes`, `saved_at`, and `cameras`. |
| `GET /api/scenes/{name}/{camera}.jpg` | `?width=768`, optional | The scene's picture from that camera. |

A command that started returns 200 and `{"action": "<name>"}`. Errors return `{"detail": "<why>"}`:

- 409 when the safety layer refuses, with its reason. For example, `servo 1 target 300 is outside its safe range 341..3755`.
- 409 when a job is already queued or running, as `busy with move`.
- 409 when a pose exists and the body lacks `"overwrite": true`.
- 422 for a body of the wrong shape, a jog over 100 counts, or a bad or missing pose or sequence name.
- 503 when the arm is disconnected.

A refusal after a move started, such as a servo that fell too far behind, ends the move and shows up as a `refused` event on the stream.

## Trajectories

`POST /api/trajectory` plays keyframes the arm glides through in one smooth motion:

```json
{
  "keyframes": [
    {"at_s": 0.8, "tool": {"x": 300, "y": 0, "z": 60, "pitch": -90}},
    {"at_s": 1.5, "tool": {"z": 15}},
    {"at_s": 2.0, "joints": {"gripper": 2400}}
  ],
  "relative": false,
  "wait": true
}
```

- Each keyframe has `at_s`, its time from the start, going up, and either `joints`, counts by joint name, or `tool`, a pose for the arm's own kinematics. A field a keyframe leaves out keeps its value from the keyframe before.
- `relative` makes every value an amount added to where the arm was when its run of keyframes began.
- `wait` answers once the trajectory ends, with `outcome` set. Without it the answer comes at once, with `outcome` null.
- The answer is `{"id": 3, "outcome": {"kind": "finished", "message": ""}, "state": {...}}`. `kind` is `finished`, `replaced`, `stopped`, or `refused`. A trajectory that finished far from its target says so in `message`.

A new trajectory replaces a running one at once. Each servo carries on from its place and speed on the old curve, so the arm flows from one into the other. A trajectory while the page runs another kind of job, such as a move or a drive, is refused as busy, so the person at the page wins.

The server follows a smooth curve through the keyframes, `odd_nexarm.motion.curve`. For joints it sends each servo a goal 0.1 s ahead on the curve, at most every 50 ms, as the drive does. For a tool pose it sends `MoveTo` along the curve every 0.1 s. A tool run starts from the last tool pose sent while the arm reads within 30 mm and 10 degrees of it, as a joint move starts from its last goals, so the arm does not sag a little more with every move. See `odd_nexarm.motion.trajectory`.

## The stream

`/ws` is a WebSocket. The server sends two kinds of message as JSON, and reads one kind, the drive message below.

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

- `busy` names the job queued or running, such as `move`, `drive`, `jog servo 1`, `pose rest`, `sequence look-around`, `hold`, or `record wave`. It is `null` when idle.
- `counts` is what the arm last reported. `goals` is the last count sent to each servo, `null` for a servo sent nothing yet. `counts`, `pose`, and `pose_age_s` are `null` before the first pose.
- `pose` is the tool pose the arm reports. x, y, and z are in mm and pitch in degrees.
- `pose_age_s` is how long ago that pose arrived. The arm sends one every 200 ms.

An event message goes out once for each thing that happens:

```json
{"type": "event", "id": 7, "kind": "refused", "action": "move", "message": "servo 1 target 300 is outside its safe range 341..3755"}
```

`kind` is one of `started`, `finished`, `stopped`, `refused`, `error`, or `disconnected`. `id` counts up from 1. A new connection gets the last 100 events first.

### Drive messages

The page sends this while a key, button, or stick is held, every 50 ms:

```json
{"type": "drive", "velocity": [150, 0, 0, 0, 0, -75]}
```

`velocity` is six numbers, servo 1 first, in counts per second, each from -1000 to 1000. Positive turns the count up, and 0 holds that servo still. All zeros lets go.

A drive message that goes in gets no answer. One that does not gets an answer for that page alone:

```json
{"type": "refused", "action": "drive", "message": "busy with move"}
```

The message says why: a job is running, the arm is disconnected, the message has the wrong shape, or `stopped. Let go of every key, button, and stick to drive again`. That last one comes after a stop, until a drive message with all zeros comes or the drive messages pause for 300 ms.

## Runs

A run records one agent doing one task, so a video can be made from it. The owner, or the main session, starts a run before the agent gets its task and stops it after, with `tools/record_run.py` or these endpoints. The agent tools have no way to start or stop one.

| Endpoint | Does |
| --- | --- |
| `POST /api/runs` | Start a run: `{"model": "Opus 5.5", "task": "..."}`. The arm beeps once, logged as `sync_beep`. 409 while one records |
| `POST /api/runs/stop` | Stop it: `{"result": "success" \| "failure" \| "stopped", "notes": "..."}`. Answers with the scorecard |
| `GET /api/runs` | `{"recording": id or null, "runs": [ids]}` |
| `POST /api/runs/{id}/transcript` | Save the agent's messages, a JSON list, as the run's `transcript.json` |

Each run is a folder in `runs/`, which git ignores, named for when it started and the model:

- `run.json`: the model, the task, and the start time.
- `timeline.jsonl`: one event per line, each with `t`, seconds since the start, and `kind`. `request` holds the keyframes an agent asked for, then come the session's events for it, such as `started` and `finished`. `look` names a picture an agent took, `scene` a scene it saved, and `pose` gives the tool pose five times a second.
- `video/CAMERA.mp4`: each camera at 30 frames a second, black until its first frame, so frame N is at N / 30 seconds into the run.
- `looks/`: each picture an agent took from `/api/cameras/NAME.jpg`, as it got it. Pictures with `grid=true` are for people and are not kept.
- `scorecard.json`: the result, notes, duration, and how many motions, refusals, and looks.

The beep is for a camera the server does not hold, such as a phone filming the main shot: its sound track hears the beep, which lines its clip up with the timeline.

## Games

A game lets several agents share the arm: they take turns with it, talk, and vote. `odd_nexarm.games` holds the rules and `odd_nexarm.web.games_api` serves them. The owner, or the main session, hosts with `tools/host_game.py`, which keeps the host token and referee code in `logs/game.json`. Agents join with the `join_game` tool, or `nexarm game join`.

Each request names its player with the `X-Nexarm-Player` header, holding the token from joining. While a game runs, the motion endpoints (`/api/trajectory`, `/api/move`, `/api/jog`, and playing a pose or sequence) answer 409 unless the token's holder may move now: the player whose turn it is while the game is not paused, or the referee or host at any time. `/api/stop` is never refused. With no game, nothing changes.

| Endpoint | Does |
| --- | --- |
| `POST /api/game` | Create a game: `{"rules": "...", "turn_s": 60}`. Answers with `host_token` and `referee_code` |
| `PATCH /api/game` | Host: change `turn_s`, from the next turn |
| `GET /api/game` | The game as the requester may see it: rules, turn, time left, order, players, any vote |
| `DELETE /api/game` | Host: end the game |
| `POST /api/game/join` | `{"name": "red"}`, or with `"role": "referee", "referee_code": "..."`. Answers with the player's `token` |
| `POST /api/game/start`, `/order` | Host: start the turns, or change their order, as `{"order": [names]}` |
| `GET /api/game/turn?wait_s=60` | Wait for the requester's turn, then answer with the status |
| `POST /api/game/turn/end` | End your turn early |
| `POST /api/game/pause`, `/resume` | Referee or host: freeze or restart the turn clock |
| `POST /api/game/say` | `{"text": "...", "to": null}` for everyone, a player's name for a private message, or `"team"` |
| `GET /api/game/messages?after=N` | The messages that reached the requester, newer than message N. The host reads them all |
| `POST /api/game/vote/open`, `/vote`, `/vote/reveal` | Host opens a secret vote; players vote; host reveals one ballot at a time with the tally |
| `POST /api/game/eliminate` | Host: take a player out; it can still talk but never moves the arm again |

When a turn passes, the server stops the arm, so a motion one player started cannot carry on into the next player's turn. A ticker checks four times a second. While a run records, every game event goes into its timeline with a `game_` kind: joins, turns, pauses, every message with its sender and recipient, and votes. The video can draw the conversations from them.
