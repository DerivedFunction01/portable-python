"""Root validation gate: ruff lint, spec scanners, tests.

Modes:
  python3 check.py              # Smart gate (lint, scanners, tests for the delta)
  python3 check.py --all        # Full gate (lint, scanners, full test suite)
  python3 check.py --fast       # Lint and scanners; skips tests
  python3 check.py --fix        # Apply formatting and safe lint fixes only
  python3 check.py --scan       # Run only the registered spec scanners
  python3 check.py <test_path>  # Run the gate with explicit test path(s)
  python3 check.py --workers N  # Scanner legs run in parallel, bounded by N

Lint is governed by ruff.toml. There is no format leg in the
default gate: the tree predates ruff format, and the one-time
reformat is a separate cleanup; --fix applies it on request.

The scanner legs are the Node twins synced from the spec starter
under tools/gate/scanners/; each runs standalone against this
repo. The denylist and repo-set literals they read are provisioned
untracked under var/config/ (STARTER_DENYLIST_FILE and
STARTER_REPO_SET_FILE override them); nothing personal is tracked.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent

PYTHON_PATHS = [
    p
    for p in (
        "archive_parts.py",
        "bootstrap.py",
        "check.py",
        "core",
        "consumer",
        "scripts",
        "tests",
    )
    if (ROOT / p).exists()
]

SCANNER_LEGS = [
    "denylist",
    "typographic-separators",
    "living_dates",
    "length",
    "portability",
    "path_discipline",
    "time_ownership",
]


def run_cmd(label: str, cmd: list[str]) -> int:
    print(f"==> {label}")
    result = subprocess.run(cmd, cwd=ROOT, check=False)
    return result.returncode


def ruff_cmd() -> list[str] | None:
    probe = subprocess.run(
        [sys.executable, "-m", "ruff", "--version"],
        capture_output=True,
        check=False,
    )
    if probe.returncode == 0:
        return [sys.executable, "-m", "ruff"]
    if shutil.which("ruff"):
        return ["ruff"]
    uvx = shutil.which("uvx") or str(Path.home() / ".local" / "bin" / "uvx")
    if Path(uvx).is_file():
        return [uvx, "ruff"]
    return None


def _scanner_leg(node: str, leg: str) -> tuple[int, str]:
    script = ROOT / "tools" / "gate" / "scanners" / f"{leg}.mjs"
    if not script.is_file():
        return 1, f"==> scanner {leg}: missing at {script}; run the spec sync"
    result = subprocess.run(
        [node, str(script), "--target", str(ROOT)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode, (result.stdout + result.stderr).rstrip()


def run_scanners(workers: int | None = None) -> int:
    node = shutil.which("node")
    if node is None:
        print("==> spec scanners: node not found on PATH; legs cannot run")
        return 1
    if workers is None or workers <= 1:
        worst = 0
        for leg in SCANNER_LEGS:
            code, output = _scanner_leg(node, leg)
            print(f"==> scanner {leg}")
            if output:
                print(output)
            if code != 0:
                worst = 1
        return worst
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda leg: _scanner_leg(node, leg), SCANNER_LEGS))
    worst = 0
    for leg, (code, output) in zip(SCANNER_LEGS, results):
        print(f"==> scanner {leg}")
        if output:
            print(output)
        if code != 0:
            worst = 1
    return worst


def changed_paths() -> set[str]:
    out: set[str] = set()
    for args in (["diff", "--name-only", "HEAD"], ["status", "--porcelain"]):
        result = subprocess.run(
            ["git", "-C", str(ROOT), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            return set()
        for line in result.stdout.splitlines():
            path = line[3:] if args[0] == "status" else line
            path = path.split(" -> ")[-1].strip().strip('"')
            if path:
                out.add(path)
    return out


def _explicit_targets(explicit_paths: list[str]) -> tuple[list[str], bool]:
    modules: list[str] = []
    full_suite = False
    for raw in explicit_paths:
        if not raw.strip():
            continue
        path = Path(raw)
        absolute = path if path.is_absolute() else ROOT / path
        if absolute.is_dir():
            full_suite = True
            continue
        if path.suffix == ".py" and path.name.startswith("test_"):
            try:
                relative = absolute.relative_to(ROOT)
                modules.append(".".join(relative.with_suffix("").parts))
            except ValueError:
                modules.append(path.stem)
            continue
        if not path.suffix and len(path.parts) == 1:
            named = raw if raw.startswith("test_") else f"test_{raw}"
            found = sorted((ROOT / "tests").rglob(f"{named}.py"))
            if found:
                relative = found[0].relative_to(ROOT)
                modules.append(".".join(relative.with_suffix("").parts))
                continue
        full_suite = True
    return modules, full_suite


def run_tests(explicit_paths: list[str], force_all: bool) -> int:
    if explicit_paths:
        modules, full_suite = _explicit_targets(explicit_paths)
        if full_suite or not modules:
            print(
                "==> explicit paths resolve to the full suite "
                f"(modules named directly: {modules or 'none'})"
            )
            return run_cmd(
                "unittest suite",
                [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
            )
        return run_cmd(
            "explicit unittest targets",
            [sys.executable, "-m", "unittest", *modules],
        )
    if not force_all:
        changed = changed_paths()
        if changed and not any(
            p.endswith(".py") or p in ("bundle.schema.json", "check.py")
            for p in changed
        ):
            print(
                "==> git change detection: no python sources or schema "
                "changed; tests skipped."
            )
            return 0
    return run_cmd(
        "unittest suite",
        [sys.executable, "-m", "unittest", "discover", "-s", "tests"],
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--fix",
        action="store_true",
        help="apply formatting and safe lint fixes and exit",
    )
    mode.add_argument(
        "--fast", action="store_true", help="format, lint, and scanners; skips tests"
    )
    mode.add_argument(
        "--scan", action="store_true", help="run only the registered spec scanners"
    )
    parser.add_argument(
        "--all", action="store_true", help="run the full test suite unconditionally"
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="bound for parallel scanner legs (default: serial)",
    )
    parser.add_argument("paths", nargs="*", help="optional explicit test paths")
    args = parser.parse_args()
    if args.workers is not None and args.workers < 1:
        parser.error("--workers must be a positive integer")

    if args.scan:
        return run_scanners(args.workers)

    ruff = ruff_cmd()
    if ruff is None:
        print("==> ruff unavailable (no module, binary, or uvx); gate cannot run")
        return 1

    if args.fix:
        code = run_cmd("ruff format (applying fixes)", [*ruff, "format", *PYTHON_PATHS])
        code |= run_cmd(
            "ruff lint (applying safe fixes)", [*ruff, "check", "--fix", *PYTHON_PATHS]
        )
        if code == 0:
            print("==> fixes applied successfully.")
        return code

    code = run_cmd("ruff lint check", [*ruff, "check", *PYTHON_PATHS])
    if code:
        return code
    code = run_scanners(args.workers)
    if code:
        return code
    if args.fast:
        print("==> fast check passed (tests skipped).")
        return 0
    return run_tests(args.paths, args.all)


if __name__ == "__main__":
    raise SystemExit(main())
