# Verification Report

Snapshot under test: `20261226T2041Z-r1`, bundle `portable-py312-core`, schema 1.3.0, platform linux-x86_64 unless stated. Every check below was run; a check that was not run is recorded as not run.

## Artifact freeze

`scripts/build_snapshot.py` downloaded the pinned upstream artifacts and hashed the actual bytes. The runtime hashes match upstream's published `.sha256` files exactly.

- cpython 3.12.8+20250106 linux-x86_64 install_only tar.gz: `c8032747c8e44ce0164236fa70a6b767a43ef778dc51b99bd18f25984f8cba3b`
- cpython 3.12.8+20250106 windows-x86_64 install_only tar.gz: `088964802ba013b6e4d727a0841b0c8328108e629d52b2f5a6ba8813074d3694`
- uv 0.5.20 linux-x86_64 binary: `ae859d6c2102b58381e9d508fc754ad5483c994aa1060da3fe8e29f4f9c70541`
- uv 0.5.20 windows-x86_64 binary: `2611da31769379c52994597ede4830883275e8d558e06c08444b91345d48742d`
- wheelhouse zip (packaging 24.2, pip 24.3.1): `b73a84bbf12ec2f7740ca4889e4e616ec9ab868e55ba8b6b02e829b36004d187`

The release config validates against the schema with zero errors and contains zero placeholder hashes. Artifacts are partitioned at 8 MiB (runtime linux: 8 parts, runtime windows: 5 parts, wheelhouse: 1 part).

## Published bucket

`scripts/publish_bucket.py` published the snapshot to the public bucket `DerivedFunction1/portable-python` under `core/linux-x86_64/py312`, snapshot directory first and `current.json` last, plus `consumer/runner.py` and `consumer/CONSUMER-SPEC.md` at the bucket root. Bucket state after publish: 25 files, 195,700,234 bytes, public.

## Proof runs

- Unit suites: 35 tests pass (`python3 -m unittest discover -s tests`), covering the config validator, adapters and safe extraction, the install engine, and the bootstrap lifecycle. `archive_parts.py --self-test` passes 6/6.
- Bootstrap install (producer path): `bootstrap.py` installed the snapshot into a fresh root; the launcher runs Python 3.12.8 with packaging 24.2 importable. Runner used: uv.
- Consumer install from a local directory: `consumer/runner.py install --source-dir` into a fresh root; smoke import packaging 24.2 passes; launcher works.
- Consumer install from the public bucket, anonymous (no token in the environment): `consumer/runner.py install --bucket hf://buckets/DerivedFunction1/portable-python/core/linux-x86_64/py312` into a fresh root; smoke import packaging 24.2 passes; the installed interpreter reports Python 3.12.8.
- Consumer install with `--use-pip-fallback` from a local directory: passes, runner recorded as pip-fallback, smoke import packaging 24.2 passes.
- Tamper test: one byte appended to a runtime part in a copied prefix; the consumer runner rejected the install at part verification and created no instance.
- Unpack: `consumer/runner.py unpack` on the wheelhouse cache directory joined the partitioned zip and extracted both wheels.

## Deviations from the spec text, found by implementation

- The pinned 20250106 Windows runtime asset is a `.tar.gz`, not the `.zip` the starter example anticipated. The release config corrects that adapter to `local_tarball` in place; the starter example is unchanged.
- EC-02 (case-folded duplicate members) as written would reject the genuine upstream CPython tarball, which legitimately carries case-differing terminfo members (2621a and 2621A). The check now applies only when the target filesystem is case-insensitive.
- Archive link safety is judged by the resolved target: a relative symlink whose target stays inside the extraction root (the upstream terminfo shape) is accepted; a link resolving outside is rejected.
- uv's pip interface has no `--frozen` flag. Frozen semantics are carried by the exact-pinned, hash-checked lockfile used with `--offline --require-hashes`.
- The parts manifest schema version is settled at 1.0.0 in `archive_parts.py`; manifests written as 1.2.0 remain readable.

## No-Python bootstrap

- `consumer/bootstrap.sh` installed the snapshot from the public bucket in a clean environment (`env -i`, no token), using only bash, curl, tar, and sha256sum: it read `runtime_manifest` from `current.json`, verified every part hash, joined and verified the full archive hash, extracted the runtime, and handed off to the extracted Python for `runner.py finalize`. Smoke import packaging 24.2 passes; the launcher reports Python 3.12.8. The script's only reference to Python is locating the extracted binary.
- `consumer/bootstrap.ps1` carries the same two phases for Windows PowerShell with curl.exe, tar.exe, and Get-FileHash. Not run: no Windows machine is available in this environment.

## Target-machine starting points

- Local files only: `bootstrap.sh --source-dir` installed from a copied prefix directory in a clean environment with no token; every fetch is a local copy. Smoke import packaging 24.2 passes, Python 3.12.8.
- Bucket only: the consumer files (`bootstrap.sh`, `bootstrap.ps1`, `runner.py`, this spec) are served from the bucket root, so a machine with nothing but network access downloads two files and runs the bootstrap. The anonymous bucket install above is the proof.
- A Windows prefix now stands in the bucket at `core/windows-x86_64/py312` with its own pointer naming the Windows runtime manifest; its snapshot files are the same frozen artifacts (bundle, Windows runtime parts, uv.exe, wheelhouse, Windows lockfile).

## Windows end-to-end run

Run on a real Windows 11 machine (PowerShell 5.1 terminal inside Antigravity IDE) with no Windows Python: `where.exe python` resolves only to the Microsoft Store stub under WindowsApps, and `py` is not recognized. `bootstrap.ps1` installed from the bucket's `core/windows-x86_64/py312` prefix into `%LOCALAPPDATA%\portable-python-test` as the user's own account, no administrator prompt: snapshot active, runner uv, smoke import packaging 24.2. The installed `bin/run.ps1` launcher then printed Python 3.12.8 (MSC v.1942 64 bit) and packaging 24.2. The full run is recorded in a PowerShell transcript from the machine.

## Starter bundle

Snapshot `20261227T0543Z-r1` of bundle `portable-py312-starter` stands in its own public bucket under both platform prefixes. The package set is numpy, pandas, pyarrow, duckdb, playwright, requests, pytest, pytest-xdist, pytest-timeout, and ruff; both platforms resolve the same versions (numpy 2.5.5, pandas 3.1.2, pyarrow 27.0.0, duckdb 2.0.1, requests 2.34.2, playwright 1.66.1, pytest 9.2.0, ruff 0.17.8).

- Linux: anonymous install (no token) through `consumer/bootstrap.sh` from the bucket; every listed package imports at the resolved version, duckdb answers a query, and pytest and ruff report their versions through the launcher.
- Windows: `bootstrap.ps1` installed the same snapshot on a real Windows 11 machine with no Windows Python, into a fresh root, runner uv, smoke import duckdb 2.0.1; the launcher then printed the same import set at the same versions, the duckdb query answer, pytest 9.2.0, and ruff 0.17.8. The run is recorded in a PowerShell transcript on the machine.
- Build defect found by the first starter build and cured: resolving the wheel sets with `pip download --platform` evaluated dependency markers against the build host and rejected abi3 wheels, so the Windows set silently lost its Windows-only dependencies (colorama, required by pytest) and resolved different versions than the Linux set. The build now compiles both platforms' lockfiles with `uv pip compile` against explicit target platforms (linux `x86_64-manylinux_2_28`, windows `x86_64-pc-windows-msvc`) and fetches the exact compiled pins, accepting the `cp312` and `abi3` ABIs and the manylinux ladder up to 2_28. The Linux wheels in current snapshots therefore require glibc 2.28 or newer.

## Not run

- Linux aarch64 and Windows arm64 targets: not built; the schema and config carry the platform enum, and the build script pins x86_64 artifacts only.
- The Git Bash variant of the Windows test (Variant B in `docs/WINDOWS-TEST.md`): the PowerShell variant stands as the Windows proof.
