# odd-nexarm

A clean, extendable controller for the Hiwonder NexArm robotic arm: a Python protocol library with a web UI built on odd-design.

## Development

Install [uv](https://docs.astral.sh/uv/), then set up the project. uv fetches Python 3.14 and the dev tools.

```sh
uv sync
```

Run the lint, format, type, and test checks:

```sh
uv run ruff check && uv run ruff format --check && uv run pyright && uv run pytest
```

Windows PowerShell 5.1 has no `&&`. Run the four commands one at a time there, or use PowerShell 7 or Git Bash.
