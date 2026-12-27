#!/usr/bin/env python3
"""Publish a built snapshot prefix to a Hugging Face bucket."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

def run(cmd, env):
    proc = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if proc.returncode != 0:
        print(proc.stdout[-1000:], file=sys.stderr)
        print(proc.stderr[-1000:], file=sys.stderr)
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(cmd[:4])} ...")
    return proc.stdout.strip()

def main(argv=None):
    parser = argparse.ArgumentParser(prog="publish_bucket")
    parser.add_argument("--prefix-dir", required=True)
    parser.add_argument("--bucket", required=True, help="namespace/name")
    parser.add_argument("--prefix", required=True, help="e.g. core/linux-x86_64/py312")
    parser.add_argument("--hf", default=os.environ.get("HF_CLI") or shutil.which("hf"))
    parser.add_argument("--token-file", default=os.environ.get("HF_TOKEN_FILE"))
    args = parser.parse_args(argv)
    if not args.hf:
        print("hf CLI not found: pass --hf or set HF_CLI", file=sys.stderr)
        return 2
    env = dict(os.environ)
    if args.token_file:
        with open(os.path.expanduser(args.token_file), "r", encoding="utf-8") as fh:
            env["HF_TOKEN"] = fh.read().strip()
    base = f"hf://buckets/{args.bucket}"
    run([args.hf, "buckets", "create", args.bucket, "--exist-ok"], env)
    for name in ("runner.py", "bootstrap.sh", "bootstrap.ps1", "CONSUMER-SPEC.md"):
        run([args.hf, "buckets", "cp", os.path.join(ROOT, "consumer", name), f"{base}/consumer/{name}"], env)
    with open(os.path.join(args.prefix_dir, "current.json"), "r", encoding="utf-8") as fh:
        snapshot_id = json.load(fh)["snapshot_id"]
    run([args.hf, "buckets", "sync", os.path.join(args.prefix_dir, snapshot_id),
         f"{base}/{args.prefix}/{snapshot_id}"], env)
    run([args.hf, "buckets", "cp", os.path.join(args.prefix_dir, "current.json"),
         f"{base}/{args.prefix}/current.json"], env)
    info = run([args.hf, "buckets", "info", args.bucket, "--format", "json"], env)
    print(info)
    print(json.dumps({"published_snapshot": snapshot_id, "bucket": args.bucket, "prefix": args.prefix}))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
