#!/usr/bin/env python3
"""Consumer runner: installs a bundle from a bucket or a local directory. Single file, stdlib only."""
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
import tarfile
import urllib.request
import zipfile

MANIFEST_SUFFIX = ".parts.json"
ACCEPTED_MANIFEST_VERSIONS = ("1.0.0", "1.2.0")

class RunnerError(Exception):
    pass

def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def detect_platform():
    machine = platform_mod.machine().lower()
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "arm64"}.get(machine, machine)
    os_name = "windows" if platform_mod.system().lower().startswith("win") else "linux"
    return f"{os_name}-{arch}"

class LocalSource:
    def __init__(self, root):
        self.root = root

    def read_json(self, rel):
        with open(os.path.join(self.root, rel), "r", encoding="utf-8") as fh:
            return json.load(fh)

    def fetch(self, rel, dest):
        src = os.path.join(self.root, rel)
        if not os.path.exists(src):
            raise RunnerError(f"missing file in source directory: {rel}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(src, dest)
        return dest

    def list(self, rel=""):
        base = os.path.join(self.root, rel)
        out = []
        for dirpath, _dirs, files in os.walk(base):
            for f in files:
                out.append(os.path.relpath(os.path.join(dirpath, f), self.root).replace(os.sep, "/"))
        return sorted(out)

class HfBucketSource:
    """Public bucket read over HTTPS. Listing uses the bucket tree API;
    file bytes come from the bucket resolve endpoint."""

    def __init__(self, uri):
        if not uri.startswith("hf://buckets/"):
            raise RunnerError(f"not an hf bucket uri: {uri}")
        parts = uri[len("hf://buckets/"):].split("/", 2)
        if len(parts) < 2:
            raise RunnerError(f"malformed hf bucket uri: {uri}")
        self.namespace, self.name = parts[0], parts[1]
        self.prefix = parts[2].strip("/") if len(parts) > 2 else ""
        self.token = os.environ.get("HF_TOKEN")

    def _request(self, url):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)

    def _url(self, rel):
        path = f"{self.prefix}/{rel}" if self.prefix else rel
        return f"https://huggingface.co/buckets/{self.namespace}/{self.name}/resolve/{path}"

    def read_json(self, rel):
        with self._request(self._url(rel)) as resp:
            return json.load(resp)

    def fetch(self, rel, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".tmp"
        for attempt in range(3):
            try:
                with self._request(self._url(rel)) as resp, open(tmp, "wb") as fh:
                    shutil.copyfileobj(resp, fh, 1024 * 1024)
                os.replace(tmp, dest)
                return dest
            except BaseException:
                if os.path.exists(tmp):
                    os.remove(tmp)
                if attempt == 2:
                    raise
                time.sleep(5)

    def list(self, rel=""):
        base = f"{self.prefix}/{rel}".strip("/")
        url = (f"https://huggingface.co/api/buckets/{self.namespace}/{self.name}"
               f"/tree/{base}?recursive=true")
        with self._request(url) as resp:
            entries = json.load(resp)
        out = []
        for e in entries:
            if e.get("type") == "file":
                p = e["path"]
                out.append(p[len(self.prefix) + 1:] if self.prefix and p.startswith(self.prefix + "/") else p)
        return sorted(out)

def join_parts(source, manifest_rel, work_dir):
    manifest = source.read_json(manifest_rel)
    if manifest.get("schema_version") not in ACCEPTED_MANIFEST_VERSIONS:
        raise RunnerError(f"unsupported manifest schema_version {manifest.get('schema_version')}")
    manifest_dir = os.path.dirname(manifest_rel)
    out = os.path.join(work_dir, manifest["archive_name"])
    free = shutil.disk_usage(work_dir).free
    if free < manifest["full_size_bytes"]:
        raise RunnerError("insufficient free disk for join")
    tmp = out + ".join_tmp"
    digest = hashlib.sha256()
    total = 0
    try:
        with open(tmp, "wb") as dst:
            for part in sorted(manifest["parts"], key=lambda p: p["index"]):
                part_path = source.fetch(f"{manifest_dir}/{part['filename']}" if manifest_dir else part["filename"],
                                         os.path.join(work_dir, part["filename"]))
                if os.path.getsize(part_path) != part["size_bytes"] or sha256_file(part_path) != part["sha256"]:
                    raise RunnerError(f"part verification failed: {part['filename']}")
                with open(part_path, "rb") as src:
                    for block in iter(lambda: src.read(1024 * 1024), b""):
                        dst.write(block)
                        digest.update(block)
                        total += len(block)
                os.remove(part_path)
        if total != manifest["full_size_bytes"] or digest.hexdigest() != manifest["full_sha256"]:
            raise RunnerError("full archive hash mismatch after join")
        os.replace(tmp, out)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return out

def materialize(source, artifact_rel, expected_sha256, work_dir):
    """Fetch an artifact, joining it first when a parts manifest stands
    beside it, and verify its SHA-256 against the bundle config."""
    manifest_rel = artifact_rel + MANIFEST_SUFFIX
    if manifest_rel in source.list(os.path.dirname(manifest_rel)):
        out = join_parts(source, manifest_rel, work_dir)
    else:
        out = source.fetch(artifact_rel, os.path.join(work_dir, os.path.basename(artifact_rel)))
    if expected_sha256 and sha256_file(out) != expected_sha256:
        raise RunnerError(f"SHA-256 mismatch for {artifact_rel}")
    return out

def _check_members(names):
    case_fold_check = os.name == "nt"
    seen = {}
    for name in names:
        norm = name.replace("\\", "/")
        if os.path.isabs(name) or norm.startswith("/") or norm.startswith("../") or "/../" in norm:
            raise RunnerError(f"unsafe archive member path: {name!r}")
        if case_fold_check:
            folded = norm.lower()
            if folded in seen and seen[folded] != norm:
                raise RunnerError(f"case-folded duplicate archive member: {name!r}")
            seen[folded] = norm

def safe_extract(archive, dest):
    os.makedirs(dest, exist_ok=True)
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            _check_members(zf.namelist())
            zf.extractall(dest)
        return dest
    with tarfile.open(archive) as tf:
        members = tf.getmembers()
        _check_members([m.name for m in members])
        for m in members:
            if m.issym() or m.islnk():
                if os.path.isabs(m.linkname):
                    raise RunnerError(f"unsafe link in archive: {m.name!r}")
                base = os.path.dirname(m.name.replace("\\", "/")) if m.issym() else ""
                resolved = os.path.normpath(os.path.join(base, m.linkname.replace("\\", "/")))
                if resolved == ".." or resolved.startswith("../") or os.path.isabs(resolved):
                    raise RunnerError(f"unsafe link in archive: {m.name!r}")
        tf.extractall(dest, filter="data")
    entries = os.listdir(dest)
    if len(entries) == 1 and os.path.isdir(os.path.join(dest, entries[0])):
        inner = os.path.join(dest, entries[0])
        for entry in os.listdir(inner):
            shutil.move(os.path.join(inner, entry), os.path.join(dest, entry))
        os.rmdir(inner)
    return dest

def find_python(inst_dir):
    for dirpath, _dirs, files in os.walk(inst_dir):
        for name in files:
            if name in ("python3", "python", "python.exe"):
                return os.path.join(dirpath, name)
    return None

def finish_install(source, bundle, platform_name, root, staging_inst, snapshot_id, work,
                   smoke_import=None, use_pip_fallback=False):
    snap = snapshot_id
    uv_t = bundle["uv"]["targets"][platform_name]
    inst = os.path.join(root, "instances", bundle["bundle_id"], snapshot_id)
    uv_adapter = bundle["adapters"][uv_t["source_adapter"]]
    uv_path = source.fetch(f"{snap}/{uv_adapter['path']}", os.path.join(staging_inst, "bin", uv_t["binary_name"]))
    if sha256_file(uv_path) != uv_t["sha256"]:
        raise RunnerError("uv binary SHA-256 mismatch")
    if os.name != "nt":
        os.chmod(uv_path, 0o755)
    wheel_adapter = bundle["adapters"][bundle["pip_fallback"]["wheel_adapter"]]
    wheelhouse_zip = materialize(source, f"{snap}/{wheel_adapter['path']}",
                                  wheel_adapter.get("integrity", {}).get("expected_sha256"), work)
    wheelhouse = os.path.join(staging_inst, "cache", "wheelhouse")
    safe_extract(wheelhouse_zip, wheelhouse)
    lock_rel = bundle["lockfiles"]["per_platform"][platform_name]["path"]
    lockfile = source.fetch(f"{snap}/{lock_rel}", os.path.join(work, os.path.basename(lock_rel)))
    if sha256_file(lockfile) != bundle["lockfiles"]["per_platform"][platform_name]["sha256"]:
        raise RunnerError("lockfile SHA-256 mismatch")
    python_exe = find_python(staging_inst)
    if not python_exe:
        raise RunnerError("runtime extraction produced no python executable")
    if os.name != "nt":
        os.chmod(python_exe, 0o755)
    subprocess.run([python_exe, "-m", "ensurepip", "--upgrade"], capture_output=True, text=True)
    if use_pip_fallback:
        proc = subprocess.run([python_exe, "-m", "pip", "install", "--no-index",
                               "--find-links", wheelhouse, "--require-hashes", "-r", lockfile],
                              capture_output=True, text=True)
        runner_used = "pip-fallback"
    else:
        proc = subprocess.run([uv_path, "pip", "install", "--offline", "--require-hashes",
                               "--no-index", "--find-links", wheelhouse, "-r", lockfile,
                               "--python", python_exe, "--system", "--break-system-packages",
                               "--cache-dir", os.path.join(staging_inst, "cache", "uv")],
                              capture_output=True, text=True)
        runner_used = "uv"
    if proc.returncode != 0:
        raise RunnerError(f"{runner_used} install failed: {proc.stderr.strip()[-600:]}")
    smoke_code = "import sys; print(sys.version)"
    if smoke_import:
        smoke_code = f"import {smoke_import}; print({smoke_import}.__version__ if hasattr({smoke_import}, '__version__') else 'ok')"
    smoke = subprocess.run([python_exe, "-c", smoke_code], capture_output=True, text=True)
    if smoke.returncode != 0:
        raise RunnerError(f"smoke check failed: {smoke.stderr[-400:]}")
    if os.path.exists(inst):
        shutil.rmtree(inst)
    os.makedirs(os.path.dirname(inst), exist_ok=True)
    os.replace(staging_inst, inst)
    pointer_path = os.path.join(root, "instances", bundle["bundle_id"], "current")
    if os.path.lexists(pointer_path):
        os.remove(pointer_path) if not os.path.isdir(pointer_path) else shutil.rmtree(pointer_path)
    try:
        os.symlink(inst, pointer_path)
    except OSError:
        with open(pointer_path + ".txt", "w", encoding="utf-8") as fh:
            fh.write(inst)
    os.makedirs(os.path.join(root, "bin"), exist_ok=True)
    with open(os.path.join(root, "bin", "run.sh"), "w", encoding="utf-8") as fh:
        fh.write('#!/bin/sh\nexec "$(find "' + inst + '/runtime" -name python3 | head -1)" "$@"\n')
    os.chmod(os.path.join(root, "bin", "run.sh"), 0o755)
    with open(os.path.join(root, "bin", "run.ps1"), "w", encoding="utf-8") as fh:
        fh.write('$py = Get-ChildItem "' + inst + '\\runtime" -Filter python.exe -Recurse | Select-Object -First 1\n& $py.FullName @args\n')
    state = {"active": snapshot_id, "platform": platform_name, "runner": runner_used,
             "instance": inst, "smoke": smoke.stdout.strip()}
    with open(os.path.join(root, "instances", bundle["bundle_id"], ".install-state.json"), "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)
    print(json.dumps(state, indent=2))
    return 0


def cmd_install(args):
    platform_name = args.platform or detect_platform()
    if args.bucket:
        source = HfBucketSource(args.bucket)
    elif args.source_dir:
        source = LocalSource(args.source_dir)
    else:
        raise RunnerError("one of --bucket or --source-dir is required")
    pointer = source.read_json("current.json")
    snapshot_id = pointer["snapshot_id"]
    snap = snapshot_id  # snapshot files live beside current.json under <snapshot_id>/
    bundle = source.read_json(f"{snap}/bundle.json")
    if bundle["snapshot_id"] != snapshot_id:
        raise RunnerError("pointer and bundle snapshot_id disagree")
    runtime = bundle["runtime"]["targets"][platform_name]
    uv_t = bundle["uv"]["targets"][platform_name]
    root = os.path.abspath(os.path.expanduser(args.root))
    inst = os.path.join(root, "instances", bundle["bundle_id"], snapshot_id)
    if os.path.exists(inst) and not args.force:
        print(f"already installed: {inst} (use --force to reinstall)")
        return 0
    work = os.path.join(root, "_staging", snapshot_id)
    if os.path.exists(work):
        shutil.rmtree(work)
    os.makedirs(work)
    try:
        runtime_adapter = bundle["adapters"][runtime["source_adapter"]]
        runtime_rel = f"{snap}/{runtime_adapter['path']}"
        runtime_archive = materialize(source, runtime_rel, runtime["sha256"], work)
        staging_inst = inst + ".staging"
        if os.path.exists(staging_inst):
            shutil.rmtree(staging_inst)
        runtime_dest = os.path.join(staging_inst, runtime["unpack_subdir"])
        safe_extract(runtime_archive, runtime_dest)
        state = finish_install(source, bundle, platform_name, root, staging_inst, snapshot_id, work,
                               smoke_import=args.smoke_import, use_pip_fallback=args.use_pip_fallback)
        print(json.dumps(state, indent=2))
        return 0
    finally:
        if os.path.exists(work):
            shutil.rmtree(work, ignore_errors=True)

def cmd_finalize(args):
    platform_name = args.platform or detect_platform()
    if args.bucket:
        source = HfBucketSource(args.bucket)
    elif args.source_dir:
        source = LocalSource(args.source_dir)
    else:
        raise RunnerError("one of --bucket or --source-dir is required")
    pointer = source.read_json("current.json")
    snapshot_id = pointer["snapshot_id"]
    bundle = source.read_json(f"{snapshot_id}/bundle.json")
    if bundle["snapshot_id"] != snapshot_id:
        raise RunnerError("pointer and bundle snapshot_id disagree")
    root = os.path.abspath(os.path.expanduser(args.root))
    work = os.path.join(root, "_staging", snapshot_id)
    if os.path.exists(work):
        shutil.rmtree(work)
    os.makedirs(work)
    try:
        state = finish_install(source, bundle, platform_name, root, os.path.abspath(args.staging),
                               snapshot_id, work, smoke_import=args.smoke_import,
                               use_pip_fallback=args.use_pip_fallback)
        print(json.dumps(state, indent=2))
        return 0
    finally:
        if os.path.exists(work):
            shutil.rmtree(work, ignore_errors=True)


def cmd_unpack(args):
    source = LocalSource(args.source_dir)
    os.makedirs(args.out, exist_ok=True)
    names = source.list()
    joined = {}
    for rel in names:
        if rel.endswith(MANIFEST_SUFFIX):
            archive_rel = rel[: -len(MANIFEST_SUFFIX)]
            joined[archive_rel] = join_parts(source, rel, args.out)
    extracted = []
    archive_rels = sorted(set(names) | set(joined))
    for rel in archive_rels:
        if rel.endswith((".tar.gz", ".tgz", ".zip")):
            archive = joined.get(rel) or source.fetch(rel, os.path.join(args.out, os.path.basename(rel)))
            dest = os.path.join(args.out, os.path.splitext(os.path.splitext(os.path.basename(rel))[0])[0])
            safe_extract(archive, dest)
            extracted.append(dest)
    print(json.dumps({"extracted": extracted}, indent=2))
    return 0

def cmd_status(args):
    root = os.path.abspath(os.path.expanduser(args.root))
    found = []
    base = os.path.join(root, "instances")
    for dirpath, _dirs, files in os.walk(base):
        if ".install-state.json" in files:
            with open(os.path.join(dirpath, ".install-state.json"), "r", encoding="utf-8") as fh:
                found.append(json.load(fh))
    print(json.dumps(found, indent=2))
    return 0

def main(argv=None):
    parser = argparse.ArgumentParser(prog="runner")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("install")
    p.add_argument("--bucket")
    p.add_argument("--source-dir")
    p.add_argument("--root", required=True)
    p.add_argument("--platform", default=None)
    p.add_argument("--smoke-import", default=None)
    p.add_argument("--use-pip-fallback", action="store_true")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_install)
    p = sub.add_parser("finalize")
    p.add_argument("--bucket")
    p.add_argument("--source-dir")
    p.add_argument("--root", required=True)
    p.add_argument("--staging", required=True)
    p.add_argument("--platform", default=None)
    p.add_argument("--smoke-import", default=None)
    p.add_argument("--use-pip-fallback", action="store_true")
    p.set_defaults(fn=cmd_finalize)
    p = sub.add_parser("unpack")
    p.add_argument("--source-dir", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_unpack)
    p = sub.add_parser("status")
    p.add_argument("--root", required=True)
    p.set_defaults(fn=cmd_status)
    args = parser.parse_args(argv)
    try:
        return args.fn(args)
    except RunnerError as exc:
        print(f"runner failed: {exc}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
