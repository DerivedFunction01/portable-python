"""Step 3: offline cache, wheelhouse, and hash-pinned lockfile engine.

Lockfiles use the pip requirements format with per-package hashes:

    name==version \
        --hash=sha256:<hex>

Installs run offline only: uv with --offline --frozen --require-hashes
against the configured cache, or the pip fallback with --no-index
--find-links=<wheelhouse> --require-hashes. A hash mismatch aborts before
anything is installed.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import zipfile

_REQ = re.compile(r"^([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+!-]+)\s*(?:\\?\s*--hash=sha256:([0-9a-f]{64}))?")
_WHEEL_TAG = re.compile(r"^(?P<dist>.+?)-(?P<ver>[^-]+)-(?P<py>[^-]+)-(?P<abi>[^-]+)-(?P<plat>.+)\.whl$")


class InstallError(Exception):
    pass


def parse_lockfile(path):
    entries = []
    current = None
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("--hash="):
                if current is not None:
                    current["hashes"].append(line.split("sha256:")[-1].strip())
                continue
            line = line.rstrip("\\").strip()
            m = _REQ.match(line)
            if not m:
                raise InstallError(f"unparsable lockfile line in {path}: {raw.rstrip()}")
            current = {"name": m.group(1), "version": m.group(2),
                       "hashes": [m.group(3)] if m.group(3) else []}
            entries.append(current)
    for e in entries:
        if not e["hashes"]:
            raise InstallError(f"lockfile entry {e['name']}=={e['version']} carries no hash pin")
    return entries


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def verify_wheelhouse(wheelhouse_dir, entries, py_tag=None):
    """Every locked package must have a wheel in the wheelhouse whose hash
    matches a pin. Returns {normalized_name: wheel_path}."""
    wheels = {}
    if not os.path.isdir(wheelhouse_dir):
        raise InstallError(f"wheelhouse not found: {wheelhouse_dir}")
    for name in os.listdir(wheelhouse_dir):
        if name.endswith(".whl"):
            m = _WHEEL_TAG.match(name)
            if m:
                wheels.setdefault(_norm(m.group("dist")), []).append(
                    (os.path.join(wheelhouse_dir, name), m))
    resolved = {}
    for e in entries:
        candidates = wheels.get(_norm(e["name"]), [])
        match = None
        for path, m in candidates:
            if m.group("ver") != e["version"]:
                continue
            if py_tag and m.group("py") not in (py_tag, "py3", "py2.py3") and not m.group("py").startswith("cp3"):
                continue
            if sha256_file(path) in e["hashes"]:
                match = path
                break
            raise InstallError(
                f"hash mismatch for wheel {os.path.basename(path)} against lockfile pin for "
                f"{e['name']}=={e['version']}")
        if match is None:
            raise InstallError(f"no wheel in wheelhouse for locked package {e['name']}=={e['version']}")
        resolved[_norm(e["name"])] = match
    return resolved


def cache_report(cache_dir, cap_mb):
    total = 0
    for root, _dirs, files in os.walk(cache_dir):
        for f in files:
            total += os.path.getsize(os.path.join(root, f))
    return {"cache_bytes": total, "cap_bytes": cap_mb * 1024 * 1024,
            "over_cap": total > cap_mb * 1024 * 1024}


def referenced_wheels(state_files):
    """Union of wheel filenames referenced by the given install-state files,
    for ref-counted shared-cache pruning."""
    import json
    keep = set()
    for path in state_files:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                state = json.load(fh)
            for inst in state.get("instances", {}).values():
                keep.update(inst.get("wheels", []))
    return keep


def prune_unreferenced(wheelhouse_dir, keep_names):
    removed = []
    if not os.path.isdir(wheelhouse_dir):
        return removed
    for name in os.listdir(wheelhouse_dir):
        if name.endswith(".whl") and name not in keep_names:
            os.remove(os.path.join(wheelhouse_dir, name))
            removed.append(name)
    return removed


def install(python_exe, lockfile_path, wheelhouse_dir, uv_exe=None, cache_dir=None,
            target_dir=None, use_fallback=False):
    """Verify the wheelhouse against the lockfile, then install offline.

    Primary: uv pip install --offline --frozen --require-hashes.
    Fallback: the target python's pip with --no-index --find-links
    --require-hashes. Returns the runner used.
    """
    entries = parse_lockfile(lockfile_path)
    verify_wheelhouse(wheelhouse_dir, entries)
    if uv_exe and not use_fallback:
        # uv's pip interface has no --frozen flag; frozen semantics are
        # carried by the exact-pinned, hash-checked requirements file.
        cmd = [uv_exe, "pip", "install", "--offline", "--require-hashes",
               "--no-index", "--find-links", wheelhouse_dir, "-r", lockfile_path]
        if cache_dir:
            cmd += ["--cache-dir", cache_dir]
        cmd += ["--target", target_dir] if target_dir else ["--python", python_exe, "--system", "--break-system-packages"]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise InstallError(f"uv install failed: {proc.stderr.strip()[-800:]}")
        return "uv"
    cmd = [python_exe, "-m", "pip", "install", "--no-index", "--find-links", wheelhouse_dir,
           "--require-hashes", "-r", lockfile_path]
    if target_dir:
        cmd += ["--target", target_dir]
    env = dict(os.environ, PIP_NO_INDEX="1")
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        raise InstallError(f"pip fallback install failed: {proc.stderr.strip()[-800:]}")
    return "pip-fallback"


def ensure_pip(python_exe):
    proc = subprocess.run([python_exe, "-m", "pip", "--version"], capture_output=True, text=True)
    if proc.returncode == 0:
        return True
    proc = subprocess.run([python_exe, "-m", "ensurepip", "--upgrade"], capture_output=True, text=True)
    return proc.returncode == 0
