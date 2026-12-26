#!/usr/bin/env python3
"""Publish a built snapshot prefix to a Hugging Face bucket.

Uploads the consumer runner and spec at the bucket root, then syncs the
prefix directory (current.json plus the immutable snapshot directory) to
the bucket prefix. Publishing is one-way and additive: snapshot directories
are never overwritten by this script, and current.json is synced last.

Usage:
  HF_TOKEN_FILE=~/workspace/.keys/hf-filing-catalog.token \
  python3 scripts/publish_bucket.py --prefix-dir <dir> \
      --bucket DerivedFunction1/portable-python --prefix core/linux-x86_64/py312
"""
from __future__ import annotations

import argparse
import json
import os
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
    parser.add_argument("--hf", default=os.path.expanduser("~/workspace/duckdb-fix-venv/bin/hf"))
    parser.add_argument("--token-file", default=os.environ.get("HF_TOKEN_FILE"))
    args = parser.parse_args(argv)
    env = dict(os.environ)
    if args.token_file:
        with open(os.path.expanduser(args.token_file), "r", encoding="utf-8") as fh:
            env["HF_TOKEN"] = fh.read().strip()
    base = f"hf://buckets/{args.bucket}"
    run([args.hf, "buckets", "create", args.bucket, "--exist-ok"], env)
    for name in ("runner.py", "CONSUMER-SPEC.md"):
        run([args.hf, "buckets", "cp", os.path.join(ROOT, "consumer", name), f"{base}/consumer/{name}"], env)
    # Snapshot directory first, current.json last: a reader never sees a
    # pointer to a snapshot whose bytes are not yet in the bucket.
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
