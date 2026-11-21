# odd-nexarm

A controller for the Hiwonder NexArm robot arm. The owner is learning Python from this code, so keep it plain and each module small. The wire protocol is in `docs/protocol.md`.

## Using the arm

To do a task with the robot arm, use the `robot-arm` MCP tools when you have them, or else the `nexarm` command: run `uv run nexarm guide` first, then `uv run nexarm --help`. Both talk to a web server that is already running. If it is not running, say so and stop. Never start it yourself, and never open the serial port. See `docs/agent.md`.

## Check

Run all four checks before you commit. CI runs the same ones.

```sh
uv run ruff check && uv run ruff format --check && uv run pyright && uv run pytest
```

## Layers

Each layer has one job and calls only the layers below it.

1. Protocol turns commands into bytes and bytes into replies. Pure functions, no I/O.
2. Transport moves bytes over serial, later Wi-Fi. A fake arm stands in for tests.
3. Arm client pairs commands with replies.
4. Safety checks every command before it reaches the transport.
5. Motion builds poses and sequences.
6. Interfaces are thin: a local web UI, the agent tools in `odd_nexarm.agent` (an MCP server and the `nexarm` command), later a chat queue.

## Hard rules

- Keep `NexArm.exe` and every extracted or decompiled Hiwonder file outside the repo. Never commit them. `tools/extract_reference.py` writes outside the repo for this reason.
- Bytes reach the real arm only through an operator-attended hardware check script in `tools/`, described in `docs/hardware-checks.md`, or through the web server, `odd_nexarm.web`, started with `--port`. Only the owner, or the agent session the owner is working in directly, runs a check or starts the server against a real port, from the command line. Nothing an agent reaches through a tool starts it: not the MCP server, not the `nexarm` command, not a subagent. `odd_nexarm.agent` talks only HTTP to a server that is already running, and a test enforces that. Tests and everything else use the fake arm, `FakeArm` in `odd_nexarm.fake_arm`. Never open a serial port anywhere else. Tests may open pyserial's `loop://` port, which needs no hardware. Only `odd_nexarm.transport` imports pyserial, and ruff enforces that.
- The safety layer, `SafeArm` in `odd_nexarm.safety`, refuses every `persistent` command and torque off, for every caller. `unknown` counts as `persistent`. A `motion` command goes out only when `refusal` there has a rule for it. The rules protect the hardware, not the task: where the arm goes and how fast is up to the caller, guided by `odd_nexarm/agent/guide.md`. See the safety classes in `docs/protocol.md`.
- Layers 5 and 6 reach the arm only through `SafeArm`. Only `odd_nexarm.safety`, the read-only check, and their tests import `odd_nexarm.client`, and ruff enforces that.
- New UI is built with UI SDK (https://ui-sdk.dev, packages `@ui-sdk/react` and `@ui-sdk/core`), React 19, and plain CSS. odd-design is being refactored and is not used for new work. The drive page in `odd_nexarm/web/static/` still loads odd-design until it is moved over. Video overlays, which Remotion draws frame by frame, are plain React and CSS.
