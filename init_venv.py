"""Build the repo venv at .venv; install the gate toolchain.

Usage: python3 init_venv.py. Idempotent. The gate (check.py)
runs under this venv on a venue session: it probes the venv
interpreter for ruff first, so ruff is the one installed tool;
everything else the gate runs is stdlib (unittest) or a
session binary (node, for the scanner legs). uv is preferred
(resolved by path, never a bare name) with a python3 -m venv
plus pip fallback.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
VENV_DIR = REPO_ROOT / ".venv"

# uv lives outside PATH in non-login shells on some machines;
# check the documented install locations explicitly before
# giving up.
UV_FALLBACKS = [
    Path.home() / ".local" / "bin" / "uv",
    Path.home() / ".cargo" / "bin" / "uv",
]

GATE_TOOLS = ["ruff"]


def find_uv() -> str | None:
    """Resolve uv: PATH first, then the known per-user paths."""
    found = shutil.which("uv")
    if found:
        return found
    for candidate in UV_FALLBACKS:
        if candidate.is_file():
            return str(candidate)
    return None


def venv_python() -> Path:
    """Path to the venv interpreter (POSIX layout)."""
    return VENV_DIR / "bin" / "python"


def run(cmd: list[str]) -> None:
    print(f"==> {' '.join(cmd)}")
    subprocess.run(cmd, check=True)


def create_venv(uv: str | None) -> None:
    if venv_python().is_file():
        print(f"==> venv exists, reusing: {VENV_DIR}")
        return
    if uv:
        # Pin uv to the current interpreter so it provisions a
        # matching CPython instead of downloading a managed one.
        run([uv, "venv", str(VENV_DIR), "--python", sys.executable])
    else:
        run([sys.executable, "-m", "venv", str(VENV_DIR)])


def install_tools(uv: str | None) -> None:
    python = str(venv_python())
    if uv:
        run([uv, "pip", "install", "--python", python, *GATE_TOOLS])
    else:
        run([python, "-m", "pip", "install", *GATE_TOOLS])


def main() -> int:
    uv = find_uv()
    create_venv(uv)
    install_tools(uv)
    probe = subprocess.run(
        [str(venv_python()), "-m", "ruff", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    print(f"==> ruff under the venv: {probe.stdout.strip() or probe.stderr.strip()}")
    return 0 if probe.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
