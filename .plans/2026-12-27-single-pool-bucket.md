# Single pool bucket for all bundles

Status: draft
Executor: unclaimed

## Objective

Replace the one-bucket-per-bundle layout with one bucket that hosts a shared pool of artifacts plus small per-bundle manifests. Runtime archives, uv binaries, and wheels are stored once each, keyed by their version-qualified names; a bundle is a manifest and a pair of lockfiles that reference pool objects, so bundles that differ by a few packages, a package version, or a variant (torch CPU vs CUDA) share everything else. The work ends when the starter bundle installs anonymously from the single pool bucket on Linux and the core bundle on Windows (one end-to-end install per platform, each exercising the full pool path), a version-variant measurement shows the pool growing only by the differing wheels, and the ML bundle (torch CPU + transformers) is published pool-native.

## Rulings

- Feasibility rests on per-file bucket access, already proven in this repo: the resolve endpoint serves individual files, the tree API lists them, and server-side `buckets cp` moves them. No bucket feature beyond those is required.
- The schema change is additive: bundle schema `1.4.0` adds pool references; readers keep accepting `1.3.0` snapshot bundles, and the two existing buckets stay live until the pool proofs pass.
- Pool layout: `pool/runtimes/<archive filename>` and `pool/uv/<platform>/<binary>` for the shared platform artifacts, each partitioned with its own `.parts.json` when large; `pool/wheels/<wheel filename>` for wheels, partitioned the same way when a single wheel exceeds the part size (torch, pyarrow class). Wheel filenames already encode name, version, and tags, so versions and variants coexist as distinct pool objects with no extra keying.
- A bundle in pool mode is `bundles/<bundle_id>/current.json` plus `bundles/<bundle_id>/<snapshot_id>/bundle.json` and its two lockfiles. The pointer names the pool path of the runtime parts manifest, so the shell bootstraps need no snapshot directory at all.
- The flag is on the source, as proposed: the `hf_bucket` adapter gains `options.pool`, and the consumer runner and bootstraps gain the matching pool resolution, where artifact paths in a `1.4.0` manifest resolve from the bucket root instead of a snapshot directory. Directory sources mirror the same layout, so `--source-dir` proofs keep working.
- The wheelhouse zip is retired for pool bundles: the installer fetches the individual wheels the bundle's lockfile pins, into a local find-links directory, and installs offline from it. The lockfile remains the hash authority; the manifest's per-platform wheel list names the pool paths to fetch.
- Variants are bundle manifests over one pool, never separate pools: torch CPU and torch CUDA are two bundle ids selecting different pool objects; two bundles pinning different numpy versions reference both numpy wheels, each stored once.
- Proof scope: one end-to-end install per claim, never per bundle. A claim is a code path (pool pointer resolution, per-wheel fetch, a platform bootstrap), and the cheapest bundle that exercises it carries its proof: the starter on Linux (largest wheel set through the fetch loop), the core on Windows (same bootstrap and runner path at a third of the transfer). Paths the unit suite already carries (local-directory source, pip fallback, hash rejection, unpack) are not re-proven end to end per bundle; they re-prove only when their own code changes. A variant is measured (bucket size before and after), not installed.
- Parallelization: step 1 lands the `1.4.0` schema contract alone. Steps 2, 3, and 4 then run as parallel lanes over that contract (adapter and consumer source, installer fetch, build and publish), each in its own files. Step 5 consumes step 4's publisher output (the pool bucket contents). Step 6 consumes the installed instances steps 2 and 3 produce against step 5's bucket. Step 7 consumes step 5's bucket and step 4's build flow. Serial exceptions: none beyond those artifact flows; no step waits on another step's verdict.
- Invalidation risk: steps 6 and 7 are exposed to the in-flight per-bundle starter rebuild (uv-compiled locks, manylinux_2_28 floor). If that flow proves defective, the pool build inherits the defect; the priced re-run is one starter rebuild under the pool flow, not a redesign.
- Estimates follow the spec's supervision-rules Estimates passage; proof steps are priced in its long-duration classes because their wall clock is set by artifact transfer sizes on two machines, not by code volume.

## Steps

### Step 1 — Schema 1.4.0: pool references

Add the pool form to the release config: a `1.4.0` bundle manifest whose artifact entries may carry pool paths (`pool/...`) instead of snapshot-relative paths, a per-platform wheel list naming pool paths, and a `current.json` form whose runtime manifest pointer is a pool path. Extend `core/config_loader.py` validation to accept and check the pool form (referenced pool objects carry their own integrity entries; lockfile validation is unchanged), and add a worked `1.4.0` example config beside the existing example. Existing `1.3.0` validation behavior is unchanged.

<!-- wb-step
step=1
todos=pool-schema
requires=
est=20m
serial=core/config_loader.py — the schema contract every later lane consumes is defined in this one module and its example
-->
files: `core/config_loader.py`, `examples/` (new pool example), `tests/`
verify: `python3 -m unittest discover -s tests` scoped by the change-aware gate to the config tests, including new cases for pool-path validation and a rejected dangling pool reference
done when: a `1.4.0` pool manifest validates, a `1.3.0` manifest still validates, and a manifest referencing a pool object with no integrity entry is refused
est: 20m

### Step 2 — Pool flag on the HF adapter and the consumer sources

Core side: `HfBucketAdapter` in `core/adapters/remote_fetch.py` honors `options.pool`, resolving manifest paths from the bucket root. Consumer side: `HfBucketSource` and `DirectorySource` in `consumer/runner.py` resolve pool paths the same way, and `consumer/bootstrap.sh` / `consumer/bootstrap.ps1` accept the pool pointer form of `current.json` (the runtime parts manifest path is used verbatim against the bucket root). The non-pool path resolution is byte-for-byte the current behavior.

<!-- wb-step
step=2
todos=pool-source-flag
requires=pool-schema
est=30m
fanout=core adapter lane | consumer runner lane | bootstrap scripts lane, over the landed 1.4.0 schema
-->
files: `core/adapters/remote_fetch.py`, `consumer/runner.py`, `consumer/bootstrap.sh`, `consumer/bootstrap.ps1`, `tests/`
verify: unit tests for pool and non-pool resolution on both sources, plus the existing suite scoped by the change-aware gate
done when: a pool-mode fetch of a runtime parts manifest and one wheel succeeds against a local directory mirror of the pool layout, and non-pool installs behave as before
est: 30m

### Step 3 — Installer fetches per-lock wheels from the pool

In `consumer/runner.py` (and `core/install_engine.py` where the engine shares the path), a pool bundle installs without a wheelhouse: read the platform lockfile, fetch each listed wheel from the pool into a staging find-links directory (partitioned wheels are joined and hash-checked per part, as artifacts are today), then run the existing uv install, or pip fallback, offline against that directory with `--require-hashes`. Wheelhouse bundles keep the current path.

<!-- wb-step
step=3
todos=pool-install-fetch
requires=pool-schema
est=30m
fanout=runner install lane | engine parity lane, over the landed 1.4.0 schema
-->
files: `consumer/runner.py`, `core/install_engine.py`, `tests/`
verify: unit tests with a fixture pool directory: a two-wheel bundle installs, a corrupted wheel part is refused before install, and the pip fallback installs the same fixture
done when: a fixture pool bundle installs end to end from a directory source with no wheelhouse present
est: 30m

### Step 4 — Build and publish target the pool

`scripts/build_snapshot.py` gains a pool mode: resolve per-platform locks as it now does, download wheels into a shared pool staging directory (skipping files already staged with a matching hash), partition oversized pool objects, and emit the bundle manifest and pointer under `bundles/<bundle_id>/` instead of a snapshot tree. `scripts/publish_bucket.py` gains the pool publish: list the bucket's pool once, upload only pool objects the bucket lacks, then upload the bundle manifest and flip its pointer. The per-bundle mode stays for the existing buckets.

<!-- wb-step
step=4
todos=pool-build-publish
requires=pool-schema
est=40m
fanout=build lane (build_snapshot.py) | publish lane (publish_bucket.py), over the landed 1.4.0 schema
-->
files: `scripts/build_snapshot.py`, `scripts/publish_bucket.py`, `tests/`
verify: a dry local build of the starter package set in pool mode produces a pool staging tree whose object set matches the current snapshot's artifact set, and a second build of a one-package-different bundle adds only that package's wheels to the staging tree
done when: pool staging for two overlapping bundles shares the runtime, uv, and common wheels exactly once on disk
est: 40m

### Step 5 — One pool bucket; core and starter republished as pool bundles

Create the pool bucket, publish the shared platform artifacts and both bundles' wheels through step 4's publisher, and publish the consumer files at the bucket root. Record the layout in `consumer/CONSUMER-SPEC.md` (pool layout section beside the snapshot layout) and the two example READMEs. The existing per-bundle buckets are untouched by this step.

<!-- wb-step
step=5
todos=pool-bucket-publish
requires=pool-build-publish
est=30m
serial=scripts/publish_bucket.py — one publisher process owns the bucket's pool listing and uploads for this step
-->
files: `consumer/CONSUMER-SPEC.md`, `examples/starter/README.md`, `docs/VERIFICATION_REPORT.md`
verify: bucket tree listing shows each runtime, uv binary, and shared wheel exactly once across both bundles; both bundles' pointers resolve
done when: the pool bucket holds both bundles with no duplicated runtime or uv object
est: 30m

### Step 6 — Proofs from the single bucket

Two end-to-end installs, one per platform claim. Linux: anonymous install (no token) of the starter pool bundle through `consumer/runner.py`, with the starter smoke set (numpy, pandas, pyarrow, duckdb, playwright, requests imports; pytest and ruff versions); the starter carries the Linux proof because its wheel set is the largest through the per-wheel fetch loop. Windows: install of the core pool bundle on the owner's PC through `bootstrap.ps1` from the pool bucket, with the core smoke (Python version, packaging import); the core carries the Windows proof because the bootstrap and runner path is identical and its transfer is a third of the starter's. The second bundle on each platform is verified without a transfer: its pointer resolves and its manifest and lockfiles validate against the pool listing from step 5. A variant measurement: publish a test bundle identical to starter except one package version, and measure the bucket size delta from bucket info before and after, which must equal only the differing wheels; the variant is not installed. Record the two installs and the measurement in `docs/VERIFICATION_REPORT.md`; retire the two per-bundle buckets only after these pass, as a separate owner-visible act.

<!-- wb-step
step=6
todos=pool-proofs
requires=pool-source-flag|pool-install-fetch|pool-bucket-publish
est=40m
fanout=Linux starter install lane | Windows core install lane | variant-delta measurement lane
exposed=4
-->
files: `docs/VERIFICATION_REPORT.md`
verify: the two proof runs themselves; the variant delta is measured from bucket info before and after, not estimated
done when: the starter installs from the one bucket on Linux with the full smoke set green, the core installs from the one bucket on Windows, and the variant publish grows the bucket only by its differing wheels
est: 40m, long-duration class: two installs whose wall clock is set by artifact transfer, one per platform

### Step 7 — ML bundle, pool-native

Extend the build's compile step with a per-bundle extra index so the torch family resolves from the pytorch CPU index while transformers and the rest resolve from PyPI, then build and publish `portable-py312-ml` (torch, torchvision, torchaudio, transformers and their dependencies) as a pool bundle, and prove a Linux anonymous install importing torch and transformers with a CPU tensor operation. The CUDA variant is a later bundle over the same pool, not part of this step.

<!-- wb-step
step=7
todos=pool-ml-bundle
requires=pool-bucket-publish
est=60m
serial=scripts/build_snapshot.py — the extra-index resolution changes the one compile path every bundle build shares
-->
files: `scripts/build_snapshot.py`, `examples/ml/README.md`, `docs/VERIFICATION_REPORT.md`
verify: the Linux install proof in this step; torch reports CPU-only availability and transformers imports at the locked versions
done when: the ML bundle installs from the pool bucket and its smoke check passes
est: 60m, long-duration class: torch-family transfer dominates the build and the proof install

## Open questions

- [ ] Name of the single pool bucket
  Recommendation: a new bucket, `portable-python-pool`, leaving the two existing buckets untouched until step 6's proofs pass
  <!-- wb-question
  id=pool-bucket-name
  type=choice
  options=portable-python-pool | portable-python-cache | reuse portable-python
  recommended=portable-python-pool
  answer=
  -->
- [ ] First ML bundle variant scope
  Recommendation: CPU only first; the CUDA variant follows as a second bundle over the same pool when wanted
  <!-- wb-question
  id=ml-variant-scope
  type=choice
  options=cpu only first | cpu and cuda now
  recommended=cpu only first
  answer=
  -->
- [ ] The two per-bundle buckets after the pool proofs pass
  Recommendation: retire them in the same closeout that records the proofs, keeping the pool bucket as the only published source
  <!-- wb-question
  id=old-buckets-after-proofs
  type=choice
  options=retire after proofs | keep as mirrors
  recommended=retire after proofs
  answer=
  -->
- [ ] Hugging Face bucket file-count and total-size quotas for a growing shared pool are unverified; the implementer confirms them against the bucket's own reported usage before step 5 publishes.
  Recommendation: check at step 5's start; if a quota binds, the pool splits by artifact class (runtimes, wheels) rather than by bundle, preserving the design

## Critical files

- `core/config_loader.py` — owns the bundle schema; the 1.4.0 pool form is defined and validated here
- `core/adapters/remote_fetch.py` — the `hf_bucket` adapter that gains the pool flag
- `consumer/runner.py` — the consumer source resolution and the per-wheel install fetch
- `scripts/build_snapshot.py` — builds pool staging and bundle manifests; also gains the ML extra-index resolution
- `scripts/publish_bucket.py` — publishes only the pool objects a bucket lacks, then the manifest and pointer
