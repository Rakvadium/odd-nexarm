# odd-nexarm

A controller for the Hiwonder NexArm robot arm. The owner is learning Python from this code, so keep it plain and each module small. The wire protocol is in `docs/protocol.md`.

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
6. Interfaces are thin: a local web UI, an LLM tool server, a chat queue.

## Hard rules

- Keep `NexArm.exe` and every extracted or decompiled Hiwonder file outside the repo. Never commit them. `tools/extract_reference.py` writes outside the repo for this reason.
- Bytes reach the real arm only through an operator-attended hardware check script in `tools/`, described in `docs/hardware-checks.md`. Agents never run one against a real port. Tests and everything else use the fake arm, `FakeArm` in `odd_nexarm.fake_arm`. Never open a serial port anywhere else. Tests may open pyserial's `loop://` port, which needs no hardware. Only `odd_nexarm.transport` imports pyserial, and ruff enforces that.
- The safety layer refuses every `persistent` command, for every caller. `unknown` counts as `persistent`. See the safety classes in `docs/protocol.md`.
- The web UI uses odd-design (`C:\Users\xenos\Programming\odd-design`). When it lacks a component you need, stop and ask the owner before you build one.
