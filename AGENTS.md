# Agent entry point

Read in order: `README.md`, `docs/PORTABLE-PYTHON-SPEC.md`,
`consumer/CONSUMER-SPEC.md`, then `bundle.schema.json` with the
bundle examples for configuration work. Adopted plans stand under
`.plans/`; the verification record is `docs/VERIFICATION_REPORT.md`.

This file is the repo's one instruction source. Any other
harness's file is a thin pointer to this file, never a copy of
its content.

Hard rules:

- Gate before landing: `python3 check.py` green (ruff, the spec
  scanners under `tools/gate/`, and the test suite). `check.py`
  accepts `--workers N` to bound the parallel scanner legs, and
  resolves explicit test targets from the tree on disk: a
  directory resolves to the full suite, a test file or bare test
  name resolves to its module.
- Venue form: `init_venv.py` builds `.venv` (uv resolved by path,
  ruff installed into it) and the gate runs under that venv on a
  venue. The suite passes in a pip-less venv: the pip fallback is
  exercised through a fake pip module surface, and the real-pip
  install test is guarded by a pip-availability probe.
- Consumer contract: `consumer/runner.py` is a single file on the
  standard library alone. `consumer/bootstrap.sh` and
  `consumer/bootstrap.ps1` start on a machine with no Python,
  using only operating-system tools, and hand off to the
  extracted runtime. Installers never mutate the user PATH;
  instances are reached through the launchers under each
  instance's `bin/` directory.
- Integrity: installs run offline against hash-pinned lockfiles;
  the lockfile is the hash authority. Archive extraction follows
  the link and case rules in `core/`. Runtime state lives under
  `var/` and build output under `build/`; neither is tracked.
- Proof scope: one end-to-end install per claim, never per
  bundle; the cheapest bundle that exercises a code path carries
  its proof. Paths the unit suite carries are re-proven end to
  end only when their own code changes. Variants are measured,
  not installed.
- Publishing runs through `scripts/build_snapshot.py` and
  `scripts/publish_bucket.py` only. The consumer files stand at
  each bucket's `consumer/` prefix so a target machine can start
  from the bucket alone.
