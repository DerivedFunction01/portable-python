# Intake Review

## Verified

- The Drive folder `.gemini/portable-python/` holds exactly the four current files: the spec document, `bundle.schema.json`, `bundle.example.json`, and `archive_parts.py`, plus an empty `tasks/` recovery subfolder.
- Eight superseded files stand in the `.gemini/trash/` folder: bundle schema v1.0.0, v1.1.0, and v1.2.0; bundle example v1.0.0, v1.1.0, and v1.2.0; archive_parts v1.0.0 and v1.1.0. No v1.3.0 predecessor remains in the live folder.
- `bundle.example.json` validates against `bundle.schema.json` (draft 2020-12) with zero errors. Every adapter cross-reference resolves: runtime targets, uv targets, the pip fallback wheel adapter, install routes, and the lifecycle mirror priority list.
- `archive_parts.py` compiles and its self-test passes 6/6, including the auto-tune test (50 MiB default, 20 MiB adapter cap, 100 MiB bump for the parts guard) and the insufficient-disk pre-flight test.
- Schema, example, and spec agree on the v1.3.0 additions: `partition_policy.chunk_size_mode` defaulting to auto with a 50 MiB default chunk, and the full `install_policy` block (instance root pattern, side-by-side conflict handling, stale lock TTL, layered overrides, uninstall behavior).

## Discrepancies

- Manifest version skew: `archive_parts.py` writes manifests with `SCHEMA_VERSION = "1.2.0"` in its code, while the bundle schema const is 1.3.0 and the spec's partitioned-archive section describes the manifest schema_version as 1.0.0. Three values stand for one field. The bundle schema does not govern the parts manifest, so a manifest schema of its own, stated in one place, is the cure.
- Stale version references in the spec prose: the Rulings section calls bundle.schema.json "v1.0.0" and the Architecture section resolves constants to "schema_version 1.0.0", beside the 1.3.0 header. Superseded text kept beside its replacement.
- Stale self-test counts in the spec prose: the header states 6/6, the pillar table states 4/4 for integrity, EC-09 states 5/5 in one clause and 6/6 in its verification hook, and the Critical Files list states 4/4. The tool itself reports 6/6.
- The pillar breadth audit table carries no grades in any row, and EC / pillar evidence lines cite the superseded counts above.
- The spec header names `tasks/` as a recovery subfolder; it is empty, so no task bundles are recoverable from it.

## Open items carried by the spec

- All seven hash fields in `bundle.example.json` are zero placeholders. The spec records this as pillar P-LOCK-01 pending the Step 5 real artifact freeze; no hash in the starter config is yet verified against a real artifact.
- Safe archive extraction (P-SEC-01), the unpacker guard, and Steps 1 to 5 are unimplemented; the repo currently holds the spec, the schema, the starter config, and the partition tool only.
- Open questions the spec answers by recommendation: pin Python 3.12.8 first, keep the 50 MiB default chunk (now self-tuned), and keep JSON as the canonical config with optional read-only TOML loading in Step 1.
