# Starter bundle example

A second bundle built with the same machinery as the core demo, carrying the packages the owner reaches for in most repositories, published to its own bucket so it versions independently.

- Bundle id: `portable-py312-starter`
- Bucket: `DerivedFunction1/portable-python-starter` (public), prefixes `core/linux-x86_64/py312` and `core/windows-x86_64/py312`
- Packages: numpy, pandas, pyarrow, duckdb, playwright, requests, pytest, pytest-xdist, pytest-timeout, ruff. Versions resolve at build time and freeze into the per-platform hashed lockfiles; the two platform wheel sets are downloaded separately and unioned into one wheelhouse, so each platform's lockfile names only its own wheels.
- Census basis: pytest, pytest-xdist, pytest-timeout, ruff, and duckdb are the packages declared across the owner's main repositories; playwright, pyarrow, and numpy are named by the owner; pandas and requests complete the usual working set.

## Install

Identical to the core bundle, with the starter bucket prefix:

```sh
curl -fsSLO https://huggingface.co/buckets/DerivedFunction1/portable-python-starter/resolve/consumer/bootstrap.sh
curl -fsSLO https://huggingface.co/buckets/DerivedFunction1/portable-python-starter/resolve/consumer/runner.py
sh bootstrap.sh --bucket hf://buckets/DerivedFunction1/portable-python-starter/core/linux-x86_64/py312 --root ~/portable-python --smoke-import duckdb
~/portable-python/bin/run.sh -c "import duckdb, pyarrow, numpy, pandas; print(duckdb.__version__)"
```

On Windows, use `bootstrap.ps1` with the `core/windows-x86_64/py312` prefix, as in `docs/WINDOWS-TEST.md`.

## Playwright browsers

The bundle freezes the playwright package and its driver. Browser binaries are not frozen into the bundle; fetch them once, with the bundle's own Python, on first use:

```sh
~/portable-python/bin/run.sh -m playwright install chromium
```

That download is a per-machine cache under the user profile, outside the bundle's hash-verified tree.

## Rebuild

```sh
python3 scripts/build_snapshot.py --out build/starter/core/linux-x86_64/py312 \
  --work build/starter-work --bundle-id portable-py312-starter \
  --packages numpy --packages pandas --packages pyarrow --packages duckdb \
  --packages playwright --packages requests --packages pytest \
  --packages pytest-xdist --packages pytest-timeout --packages ruff
python3 scripts/publish_bucket.py --prefix-dir build/starter/core/linux-x86_64/py312 \
  --bucket DerivedFunction1/portable-python-starter --prefix core/linux-x86_64/py312 \
  --token-file ~/workspace/.keys/hf-filing-catalog.token
```
