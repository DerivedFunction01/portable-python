#!/usr/bin/env python3
"""Build a snapshot with frozen artifact hashes from the pinned upstream artifacts."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import archive_parts  # noqa: E402

PY_VERSION = "3.12.8"
RELEASE_TAG = "20250106"
UV_VERSION = "0.5.20"
PIP_VERSION = "24.3.1"
DEMO_PACKAGES = ["packaging==24.2"]

URLS = {
    "runtime_linux": f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE_TAG}/"
                     f"cpython-{PY_VERSION}+{RELEASE_TAG}-x86_64-unknown-linux-gnu-install_only.tar.gz",
    "runtime_windows": f"https://github.com/astral-sh/python-build-standalone/releases/download/{RELEASE_TAG}/"
                       f"cpython-{PY_VERSION}+{RELEASE_TAG}-x86_64-pc-windows-msvc-install_only.tar.gz",
    "uv_linux": f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/uv-x86_64-unknown-linux-gnu.tar.gz",
    "uv_windows": f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/uv-x86_64-pc-windows-msvc.zip",
}
RUNTIME_LINUX_NAME = f"cpython-{PY_VERSION}+{RELEASE_TAG}-x86_64-unknown-linux-gnu-install_only.tar.gz"
RUNTIME_WINDOWS_NAME = f"cpython-{PY_VERSION}+{RELEASE_TAG}-x86_64-pc-windows-msvc-install_only.tar.gz"

def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def download(url, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return dest
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".tmp"
    req = urllib.request.Request(url, headers={"User-Agent": "portable-python-build"})
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as fh:
        shutil.copyfileobj(resp, fh, 1024 * 1024)
    os.replace(tmp, dest)
    return dest

def partition(archive_path, out_dir, chunk_size):
    os.makedirs(out_dir, exist_ok=True)
    dest = os.path.join(out_dir, os.path.basename(archive_path))
    shutil.copy2(archive_path, dest)
    result = archive_parts.split_archive(dest, out_dir, chunk_size=chunk_size)
    os.remove(dest)
    return result["manifest"]

def _packages(args):
    return args.packages if args.packages else list(DEMO_PACKAGES)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="build_snapshot")
    parser.add_argument("--out", required=True, help="prefix directory (holds current.json and <snapshot_id>/)")
    parser.add_argument("--work", default=None, help="download/build cache (default: <out>/.build-work)")
    parser.add_argument("--chunk-size", type=int, default=8 * 1024 * 1024)
    parser.add_argument("--snapshot-id", default=None)
    parser.add_argument("--packages", action="append", default=None, help="package spec (repeatable); default: the demo package")
    parser.add_argument("--bundle-id", default=None, help="override the bundle_id from bundle.example.json")
    args = parser.parse_args(argv)
    out = os.path.abspath(args.out)
    work = os.path.abspath(args.work) if args.work else os.path.join(out, ".build-work")
    downloads = os.path.join(work, "downloads")
    snapshot_id = args.snapshot_id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%MZ") + "-r1"
    snap = os.path.join(out, snapshot_id)
    if os.path.exists(snap):
        print(f"snapshot already exists, refusing to overwrite: {snap}", file=sys.stderr)
        return 1
    os.makedirs(os.path.join(snap, "artifacts"))
    os.makedirs(os.path.join(snap, "bin", "linux-x86_64"))
    os.makedirs(os.path.join(snap, "bin", "windows-x86_64"))
    os.makedirs(os.path.join(snap, "cache"))
    os.makedirs(os.path.join(snap, "locks"))

    runtime_linux = download(URLS["runtime_linux"], os.path.join(downloads, RUNTIME_LINUX_NAME))
    runtime_windows = download(URLS["runtime_windows"], os.path.join(downloads, RUNTIME_WINDOWS_NAME))
    uv_linux_tar = download(URLS["uv_linux"], os.path.join(downloads, "uv-linux.tar.gz"))
    uv_windows_zip = download(URLS["uv_windows"], os.path.join(downloads, "uv-windows.zip"))
    uv_linux_bin = os.path.join(work, "uv-linux", "uv")
    if not os.path.exists(uv_linux_bin):
        with tarfile.open(uv_linux_tar) as tf:
            tf.extractall(os.path.join(work, "uv-linux-raw"), filter="data")
        for dirpath, _d, files in os.walk(os.path.join(work, "uv-linux-raw")):
            if "uv" in files:
                os.makedirs(os.path.dirname(uv_linux_bin), exist_ok=True)
                shutil.copy2(os.path.join(dirpath, "uv"), uv_linux_bin)
    uv_windows_bin = os.path.join(work, "uv-windows", "uv.exe")
    if not os.path.exists(uv_windows_bin):
        with zipfile.ZipFile(uv_windows_zip) as zf:
            zf.extractall(os.path.join(work, "uv-windows-raw"))
        for dirpath, _d, files in os.walk(os.path.join(work, "uv-windows-raw")):
            if "uv.exe" in files:
                os.makedirs(os.path.dirname(uv_windows_bin), exist_ok=True)
                shutil.copy2(os.path.join(dirpath, "uv.exe"), uv_windows_bin)

    wanted = _packages(args) + [f"pip=={PIP_VERSION}"]
    uv_platform = {"linux-x86_64": "x86_64-manylinux_2_28", "windows-x86_64": "x86_64-pc-windows-msvc"}
    plat_args = {
        "linux-x86_64": ["--platform", "manylinux_2_28_x86_64", "--platform", "manylinux_2_17_x86_64",
                         "--platform", "manylinux2014_x86_64", "--platform", "manylinux1_x86_64",
                         "--platform", "linux_x86_64"],
        "windows-x86_64": ["--platform", "win_amd64"],
    }
    wheel_src = os.path.join(work, "wheels")
    os.makedirs(wheel_src, exist_ok=True)
    req_in = os.path.join(work, "requirements.in")
    with open(req_in, "w", encoding="utf-8") as fh:
        fh.write("\n".join(wanted) + "\n")
    all_entries = {}
    lock_hashes = {}
    for plat in ("linux-x86_64", "windows-x86_64"):
        compiled = subprocess.run([uv_linux_bin, "pip", "compile", req_in, "--python-version", "3.12",
                                   "--python-platform", uv_platform[plat], "--generate-hashes",
                                   "--no-header", "--no-annotate", "--quiet"],
                                  check=True, capture_output=True, text=True).stdout
        lock_path = os.path.join(snap, "locks", f"requirements-{plat}.lock")
        with open(lock_path, "w", encoding="utf-8") as fh:
            fh.write(compiled)
        lock_hashes[plat] = sha256_file(lock_path)
        pins = []
        for line in compiled.splitlines():
            line = line.strip()
            if "==" in line and not line.startswith(("--hash", "#")):
                pins.append(line.split("\\")[0].split(";")[0].strip())
        dest = os.path.join(work, f"wheels-{plat}")
        os.makedirs(dest, exist_ok=True)
        if not os.listdir(dest):
            subprocess.run([sys.executable, "-m", "pip", "download", "-d", dest, "--no-deps",
                            "--python-version", "3.12", "--abi", "cp312", "--abi", "abi3",
                            "--only-binary=:all:"] + plat_args[plat] + pins,
                           check=True, capture_output=True, text=True)
        for name in sorted(f for f in os.listdir(dest) if f.endswith(".whl")):
            shutil.copy2(os.path.join(dest, name), os.path.join(wheel_src, name))
            digest = sha256_file(os.path.join(dest, name))
            dist, version = name.split("-")[:2]
            all_entries[name] = (dist.replace("_", "-"), version, digest)
    wheels = sorted(all_entries)
    entries = sorted(all_entries.values())
    wheelhouse_zip = os.path.join(work, "wheelhouse-core-py312.zip")
    with zipfile.ZipFile(wheelhouse_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in wheels:
            zf.write(os.path.join(wheel_src, name), name)

    shutil.copy2(uv_linux_bin, os.path.join(snap, "bin", "linux-x86_64", "uv"))
    shutil.copy2(uv_windows_bin, os.path.join(snap, "bin", "windows-x86_64", "uv.exe"))
    partition(runtime_linux, os.path.join(snap, "artifacts"), args.chunk_size)
    partition(runtime_windows, os.path.join(snap, "artifacts"), args.chunk_size)
    partition(wheelhouse_zip, os.path.join(snap, "cache"), args.chunk_size)

    hashes = {
        "runtime_linux": sha256_file(runtime_linux),
        "runtime_windows": sha256_file(runtime_windows),
        "uv_linux": sha256_file(uv_linux_bin),
        "uv_windows": sha256_file(uv_windows_bin),
        "wheelhouse": sha256_file(wheelhouse_zip),
        "pip_wheel": next(h for n, _v, h in entries if n == "pip"),
    }

    with open(os.path.join(ROOT, "bundle.example.json"), "r", encoding="utf-8") as fh:
        bundle = json.load(fh)
    bundle["snapshot_id"] = snapshot_id
    if args.bundle_id:
        bundle["bundle_id"] = args.bundle_id
    bundle["runtime"]["targets"]["linux-x86_64"]["sha256"] = hashes["runtime_linux"]
    bundle["runtime"]["targets"]["windows-x86_64"]["sha256"] = hashes["runtime_windows"]
    bundle["uv"]["targets"]["linux-x86_64"]["sha256"] = hashes["uv_linux"]
    bundle["uv"]["targets"]["windows-x86_64"]["sha256"] = hashes["uv_windows"]
    bundle["pip_fallback"]["sha256"] = hashes["pip_wheel"]
    for plat in ("linux-x86_64", "windows-x86_64"):
        bundle["lockfiles"]["per_platform"][plat]["sha256"] = lock_hashes[plat]
    bundle["adapters"]["runtime_linux_tarball"]["integrity"]["expected_sha256"] = hashes["runtime_linux"]
    win_adapter = bundle["adapters"]["runtime_windows_zip"]
    win_adapter["type"] = "local_tarball"
    win_adapter["path"] = f"artifacts/{RUNTIME_WINDOWS_NAME}"
    win_adapter["integrity"]["manifest_path"] = f"artifacts/{RUNTIME_WINDOWS_NAME}.parts.json"
    win_adapter["integrity"]["expected_sha256"] = hashes["runtime_windows"]
    win_adapter["options"] = {"compression": "gzip", "strip_components": 1}
    bundle["adapters"]["wheelhouse_local_zip"]["integrity"]["expected_sha256"] = hashes["wheelhouse"]
    bundle["adapters"]["uv_linux_bin"]["integrity"]["expected_sha256"] = hashes["uv_linux"]
    bundle["adapters"]["uv_windows_bin"]["integrity"]["expected_sha256"] = hashes["uv_windows"]
    bundle["partition_policy"]["chunk_size_mode"] = "fixed"
    bundle["partition_policy"]["fixed_chunk_size_bytes"] = args.chunk_size
    with open(os.path.join(snap, "bundle.json"), "w", encoding="utf-8") as fh:
        json.dump(bundle, fh, indent=2)
    pointer = {"snapshot_id": snapshot_id, "bundle_id": bundle["bundle_id"],
               "platform": "linux-x86_64", "schema_version": bundle["schema_version"],
               "runtime_artifact": f"{snapshot_id}/artifacts/{RUNTIME_LINUX_NAME}",
               "runtime_manifest": f"{snapshot_id}/artifacts/{RUNTIME_LINUX_NAME}.parts.json"}
    with open(os.path.join(out, "current.json"), "w", encoding="utf-8") as fh:
        json.dump(pointer, fh, indent=2)
    print(json.dumps({"snapshot_id": snapshot_id, "snapshot_dir": snap, "hashes": hashes}, indent=2))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
