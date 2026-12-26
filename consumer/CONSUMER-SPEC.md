# Consumer Spec

What a consumer needs to install a Portable Python bundle on a target computer: this spec and one script, `runner.py`. The runner is a single standard-library-only Python 3 file (any Python 3.8 or newer already on the machine, or any other Portable Python instance). No other files, packages, or administrator rights are required.

## Sources

The runner installs from exactly two source kinds.

- A public Hugging Face bucket: `--bucket hf://buckets/<namespace>/<bucket>/<profile>/<os>-<arch>/py<major><minor>`. Reads are anonymous for public buckets; when `HF_TOKEN` is set in the environment it is sent as a bearer token, which also covers private buckets the token may read.
- A local directory: `--source-dir <dir>`, where the directory is either a downloaded copy of the bucket prefix below, or any directory of tarballs and zips for the `unpack` command.

## Published layout

Under the source prefix:

- `current.json` is the only mutable file. It names `snapshot_id`, `bundle_id`, and `platform`.
- `<snapshot_id>/` is immutable once published and holds `bundle.json` (the release config with real SHA-256 hashes), the runtime archive, the uv binary, the wheelhouse zip, and the per-platform lockfile. Large artifacts are partitioned: `<name>.part0001` and onward, with a `<name>.parts.json` manifest carrying part and full SHA-256 hashes.

## Install contract

`runner.py install` performs, in order:

1. Read `current.json`, then the snapshot's `bundle.json`; refuse if their snapshot ids disagree.
2. Pre-flight free disk against the archive sizes.
3. Fetch each artifact. A partitioned artifact is joined only after every part passes its size and SHA-256 check; the joined file must match the manifest's full SHA-256, and runtime, uv, and lockfile bytes must match the hashes in `bundle.json`.
4. Extract archives under the safe-extraction rules: no absolute member paths, no parent traversal, no escaping links, no case-folded duplicate member paths.
5. Install the locked packages offline from the wheelhouse, uv first (`--offline --frozen --require-hashes`), or the pip fallback (`--no-index --find-links --require-hashes`) with `--use-pip-fallback`.
6. Run the smoke check (interpreter version, plus `--smoke-import <package>` when given). Only on success, promote the staged instance into `<root>/instances/<bundle_id>/<snapshot_id>/`, flip the `current` pointer, write `.install-state.json`, and write the `bin/run.sh` launcher.
7. On any failure, remove staging and leave the previously active instance and pointer untouched.

Nothing is written outside `<root>`. Global PATH is never modified.

## Commands

```sh
python3 runner.py install --bucket hf://buckets/<ns>/<bucket>/core/linux-x86_64/py312 --root ~/.local/portable-python --smoke-import packaging
python3 runner.py install --source-dir ./py312 --root ~/.local/portable-python --smoke-import packaging
python3 runner.py unpack --source-dir ./downloads --out ./unpacked
python3 runner.py status --root ~/.local/portable-python
~/.local/portable-python/bin/run.sh -c "import packaging; print(packaging.__version__)"
```

`unpack` is the directory form: it joins every partitioned archive in the directory and safely extracts every tarball and zip it finds, for consumers who only need the artifacts, not an installed instance.
