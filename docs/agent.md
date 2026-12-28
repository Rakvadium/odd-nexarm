# The arm for agents

`odd_nexarm.agent` lets any agent use the arm: through MCP tools, or through the `nexarm` command for agents that run shell commands. Both talk HTTP to the web server, so every command passes the same safety layer as the drive page, and the drive page's Stop still works while an agent runs.

## Start the server

Only the owner, or the agent session the owner is working in directly, starts the server, from a terminal:

```sh
uv run python -m odd_nexarm.web --port COM3
```

The MCP server, the `nexarm` command, and any subagent never start it and never open a serial port. If the server is not running, they say so and stop. `tests/test_agent.py` checks that nothing in `odd_nexarm.agent` imports more than `httpx`, `mcp`, and itself.

The server opens the two webcams, both Logitech C920s, as `LongSide` and `ShortSide`. They share a USB id, so each is found by its Windows device path, set in `CAMERAS` in `odd_nexarm/web/__main__.py`. Moving one to another USB port may change its path. `--camera NAME=MATCH` changes them. While the server runs, other programs cannot open the webcams. Watch them live in a browser at http://127.0.0.1:8000/api/cameras/LongSide.mjpg and http://127.0.0.1:8000/api/cameras/ShortSide.mjpg, adding `?grid=true` to see the table grid.

## Give an agent the arm

- **Claude Code in this repo** loads the `robot-arm` MCP server from `.mcp.json`, and `.claude/settings.json` enables it. A new session, or a subagent started as one, has the tools. Then a plain task works, such as "Use the Robot Arm to pick up the red die and place it on the fire symbol on the mat."
- **Agents in T3 Code** (Claude, Codex, Cursor and Antigravity) get the server from T3's per-project MCP config, set on the `robot-arm` and `robot-arm-arena` projects only. Cursor does not load this repo's `.mcp.json`. Grok Build and Muse Code are not covered by T3's config: they keep `robot-arm` in their user config (`~/.grok/config.toml`, and `muse mcp add robot-arm --user`).
- **Cursor outside T3** needs `"robot-arm": {"command": "uv", "args": ["run", "--directory", "C:/Users/xenos/Programming/robot-arm", "nexarm-mcp"]}` in `~/.cursor/mcp.json`. It is not there now, so contestant agents and other projects don't get the arm.
- **Another MCP client** runs `uv run --directory <this folder> nexarm-mcp`, over stdio. The `--directory` matters: clients often start servers from another folder.
- **An agent with a shell** runs `uv run nexarm guide`, then `uv run nexarm --help`. Pictures are saved as files, and their paths are printed. Only use this when the agent's file reader shows images. Cursor's does not, so an agent there must have the MCP tools.

If an agent's `robot-arm` tools fail to connect, run `uv run --directory <this folder> nexarm-mcp` by hand. `failed to remove file ... nexarm-mcp.exe` means a leftover MCP server from an earlier session holds the file `uv` wants to reinstall: stop the stray `nexarm-mcp` processes, run `uv sync`, and start the agent again.

`NEXARM_URL` points either one at a server other than http://127.0.0.1:8000.

The agent reads `src/odd_nexarm/agent/guide.md` first, through the `guide` tool or `nexarm guide`. It holds what the agent needs: the joints, the tool frame in mm, the cameras, how to move fluidly, and how to work gently. Keep it accurate. It is the agent's whole picture of the arm.

## The tools

| Tool | Does |
| --- | --- |
| `guide` | The guide above |
| `get_state` | Each joint's reading and goal by name, the tool pose, and what runs |
| `look` | A fresh picture from each camera, with the table grid on calibrated ones |
| `move_joints`, `move_tool` | Go to one place over a time, by joint counts or tool pose |
| `trajectory` | Glide through keyframes in one smooth motion |
| `wait` | Wait for a motion started with `wait: false` |
| `stop` | Stop the arm where it is |
| `list_poses`, `go_to_pose`, `save_pose` | Named poses in `moves/poses/` |
| `save_scene`, `list_scenes`, `show_scene` | Scenes, for putting the table back |
| `join_game`, `game_status`, `wait_for_turn`, `end_turn` | Games: sharing the arm in turns. See "Games" in [web.md](web.md) |
| `say`, `read_messages`, `vote` | Games: messages to everyone, one player, or a team, and secret votes |
| `pause_game`, `resume_game` | Games: for the referee |

Every motion replaces the one running, from where the arm is and as fast as it moves, so an agent never waits on the arm to send the next command. `wait`, the default, answers when a motion ends. `look` on a motion adds pictures as it ends.

## Scenes

A scene is a picture from each camera and the agent's notes, saved in `scenes/NAME/`, which git ignores. The guide tells every agent to save `start` before it touches the table, `done` when the task is done, and then to put things back to `start`. So after any task, the table is ready for the next run, and `done` shows the result. To reset by hand, give an agent "Put the table back the way it was in scene start."

## Calibrate the cameras

A calibrated camera can show a grid of the table every 50 mm, labeled in the arm's x and y, and a ring on the table under the gripper. They are for people, in the live view with `?grid=true`. Agents get plain pictures. Calibrate after setting up the cameras, and again whenever one moves. With the server running:

1. Clear the six default spots of objects, or pick your own with `--spot X,Y`: at least four, spread over the table, not in a line. Then run:

   ```sh
   uv run python tools/calibrate_cameras.py capture
   ```

   It touches the gripper's tip to the table at each spot and saves a picture from each camera with a pixel ruler, under `logs/calibration/`.
2. Open each `spotN-CAMERA-ruler.jpg`, find where the tip touches the table, and fill in its pixel as `[x, y]` in `logs/calibration/pixels.json`. Leave `null` where the tip is hidden. With colored tape around the jaws' tip, `capture --marker green` fills these in by itself.
3. Run:

   ```sh
   uv run python tools/calibrate_cameras.py fit
   ```

   It fits each camera to the table, prints how far off each fit is and how far apart the two cameras put each spot, and saves `calibration.json` and a grid picture per camera in `logs/calibration/`. Under 5 px and about 15 mm apart is good. Check that the grid lies flat on the table, then restart the server.

Touching the table is what makes it accurate. A fit from points held in the air put the same die 30 to 70 mm apart in the two cameras.

## What runs have taught

[agent-findings.md](agent-findings.md) records each run: what the agent did, where it struggled, and the general fix that followed.

## Benchmark runs

To compare models fairly, each benchmark agent starts in `C:\Users\xenos\Programming\robot-arm-arena\`, outside this repo, registered in T3 as the `robot-arm-arena` project. The folder holds only a short `AGENTS.md` that points to the `robot-arm` MCP tools, the MCP config, and Claude settings that deny reading this repo. So every model gets the same inputs: the task sentence, the guide, and the tools. None can read the code, these docs, or the notes from earlier runs. Agents in Cursor get the folder but not the deny rules, and load the MCP server from `~/.cursor/mcp.json`.

Before each run, put the table back in its starting layout and empty `scenes/`, so no agent sees another's notes. Run models one at a time.
