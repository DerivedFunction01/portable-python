#!/usr/bin/env python3
"""archive_parts.py — Stdlib-only partitioned archive splitter, joiner, and verifier.

Supports:
  - split:      Partition an archive into fixed-size or self-tuned ('auto') chunks
                (<name>.part0001...) and write a JSON manifest (<name>.parts.json)
                with part and full SHA-256.
  - join:       Check free disk headroom, verify every part hash, stream-reassemble
                atomically into a temp file, verify full-archive SHA-256, and promote
                via os.replace (rollback on error).
  - verify:     Verify every part exists and matches recorded size and SHA-256, and
                optionally verify an assembled archive against the manifest.
  - --self-test Run automated tests covering round-trip, tampered part, missing part,
                full-archive hash mismatch rollback, insufficient-disk pre-flight,
                and auto-tuning chunk size behavior.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
from typing import Dict, List, Optional, Tuple

MANIFEST_SCHEMA_VERSION = "1.0.0"
ACCEPTED_MANIFEST_VERSIONS = ("1.0.0", "1.2.0")
SCHEMA_VERSION = MANIFEST_SCHEMA_VERSION
DEFAULT_CHUNK_SIZE = 50 * 1024 * 1024  # 50 MiB
DEFAULT_MIN_CHUNK_SIZE = 1 * 1024 * 1024  # 1 MiB
DEFAULT_MAX_CHUNK_SIZE = 512 * 1024 * 1024  # 512 MiB
DEFAULT_MAX_PARTS = 500
IO_BLOCK_SIZE = 1024 * 1024  # 1 MiB
MANIFEST_SUFFIX = ".parts.json"


def _sha256_file(path: str) -> Tuple[str, int]:
    """Compute SHA-256 hex digest and total byte count of a file."""
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb") as fh:
        while True:
            block = fh.read(IO_BLOCK_SIZE)
            if not block:
                break
            digest.update(block)
            total += len(block)
    return digest.hexdigest(), total


def _part_name(archive_name: str, index: int, width: int = 4) -> str:
    return f"{archive_name}.part{index:0{width}d}"


def _check_free_space(target_dir: str, required_bytes: int) -> None:
    """Abort before writing if target filesystem lacks required free space."""
    os.makedirs(target_dir, exist_ok=True)
    usage = shutil.disk_usage(target_dir)
    if usage.free < required_bytes:
        raise OSError(
            f"INSUFFICIENT_DISK_SPACE: dir={target_dir} free={usage.free} required={required_bytes}"
        )


def select_chunk_size(
    full_size_bytes: int,
    chunk_size_spec: str | int = "auto",
    adapter_limit_bytes: Optional[int] = None,
    min_chunk_bytes: int = DEFAULT_MIN_CHUNK_SIZE,
    max_chunk_bytes: int = DEFAULT_MAX_CHUNK_SIZE,
    max_parts: int = DEFAULT_MAX_PARTS,
    default_chunk_bytes: int = DEFAULT_CHUNK_SIZE,
) -> Tuple[int, str]:
    """Resolve effective chunk size and mode ('auto' or 'fixed').

    When auto-tuning:
      1. Start from default_chunk_bytes (50 MiB).
      2. Cap at adapter_limit_bytes when supplied.
      3. Clamp into [min_chunk_bytes, max_chunk_bytes].
      4. Enforce max_parts guard (bump up if needed; error if adapter limit conflicts).
    """
    if isinstance(chunk_size_spec, int) or (
        isinstance(chunk_size_spec, str) and chunk_size_spec.lower() != "auto"
    ):
        fixed = int(chunk_size_spec)
        if fixed <= 0:
            raise ValueError("chunk_size must be a positive integer or 'auto'")
        return fixed, "fixed"

    if min_chunk_bytes <= 0 or max_chunk_bytes < min_chunk_bytes:
        raise ValueError("Invalid min/max chunk size bounds")
    if max_parts <= 0:
        raise ValueError("max_parts must be a positive integer")

    effective_max = max_chunk_bytes
    if adapter_limit_bytes is not None:
        if adapter_limit_bytes <= 0:
            raise ValueError("adapter_limit_bytes must be a positive integer")
        effective_max = min(effective_max, adapter_limit_bytes)

    if effective_max < min_chunk_bytes:
        raise ValueError(
            f"ADAPTER_LIMIT_BELOW_MIN_CHUNK: effective_max={effective_max} min={min_chunk_bytes}"
        )

    target = min(default_chunk_bytes, effective_max)
    target = max(min_chunk_bytes, target)

    if full_size_bytes > 0:
        needed_for_max_parts = math.ceil(full_size_bytes / max_parts)
        if needed_for_max_parts > target:
            if needed_for_max_parts > effective_max:
                raise ValueError(
                    f"ADAPTER_LIMIT_CONFLICTS_WITH_MAX_PARTS: needed={needed_for_max_parts} "
                    f"effective_max={effective_max} max_parts={max_parts}"
                )
            target = needed_for_max_parts

    return target, "auto"


def _write_json_atomic(path: str, payload: Dict) -> None:
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".manifest_tmp_", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _load_manifest(manifest_path: str) -> Dict:
    with open(manifest_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    required_keys = [
        "schema_version",
        "archive_name",
        "full_size_bytes",
        "full_sha256",
        "chunk_size_bytes",
        "part_count",
        "parts",
    ]
    missing = [k for k in required_keys if k not in data]
    if missing:
        raise ValueError(f"Manifest missing required keys: {missing}")
    if data["schema_version"] not in ACCEPTED_MANIFEST_VERSIONS:
        raise ValueError(f"Unsupported manifest schema_version: {data['schema_version']}")
    if data["part_count"] != len(data["parts"]):
        raise ValueError(
            f"Manifest part_count ({data['part_count']}) != len(parts) ({len(data['parts'])})"
        )
    return data


def split_archive(
    input_path: str,
    out_dir: str,
    chunk_size: str | int = "auto",
    manifest_path: Optional[str] = None,
    adapter_limit_bytes: Optional[int] = None,
    min_chunk_bytes: int = DEFAULT_MIN_CHUNK_SIZE,
    max_chunk_bytes: int = DEFAULT_MAX_CHUNK_SIZE,
    max_parts: int = DEFAULT_MAX_PARTS,
) -> Dict:
    """Split input_path into fixed-size or auto-tuned chunks in out_dir and write a manifest."""
    if not os.path.isfile(input_path):
        raise FileNotFoundError(f"Input archive not found: {input_path}")

    os.makedirs(out_dir, exist_ok=True)
    archive_name = os.path.basename(input_path)
    full_size = os.path.getsize(input_path)
    _check_free_space(out_dir, full_size)

    resolved_chunk, chunk_mode = select_chunk_size(
        full_size_bytes=full_size,
        chunk_size_spec=chunk_size,
        adapter_limit_bytes=adapter_limit_bytes,
        min_chunk_bytes=min_chunk_bytes,
        max_chunk_bytes=max_chunk_bytes,
        max_parts=max_parts,
    )

    est_parts = max(1, (full_size + resolved_chunk - 1) // resolved_chunk)
    width = max(4, len(str(est_parts)))

    full_digest = hashlib.sha256()
    parts: List[Dict] = []
    index = 0
    bytes_written_total = 0

    with open(input_path, "rb") as src:
        while True:
            part_digest = hashlib.sha256()
            part_bytes = 0
            index += 1
            p_name = _part_name(archive_name, index, width=width)
            p_path = os.path.join(out_dir, p_name)

            read_limit = min(IO_BLOCK_SIZE, resolved_chunk)
            first_block = src.read(read_limit)
            if not first_block and index > 1:
                break

            fd, tmp_part = tempfile.mkstemp(prefix=".part_tmp_", dir=out_dir)
            try:
                with os.fdopen(fd, "wb") as dst:
                    block = first_block
                    while block:
                        dst.write(block)
                        part_digest.update(block)
                        full_digest.update(block)
                        part_bytes += len(block)
                        remaining = resolved_chunk - part_bytes
                        if remaining <= 0:
                            break
                        block = src.read(min(IO_BLOCK_SIZE, remaining))
                os.replace(tmp_part, p_path)
            except Exception:
                if os.path.exists(tmp_part):
                    os.remove(tmp_part)
                raise

            bytes_written_total += part_bytes
            parts.append(
                {
                    "index": index,
                    "filename": p_name,
                    "size_bytes": part_bytes,
                    "sha256": part_digest.hexdigest(),
                }
            )
            if part_bytes < resolved_chunk:
                break

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "archive_name": archive_name,
        "full_size_bytes": bytes_written_total,
        "full_sha256": full_digest.hexdigest(),
        "chunk_size_mode": chunk_mode,
        "chunk_size_bytes": resolved_chunk,
        "part_count": len(parts),
        "parts": parts,
    }

    if manifest_path is None:
        manifest_path = os.path.join(out_dir, f"{archive_name}{MANIFEST_SUFFIX}")
    _write_json_atomic(manifest_path, manifest)
    return {"manifest_path": manifest_path, "manifest": manifest}


def verify_parts(
    manifest_path: str,
    parts_dir: Optional[str] = None,
    archive_path: Optional[str] = None,
) -> Tuple[bool, List[str]]:
    """Verify every part in the manifest and optionally the assembled archive."""
    errors: List[str] = []
    manifest = _load_manifest(manifest_path)
    base_dir = parts_dir or os.path.dirname(os.path.abspath(manifest_path)) or "."

    size_sum = 0
    for part in manifest["parts"]:
        p_path = os.path.join(base_dir, part["filename"])
        if not os.path.isfile(p_path):
            errors.append(f"MISSING_PART: {part['filename']}")
            continue
        actual_sha, actual_size = _sha256_file(p_path)
        size_sum += actual_size
        if actual_size != part["size_bytes"]:
            errors.append(
                f"SIZE_MISMATCH: {part['filename']} expected={part['size_bytes']} actual={actual_size}"
            )
        if actual_sha != part["sha256"]:
            errors.append(
                f"PART_HASH_MISMATCH: {part['filename']} expected={part['sha256']} actual={actual_sha}"
            )

    if not errors and size_sum != manifest["full_size_bytes"]:
        errors.append(
            f"TOTAL_SIZE_MISMATCH: expected={manifest['full_size_bytes']} actual={size_sum}"
        )

    if archive_path is not None:
        if not os.path.isfile(archive_path):
            errors.append(f"MISSING_ARCHIVE: {archive_path}")
        else:
            arch_sha, arch_size = _sha256_file(archive_path)
            if arch_size != manifest["full_size_bytes"]:
                errors.append(
                    f"ARCHIVE_SIZE_MISMATCH: expected={manifest['full_size_bytes']} actual={arch_size}"
                )
            if arch_sha != manifest["full_sha256"]:
                errors.append(
                    f"ARCHIVE_HASH_MISMATCH: expected={manifest['full_sha256']} actual={arch_sha}"
                )

    return (len(errors) == 0, errors)


def join_parts(
    manifest_path: str,
    out_path: str,
    parts_dir: Optional[str] = None,
    min_free_bytes: int = 0,
) -> Dict:
    """Pre-flight disk check, verify all parts, stream-reassemble atomically, verify full SHA-256."""
    manifest = _load_manifest(manifest_path)
    base_dir = parts_dir or os.path.dirname(os.path.abspath(manifest_path)) or "."

    out_abs = os.path.abspath(out_path)
    out_parent = os.path.dirname(out_abs) or "."
    required_free = max(int(min_free_bytes), int(manifest["full_size_bytes"]))
    _check_free_space(out_parent, required_free)

    ok, errors = verify_parts(manifest_path, parts_dir=base_dir)
    if not ok:
        raise ValueError("Part verification failed: " + "; ".join(errors))

    fd, tmp_out = tempfile.mkstemp(prefix=".join_tmp_", dir=out_parent)
    full_digest = hashlib.sha256()
    total_written = 0
    try:
        with os.fdopen(fd, "wb") as dst:
            for part in sorted(manifest["parts"], key=lambda p: p["index"]):
                p_path = os.path.join(base_dir, part["filename"])
                with open(p_path, "rb") as src:
                    while True:
                        block = src.read(IO_BLOCK_SIZE)
                        if not block:
                            break
                        dst.write(block)
                        full_digest.update(block)
                        total_written += len(block)

        actual_full_sha = full_digest.hexdigest()
        if total_written != manifest["full_size_bytes"]:
            raise ValueError(
                f"FULL_SIZE_MISMATCH: expected={manifest['full_size_bytes']} actual={total_written}"
            )
        if actual_full_sha != manifest["full_sha256"]:
            raise ValueError(
                f"FULL_HASH_MISMATCH: expected={manifest['full_sha256']} actual={actual_full_sha}"
            )

        os.replace(tmp_out, out_abs)
    except Exception:
        if os.path.exists(tmp_out):
            os.remove(tmp_out)
        raise

    return {
        "output_path": out_abs,
        "full_size_bytes": total_written,
        "full_sha256": actual_full_sha,
        "part_count": manifest["part_count"],
    }


def _leftover_tmp_files(directory: str) -> List[str]:
    return [
        f
        for f in os.listdir(directory)
        if f.startswith(".join_tmp_") or f.startswith(".part_tmp_") or f.startswith(".manifest_tmp_")
    ]


def run_self_test() -> int:
    """Execute stdlib self-tests covering round-trip, tamper, missing, full-hash, disk pre-flight, and auto-tuning."""
    passed = 0
    total = 6

    with tempfile.TemporaryDirectory(prefix="archive_parts_test_") as work:
        src_path = os.path.join(work, "sample_bundle.zip")
        parts_dir = os.path.join(work, "parts")
        out_dir = os.path.join(work, "out")
        os.makedirs(out_dir, exist_ok=True)
        joined_path = os.path.join(out_dir, "sample_bundle.zip")

        payload = (b"PORTABLE-PY-TEST-DATA-" * 1500) + b"TAIL"
        with open(src_path, "wb") as fh:
            fh.write(payload)
        src_sha, src_size = _sha256_file(src_path)

        split_res = split_archive(src_path, parts_dir, chunk_size=8192)
        m_path = split_res["manifest_path"]
        ok, errs = verify_parts(m_path, parts_dir=parts_dir)
        join_res = join_parts(m_path, joined_path, parts_dir=parts_dir)
        joined_sha, joined_size = _sha256_file(joined_path)
        if (
            ok
            and not errs
            and split_res["manifest"]["part_count"] == 5
            and split_res["manifest"]["chunk_size_mode"] == "fixed"
            and joined_size == src_size
            and joined_sha == src_sha
            and join_res["full_sha256"] == src_sha
            and not _leftover_tmp_files(out_dir)
        ):
            passed += 1
            print(f"PASS [1/{total}] round_trip_split_verify_join (parts=5, size={src_size}, sha256={src_sha[:12]}...)")
        else:
            print(f"FAIL [1/{total}] round_trip_split_verify_join errs={errs}")

        tamper_out = os.path.join(work, "tamper_out")
        os.makedirs(tamper_out, exist_ok=True)
        tamper_target = os.path.join(tamper_out, "restored.zip")
        tampered_dir = os.path.join(work, "parts_tampered")
        os.makedirs(tampered_dir, exist_ok=True)
        for name in os.listdir(parts_dir):
            with open(os.path.join(parts_dir, name), "rb") as s, open(
                os.path.join(tampered_dir, name), "wb"
            ) as d:
                d.write(s.read())
        part2 = os.path.join(tampered_dir, "sample_bundle.zip.part0002")
        with open(part2, "r+b") as fh:
            b = fh.read(1)
            fh.seek(0)
            fh.write(bytes([b[0] ^ 0xFF]))
        t2_manifest = os.path.join(tampered_dir, "sample_bundle.zip.parts.json")
        v2_ok, v2_errs = verify_parts(t2_manifest, parts_dir=tampered_dir)
        j2_failed = False
        try:
            join_parts(t2_manifest, tamper_target, parts_dir=tampered_dir)
        except ValueError:
            j2_failed = True
        if (
            (not v2_ok)
            and any("PART_HASH_MISMATCH" in e for e in v2_errs)
            and j2_failed
            and (not os.path.exists(tamper_target))
            and (not _leftover_tmp_files(tamper_out))
        ):
            passed += 1
            print(f"PASS [2/{total}] tampered_part_rejected_and_rolled_back")
        else:
            print(f"FAIL [2/{total}] tampered_part_rejected_and_rolled_back")

        missing_out = os.path.join(work, "missing_out")
        os.makedirs(missing_out, exist_ok=True)
        missing_target = os.path.join(missing_out, "restored.zip")
        missing_dir = os.path.join(work, "parts_missing")
        os.makedirs(missing_dir, exist_ok=True)
        for name in os.listdir(parts_dir):
            with open(os.path.join(parts_dir, name), "rb") as s, open(
                os.path.join(missing_dir, name), "wb"
            ) as d:
                d.write(s.read())
        os.remove(os.path.join(missing_dir, "sample_bundle.zip.part0003"))
        t3_manifest = os.path.join(missing_dir, "sample_bundle.zip.parts.json")
        v3_ok, v3_errs = verify_parts(t3_manifest, parts_dir=missing_dir)
        j3_failed = False
        try:
            join_parts(t3_manifest, missing_target, parts_dir=missing_dir)
        except ValueError:
            j3_failed = True
        if (
            (not v3_ok)
            and any("MISSING_PART" in e for e in v3_errs)
            and j3_failed
            and (not os.path.exists(missing_target))
            and (not _leftover_tmp_files(missing_out))
        ):
            passed += 1
            print(f"PASS [3/{total}] missing_part_rejected_and_rolled_back")
        else:
            print(f"FAIL [3/{total}] missing_part_rejected_and_rolled_back")

        badfull_out = os.path.join(work, "badfull_out")
        os.makedirs(badfull_out, exist_ok=True)
        badfull_target = os.path.join(badfull_out, "restored.zip")
        bad_manifest_path = os.path.join(work, "bad_full.parts.json")
        bad_manifest = dict(split_res["manifest"])
        bad_manifest["full_sha256"] = "f" * 64
        _write_json_atomic(bad_manifest_path, bad_manifest)
        j4_failed = False
        j4_msg = ""
        try:
            join_parts(bad_manifest_path, badfull_target, parts_dir=parts_dir)
        except ValueError as exc:
            j4_failed = True
            j4_msg = str(exc)
        if (
            j4_failed
            and ("FULL_HASH_MISMATCH" in j4_msg)
            and (not os.path.exists(badfull_target))
            and (not _leftover_tmp_files(badfull_out))
        ):
            passed += 1
            print(f"PASS [4/{total}] full_hash_mismatch_rejected_and_rolled_back")
        else:
            print(f"FAIL [4/{total}] full_hash_mismatch_rejected_and_rolled_back msg={j4_msg}")

        disk_out = os.path.join(work, "disk_out")
        disk_target = os.path.join(disk_out, "restored.zip")
        j5_failed = False
        j5_msg = ""
        try:
            join_parts(m_path, disk_target, parts_dir=parts_dir, min_free_bytes=10 ** 18)
        except OSError as exc:
            j5_failed = True
            j5_msg = str(exc)
        if j5_failed and ("INSUFFICIENT_DISK_SPACE" in j5_msg) and (not os.path.exists(disk_target)):
            passed += 1
            print(f"PASS [5/{total}] insufficient_disk_preflight_aborted")
        else:
            print(f"FAIL [5/{total}] insufficient_disk_preflight_aborted msg={j5_msg}")

        # Test 6: Auto-tuning behavior (default 50 MiB, adapter cap, max_parts bump, conflict error)
        c_def, m_def = select_chunk_size(200 * 1024 * 1024, "auto")
        c_cap, m_cap = select_chunk_size(200 * 1024 * 1024, "auto", adapter_limit_bytes=20 * 1024 * 1024)
        c_bump, _ = select_chunk_size(500 * 1024 * 1024, "auto", max_parts=5)
        conflict_failed = False
        try:
            select_chunk_size(
                500 * 1024 * 1024,
                "auto",
                adapter_limit_bytes=20 * 1024 * 1024,
                max_parts=5,
            )
        except ValueError as exc:
            conflict_failed = "ADAPTER_LIMIT_CONFLICTS_WITH_MAX_PARTS" in str(exc)
        if (
            m_def == "auto"
            and c_def == DEFAULT_CHUNK_SIZE
            and m_cap == "auto"
            and c_cap == 20 * 1024 * 1024
            and c_bump == 100 * 1024 * 1024
            and conflict_failed
        ):
            passed += 1
            print(f"PASS [6/{total}] auto_tune_chunk_size_and_guards (def=50MiB, cap=20MiB, bump=100MiB)")
        else:
            print(f"FAIL [6/{total}] auto_tune_chunk_size_and_guards c_def={c_def} c_cap={c_cap} c_bump={c_bump} conflict={conflict_failed}")

    print(f"SELF-TEST SUMMARY: {passed}/{total} PASSED")
    return 0 if passed == total else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stdlib-only partitioned archive splitter, joiner, and SHA-256 verifier."
    )
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-tests and exit.")
    sub = parser.add_subparsers(dest="command")

    p_split = sub.add_parser("split", help="Split an archive into auto-tuned or fixed-size chunks + manifest.")
    p_split.add_argument("input_file", help="Path to source zip or tarball.")
    p_split.add_argument("--out-dir", required=True, help="Output directory for part files.")
    p_split.add_argument(
        "--chunk-size",
        default="auto",
        help="Chunk size in bytes or 'auto' (default: auto, falling back to 50 MiB).",
    )
    p_split.add_argument("--adapter-limit-bytes", type=int, default=None, help="Optional destination upload cap.")
    p_split.add_argument("--min-chunk-bytes", type=int, default=DEFAULT_MIN_CHUNK_SIZE, help="Auto-tune minimum floor.")
    p_split.add_argument("--max-chunk-bytes", type=int, default=DEFAULT_MAX_CHUNK_SIZE, help="Auto-tune maximum ceiling.")
    p_split.add_argument("--max-parts", type=int, default=DEFAULT_MAX_PARTS, help="Auto-tune max parts guard.")
    p_split.add_argument("--manifest", default=None, help="Optional explicit manifest output path.")

    p_join = sub.add_parser("join", help="Verify parts, reassemble atomically, verify full SHA-256.")
    p_join.add_argument("manifest_path", help="Path to .parts.json manifest.")
    p_join.add_argument("--out", required=True, help="Output path for reassembled archive.")
    p_join.add_argument("--parts-dir", default=None, help="Directory holding part files.")
    p_join.add_argument("--min-free-bytes", type=int, default=0, help="Optional minimum free disk bytes.")

    p_verify = sub.add_parser("verify", help="Verify part files (and optional full archive).")
    p_verify.add_argument("manifest_path", help="Path to .parts.json manifest.")
    p_verify.add_argument("--parts-dir", default=None, help="Directory holding part files.")
    p_verify.add_argument("--archive", default=None, help="Optional reassembled archive to verify.")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.self_test:
        return run_self_test()

    if args.command == "split":
        res = split_archive(
            args.input_file,
            args.out_dir,
            chunk_size=args.chunk_size,
            manifest_path=args.manifest,
            adapter_limit_bytes=args.adapter_limit_bytes,
            min_chunk_bytes=args.min_chunk_bytes,
            max_chunk_bytes=args.max_chunk_bytes,
            max_parts=args.max_parts,
        )
        print(
            json.dumps(
                {
                    "status": "ok",
                    "manifest_path": res["manifest_path"],
                    "chunk_size_mode": res["manifest"]["chunk_size_mode"],
                    "chunk_size_bytes": res["manifest"]["chunk_size_bytes"],
                    "part_count": res["manifest"]["part_count"],
                    "full_size_bytes": res["manifest"]["full_size_bytes"],
                    "full_sha256": res["manifest"]["full_sha256"],
                }
            )
        )
        return 0

    if args.command == "join":
        res = join_parts(
            args.manifest_path,
            args.out,
            parts_dir=args.parts_dir,
            min_free_bytes=args.min_free_bytes,
        )
        print(json.dumps({"status": "ok", **res}))
        return 0

    if args.command == "verify":
        ok, errs = verify_parts(
            args.manifest_path,
            parts_dir=args.parts_dir,
            archive_path=args.archive,
        )
        print(json.dumps({"status": "ok" if ok else "failed", "errors": errs}))
        return 0 if ok else 1

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
