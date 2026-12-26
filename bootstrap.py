#!/usr/bin/env python3
"""Step 4: user-level bootstrap entrypoint and local instance lifecycle.

Orchestrates: config load and pre-flight, adapter resolution, partitioned
join and verify, runtime and uv placement, lockfile install (uv primary,
pip fallback), smoke import check, and atomic activation of the instance
pointer. Also carries install-state, drift detection, replace, rollback,
uninstall, and stale-lock recovery per install_policy.

Usage:
  python3 bootstrap.py --config bundle.json --root <dir> [--platform linux-x86_64] [--dry-run]
  python3 bootstrap.py --config bundle.json --root <dir> uninstall [--dry-run] [--purge-data]
  python3 bootstrap.py --config bundle.json --root <dir> status
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform as platform_mod
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core import config_loader, install_engine  # noqa: E402
from core.adapters import get_adapter  # noqa: E402
from core.adapters.local_io import LocalTarballAdapter, LocalZipAdapter  # noqa: E402


class BootstrapError(Exception):
    pass


def detect_platform():
    system = platform_mod.system().lower()
    machine = platform_mod.machine().lower()
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "arm64"}.get(machine, machine)
    os_name = "windows" if system.startswith("win") else "linux"
    return f"{os_name}-{arch}"


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def instance_dir(root, bundle, snapshot_id=None):
    return os.path.join(root, "instances", bundle["bundle_id"], snapshot_id or bundle["snapshot_id"])


def state_path(root, bundle):
    return os.path.join(root, "instances", bundle["bundle_id"], bundle["install_policy"]["state_file"])


def load_state(root, bundle):
    path = state_path(root, bundle)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    return {"instances": {}, "active": None}


def save_state(root, bundle, state):
    path = state_path(root, bundle)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
    os.replace(tmp, path)


def tracked_hashes(inst_dir):
    out = {}
    for root, dirs, files in os.walk(inst_dir):
        dirs[:] = [d for d in dirs if d not in ("user_data", "notebooks", "local_venvs")]
        for f in files:
            p = os.path.join(root, f)
            if not os.path.isfile(p) or os.path.islink(p):
                continue
            try:
                out[os.path.relpath(p, inst_dir)] = sha256_file(p)
            except OSError:
                continue
    return out


def check_drift(root, bundle, snapshot_id):
    state = load_state(root, bundle)
    record = state["instances"].get(snapshot_id)
    if not record:
        return []
    inst = instance_dir(root, bundle, snapshot_id)
    drift = []
    for rel, expected in record.get("tracked", {}).items():
        p = os.path.join(inst, rel)
        if not os.path.exists(p) or sha256_file(p) != expected:
            drift.append(rel)
    return drift


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def acquire_lock(root, bundle, snapshot_id):
    policy = bundle["install_policy"]
    lock_dir = os.path.join(root, "instances", bundle["bundle_id"], ".locks")
    os.makedirs(lock_dir, exist_ok=True)
    lock_path = os.path.join(lock_dir, f"{snapshot_id}.lock.json")
    if os.path.exists(lock_path):
        with open(lock_path, "r", encoding="utf-8") as fh:
            lock = json.load(fh)
        age = time.time() - lock.get("created", 0)
        if _pid_alive(lock.get("pid", -1)):
            raise BootstrapError(f"instance {snapshot_id} is locked by live pid {lock['pid']}")
        if age <= policy["stale_lock_ttl_seconds"]:
            raise BootstrapError(f"instance {snapshot_id} lock is fresh but its pid is dead; "
                                 f"retry after the stale lock TTL ({policy['stale_lock_ttl_seconds']}s)")
        os.remove(lock_path)  # stale lock recovery
    with open(lock_path, "w", encoding="utf-8") as fh:
        json.dump({"pid": os.getpid(), "created": time.time(), "snapshot_id": snapshot_id}, fh)
    return lock_path


def release_lock(lock_path):
    if lock_path and os.path.exists(lock_path):
        os.remove(lock_path)


def flip_pointer(root, bundle, snapshot_id):
    policy = bundle["install_policy"]
    pointer = os.path.join(root, "instances", bundle["bundle_id"], policy["pointer_name"])
    target = instance_dir(root, bundle, snapshot_id)
    if os.path.lexists(pointer):
        if os.path.isdir(pointer) and not os.path.islink(pointer):
            shutil.rmtree(pointer)
        else:
            os.remove(pointer)
    try:
        os.symlink(target, pointer)
    except OSError:
        with open(pointer + ".txt", "w", encoding="utf-8") as fh:
            fh.write(target)
    return pointer


def write_launchers(root, bundle, inst):
    policy = bundle["install_policy"]
    if policy["mutate_global_path"]:
        raise BootstrapError("mutate_global_path must be false")
    os.makedirs(os.path.join(root, "bin"), exist_ok=True)
    plat_python = os.path.join(inst, "runtime")
    run_sh = os.path.join(root, "bin", "run.sh")
    with open(run_sh, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\n"
                 f'ROOT="{inst}"\n'
                 'PY=$(find "$ROOT/runtime" -name python3 2>/dev/null | head -1)\n'
                 'PY=${PY:-$(find "$ROOT/runtime" -name python.exe 2>/dev/null | head -1)}\n'
                 'exec "$PY" "$@"\n')
    os.chmod(run_sh, 0o755)
    run_ps1 = os.path.join(root, "bin", "run.ps1")
    with open(run_ps1, "w", encoding="utf-8") as fh:
        fh.write(f'$Root = "{inst}"\n'
                 '$Py = Get-ChildItem -Path "$Root\\runtime" -Filter python.exe -Recurse | Select-Object -First 1\n'
                 '& $Py.FullName @args\n')
    return run_sh


def resolve_plan(bundle, platform_name, base_dir):
    runtime = bundle["runtime"]["targets"][platform_name]
    uv_t = bundle["uv"]["targets"][platform_name]
    plan = {
        "platform": platform_name,
        "runtime_adapter": runtime["source_adapter"],
        "runtime_unpack": runtime["unpack_subdir"],
        "uv_adapter": uv_t["source_adapter"],
        "uv_binary": uv_t["binary_name"],
        "lockfile": bundle["lockfiles"]["per_platform"][platform_name]["path"],
        "wheel_adapter": bundle["pip_fallback"]["wheel_adapter"],
    }
    return plan


def install(bundle, root, platform_name=None, base_dir=".", dry_run=False, force_fallback=False):
    platform_name = platform_name or detect_platform()
    if platform_name not in bundle["runtime"]["targets"]:
        raise BootstrapError(f"no runtime target for platform {platform_name}")
    plan = resolve_plan(bundle, platform_name, base_dir)
    policy = bundle["install_policy"]
    state = load_state(root, bundle)
    snapshot_id = bundle["snapshot_id"]
    active = state.get("active")
    if active and active != snapshot_id and not policy["allow_downgrade"]:
        if snapshot_id < active:
            raise BootstrapError(
                f"downgrade blocked: {snapshot_id} is older than active {active} "
                "(allow_downgrade is false; use an explicit rollback)")
    if dry_run:
        return {"dry_run": True, "plan": plan, "root": root, "snapshot_id": snapshot_id}
    config_loader.preflight(bundle, root)
    inst = instance_dir(root, bundle)
    if os.path.exists(inst) and state["instances"].get(snapshot_id):
        drift = check_drift(root, bundle, snapshot_id)
        if drift and policy["on_tracked_drift"] == "abort":
            raise BootstrapError(f"tracked drift in existing instance, aborting: {drift[:5]}")
        if drift:
            print(f"warning: tracked drift preserved in existing instance: {drift[:5]}", file=sys.stderr)
            return {"already_installed": True, "instance": inst, "drift": drift}
    lock_path = acquire_lock(root, bundle, snapshot_id)
    try:
        staging = inst + ".staging"
        if os.path.exists(staging):
            shutil.rmtree(staging)
        os.makedirs(staging)
        runtime_adapter = get_adapter(plan["runtime_adapter"], bundle.adapter(plan["runtime_adapter"]), bundle)
        runtime_dest = os.path.join(staging, plan["runtime_unpack"])
        if isinstance(runtime_adapter, (LocalTarballAdapter, LocalZipAdapter)):
            runtime_adapter.extract(runtime_dest, base_dir)
        else:
            artifact = runtime_adapter.fetch(staging, base_dir)
            raise BootstrapError(f"runtime adapter {runtime_adapter.id} cannot extract locally")
        uv_adapter = get_adapter(plan["uv_adapter"], bundle.adapter(plan["uv_adapter"]), bundle)
        uv_path = uv_adapter.fetch(os.path.join(staging, "bin"), base_dir)
        wheel_adapter = get_adapter(plan["wheel_adapter"], bundle.adapter(plan["wheel_adapter"]), bundle)
        wheelhouse_zip = wheel_adapter.fetch(staging, base_dir)
        wheelhouse_dir = os.path.join(staging, "cache", "wheelhouse")
        from core.adapters.local_io import safe_extract_zip
        safe_extract_zip(wheelhouse_zip, wheelhouse_dir)
        python_exe = None
        for dirpath, _dirs, files in os.walk(runtime_dest):
            for name in files:
                if name in ("python3", "python", "python.exe"):
                    python_exe = os.path.join(dirpath, name)
                    break
            if python_exe:
                break
        if not python_exe:
            raise BootstrapError("runtime extraction produced no python executable")
        if os.name != "nt":
            os.chmod(python_exe, 0o755)
        install_engine.ensure_pip(python_exe)
        lockfile_path = os.path.join(base_dir, plan["lockfile"])
        runner = install_engine.install(
            python_exe, lockfile_path, wheelhouse_dir,
            uv_exe=None if force_fallback else uv_path,
            cache_dir=os.path.join(staging, "cache", "uv"),
            use_fallback=force_fallback)
        smoke = subprocess.run([python_exe, "-c", "import sys; print(sys.version_info[:2])"],
                               capture_output=True, text=True)
        if smoke.returncode != 0:
            raise BootstrapError(f"smoke check failed: {smoke.stderr[-400:]}")
        if os.path.exists(inst):
            shutil.rmtree(inst)
        os.replace(staging, inst)
        wheels = [n for n in os.listdir(wheelhouse_dir) if n.endswith(".whl")] \
            if os.path.isdir(wheelhouse_dir) else []
        state = load_state(root, bundle)
        state["instances"][snapshot_id] = {
            "platform": platform_name, "runner": runner,
            "config_hash": bundle.effective_hash(),
            "tracked": tracked_hashes(inst), "wheels": wheels,
        }
        previous_active = state.get("active")
        state["active"] = snapshot_id
        keep = policy["keep_previous_instances"]
        others = sorted(s for s in state["instances"] if s != snapshot_id)
        for old in others[: max(0, len(others) - keep)]:
            old_dir = instance_dir(root, bundle, old)
            if os.path.exists(old_dir):
                shutil.rmtree(old_dir)
            del state["instances"][old]
        save_state(root, bundle, state)
        flip_pointer(root, bundle, snapshot_id)
        write_launchers(root, bundle, inst)
        return {"installed": snapshot_id, "instance": inst, "runner": runner,
                "previous_active": previous_active, "platform": platform_name}
    except BaseException:
        staging = inst + ".staging"
        if os.path.exists(staging):
            shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        release_lock(lock_path)


def rollback(bundle, root):
    policy = bundle["install_policy"]
    target = bundle["lifecycle"].get("rollback_to")
    state = load_state(root, bundle)
    if not target:
        candidates = sorted(s for s in state["instances"] if s != state.get("active"))
        target = candidates[-1] if candidates else None
    if not target or target not in state["instances"]:
        raise BootstrapError("no rollback target instance is installed")
    state["active"] = target
    save_state(root, bundle, state)
    flip_pointer(root, bundle, target)
    write_launchers(root, bundle, instance_dir(root, bundle, target))
    return {"rolled_back_to": target}


def uninstall(bundle, root, snapshot_id=None, dry_run=False, purge_data=False):
    policy = bundle["install_policy"]
    state = load_state(root, bundle)
    snapshot_id = snapshot_id or state.get("active")
    if snapshot_id not in state["instances"]:
        raise BootstrapError(f"instance {snapshot_id} is not installed")
    if dry_run:
        return {"dry_run": True, "would_remove": instance_dir(root, bundle, snapshot_id),
                "purge_data": purge_data}
    if policy["uninstall_behavior"] == "refuse_if_active_or_locked" and state.get("active") == snapshot_id:
        raise BootstrapError("uninstall refused: instance is active (refuse_if_active_or_locked)")
    if policy["uninstall_behavior"] == "dry_run_only":
        raise BootstrapError("uninstall refused: policy is dry_run_only")
    inst = instance_dir(root, bundle, snapshot_id)
    preserved = {}
    if not purge_data:
        for name in policy.get("preserve_user_data_dirs", []):
            src = os.path.join(inst, name)
            if os.path.isdir(src):
                dst = os.path.join(root, "preserved", snapshot_id, name)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
                preserved[name] = dst
    if os.path.exists(inst):
        shutil.rmtree(inst)
    del state["instances"][snapshot_id]
    if state.get("active") == snapshot_id:
        state["active"] = None
    save_state(root, bundle, state)
    return {"uninstalled": snapshot_id, "preserved": preserved}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="bootstrap")
    parser.add_argument("--config", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--platform", default=None)
    parser.add_argument("--base-dir", default=".")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force-pip-fallback", action="store_true")
    parser.add_argument("command", nargs="?", default="install",
                        choices=["install", "uninstall", "status", "rollback"])
    parser.add_argument("--purge-data", action="store_true")
    args = parser.parse_args(argv)
    try:
        bundle = config_loader.load_config(args.config)
        if args.command == "status":
            state = load_state(args.root, bundle)
            print(json.dumps(state, indent=2, sort_keys=True))
            return 0
        if args.command == "uninstall":
            result = uninstall(bundle, args.root, dry_run=args.dry_run, purge_data=args.purge_data)
        elif args.command == "rollback":
            result = rollback(bundle, args.root)
        else:
            result = install(bundle, args.root, args.platform, args.base_dir,
                             dry_run=args.dry_run, force_fallback=args.force_pip_fallback)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except config_loader.ConfigError as exc:
        print(f"invalid config: {exc}", file=sys.stderr)
        return config_loader.EXIT_INVALID
    except (BootstrapError, install_engine.InstallError) as exc:
        print(f"bootstrap failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
