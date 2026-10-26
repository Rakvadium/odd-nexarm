"""Extract and decompile Hiwonder's NexArm.exe for protocol study.

This script reproduces the static analysis behind docs/protocol.md. It
unpacks the PyInstaller bundle, decompiles the app's own modules
(`main` and the `nexarm_qt` package), and writes a bytecode listing of
each one. It never runs NexArm.exe and never imports the extracted code.

The output is Hiwonder's code. Keep it outside this repository. The
script refuses an output directory inside the repo, and it refuses one
that already has files in it.

Setup, once. The decompiler needs a Python 3.8 interpreter, because the
bundle holds Python 3.8 bytecode:

    uv python install 3.8
    uv venv -p 3.8 C:\\Users\\you\\nexarm-tools\\venv38
    uv pip install -p C:\\Users\\you\\nexarm-tools\\venv38 pyinstxtractor-ng==2025.1.6 decompyle3==3.9.3

Run it with any Python 3.8 or newer:

    python -I tools/extract_reference.py NexArm.exe C:\\Users\\you\\nexarm-reference --python38 C:\\Users\\you\\nexarm-tools\\venv38\\Scripts\\python.exe

The output directory gets three folders:

    NexArm.exe_extracted/   the unpacked bundle, from pyinstxtractor-ng
    decompiled/             decompyle3 output, one .py per app module
    disasm/                 dis listings, such as nexarm_qt.comm_manager.dis.txt

decompyle3 fails on some functions and writes "Parse error" in their
place. It also misplaces code: it can put a statement that follows a
loop inside the loop. Check any function you rely on against its
listing in disasm/.
"""

import argparse
import hashlib
import subprocess
import sys
from pathlib import Path

KNOWN_SHA256 = "e50b03e7fccaa2badb34240669254d89ef1cf1b60206ed975474dada3f98a36c"
REPO_ROOT = Path(__file__).resolve().parent.parent
DECOMPILE_TIMEOUT_SECONDS = 1800

EXTRACT = """
import sys, pyinstxtractor_ng
sys.argv = ["pyinstxtractor-ng", sys.argv[1]]
pyinstxtractor_ng.main()
"""

DECOMPILE = """
import sys
from decompyle3.bin.decompile import main_bin
sys.argv = ["decompyle3", "-o", sys.argv[1], sys.argv[2]]
main_bin()
"""

DISASSEMBLE = """
import dis, marshal, sys
with open(sys.argv[1], "rb") as f:
    f.read(16)
    code = marshal.load(f)
with open(sys.argv[2], "w", encoding="utf-8") as out:
    dis.dis(code, file=out)
"""


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def run_py38(python38, code, args, cwd, timeout=None):
    """Run a snippet under the 3.8 interpreter in isolated mode.

    Isolated mode keeps the working directory off sys.path, so a planted
    module in the extracted files can never be imported by mistake.
    """
    return subprocess.run(
        [python38, "-I", "-c", code, *map(str, args)],
        check=False,
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )


def app_modules(extracted):
    """Yield (pyc path, module path relative to the package root)."""
    yield extracted / "main.pyc", Path("main.pyc")
    pyz = extracted / "PYZ.pyz_extracted"
    for pyc in sorted((pyz / "nexarm_qt").rglob("*.pyc")):
        yield pyc, pyc.relative_to(pyz)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("exe", type=Path, help="path to NexArm.exe")
    parser.add_argument("out", type=Path, help="new, empty directory outside the repo")
    parser.add_argument("--python38", required=True, help="Python 3.8 with the tools installed")
    args = parser.parse_args()

    exe = args.exe.resolve()
    out = args.out.resolve()
    if out == REPO_ROOT or REPO_ROOT in out.parents:
        sys.exit(f"Refusing to write inside the repo: {out}")
    if out.exists() and any(out.iterdir()):
        sys.exit(f"Output directory is not empty: {out}")
    out.mkdir(parents=True, exist_ok=True)

    digest = sha256_of(exe)
    print(f"SHA256 {digest}")
    if digest != KNOWN_SHA256:
        print("Warning: this is not the build docs/protocol.md was written from.")

    result = run_py38(args.python38, EXTRACT, [exe], cwd=out)
    if result.returncode != 0:
        sys.exit(f"Extraction failed:\n{result.stderr}")
    extracted = out / f"{exe.name}_extracted"

    failures = []
    for pyc, rel in app_modules(extracted):
        target = out / "decompiled" / rel.parent
        target.mkdir(parents=True, exist_ok=True)
        try:
            result = run_py38(args.python38, DECOMPILE, [target, pyc], cwd=out, timeout=DECOMPILE_TIMEOUT_SECONDS)
            ok = result.returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
        source = target / f"{pyc.stem}.py"
        parse_errors = source.read_text(encoding="utf-8").count("Parse error") if source.exists() else 0
        if not ok or parse_errors:
            status = "finished" if ok else "crashed or timed out"
            failures.append(f"{rel}: decompyle3 {status}, failed functions: {parse_errors}")

        listing = out / "disasm" / f"{'.'.join(rel.with_suffix('').parts)}.dis.txt"
        listing.parent.mkdir(exist_ok=True)
        result = run_py38(args.python38, DISASSEMBLE, [pyc, listing], cwd=out)
        if result.returncode != 0:
            failures.append(f"{rel}: disassembly failed: {result.stderr.strip()}")
        print(f"done {rel}")

    print("\nModules with decompile problems (read their disasm/ listing instead):")
    print("\n".join(failures) if failures else "none")


if __name__ == "__main__":
    main()
