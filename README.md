# Portable Python

A reproducible, user-level, offline-first Portable Python distribution system for Linux and Windows. It pairs pinned python-build-standalone runtimes with a static single-binary uv installer, a bundled pip wheel fallback, a pre-filled wheelhouse and uv cache, and hash-pinned per-platform lockfiles. Every source and destination is a pluggable declarative adapter in a typed bundle configuration, so adding a bucket, archive, destination, or package set is a config edit with no core bootstrap changes.

## Contents

- `bundle.schema.json` is the typed single source of truth: schema_version 1.3.0, covering adapters, runtime and uv targets, cache and network policy, lockfiles, bucket snapshot lifecycle, local instance lifecycle, and the partition policy with self-tuned chunk sizing.
- `bundle.example.json` is the starter configuration. It validates against the schema with zero errors; its hash fields are zero placeholders pending the real artifact freeze.
- `archive_parts.py` is the stdlib-only partitioned-archive tool: split, join, and verify with atomic promotion, rollback on mismatch, disk pre-flight, and self-tuned chunk sizing. Its self-test passes 6/6.
- `docs/PORTABLE-PYTHON-SPEC.md` is the architecture and implementation plan of record.
- `docs/REVIEW.md` is the intake review: verified claims, discrepancies found, and open items.
- `docs/SKILLS.md` indexes the registered skills derived from the spec.
- `tests/test_bundle_example.py` holds the stdlib-only structural checks for the starter bundle.

## Implementation steps

1. Schema validator and core config loader.
2. Pluggable source and destination adapter registry.
3. Offline cache, wheelhouse, and hash-pinned lockfile engine.
4. User-level bootstrap entrypoint and platform wrappers.
5. Cross-platform offline verification matrix and real artifact freeze.

Steps 2 to 4 run as parallel lanes once Step 1 lands; Step 5 consumes their outputs. Each step is carried by its registered skill, indexed in `docs/SKILLS.md`.

## Verify

```sh
python3 archive_parts.py --self-test
python3 -m unittest discover -s tests
```
