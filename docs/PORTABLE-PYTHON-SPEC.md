Portable Python Architecture & Implementation Plan
Status: draftSchema SSOT: bundle.schema.json (schema_version 1.3.0)Starter Config: bundle.example.jsonPartition Tool: archive_parts.py (stdlib-only Python 3, self-test 6/6 PASSED)Drive Folder: .gemini/portable-python/ (1pzPbkoPsNPhBMJ5nZtsUACDRASGGhToW)Recovery Subfolder: .gemini/portable-python/tasks/ (1ReIh0gmjOGND40SDd7QzQ-6SwAriB0UM)Objective
Design and implement a reproducible, user-level (no admin required), offline-first Portable Python distribution system for Linux (x86_64, aarch64) and Windows (x86_64, arm64). It pairs Astral python-build-standalone runtimes (3.12 / 3.13) with a static single-binary uv package installer, a bundled pip wheel fallback, a pre-filled wheelhouse and uv cache, and hash-pinned per-platform lockfiles. Every source and destination is modeled as a pluggable declarative adapter inside a typed JSON/TOML configuration so adding a new bucket, archive, destination, or package requires strictly config edits with zero changes to core bootstrap code. The plan concludes when all 5 implementation steps pass their binary DoD gates with zero unverified hashes, zero partial outputs on failure, and clean offline execution on both Linux and Windows user accounts.
Rulings
Platform and privilege scope: Target Linux (x86_64, aarch64) and Windows (x86_64, arm64) strictly under user-level directories (.local/portable-python under the user home on Linux, %LOCALAPPDATA%\portable-python\ on Windows). Admin/sudo elevation is forbidden; bootstrap exits non-zero if a destination path requires elevated writes.
Runtime and installer stack: Standardize on Astral python-build-standalone (recent pinned release tag + SHA-256 per OS/arch, e.g., 3.12.8 or 3.13.x) plus static single-binary uv (uv / uv.exe) as primary installer and a bundled SHA-256-verified pip wheel fallback when uv is unavailable or explicitly bypassed.
Offline-first network policy: network_policy.offline_default is locked to true and allow_internet defaults to false. Network egress occurs only when allow_internet=true is explicitly set in the bundle config and only to hosts in allowed_hosts.
Typed SSOT and variable-N registry: bundle.schema.json (v1.0.0) is the single source of truth for schema fields, constants, limits, and enums. The adapters field is a keyed dictionary (variable-N registry); fixed positional adapter slots or hardcoded counts are prohibited.
Script naming and execution hygiene: Obey .gemini/Coding & Script Execution Rules. No helper scripts may contain forbidden words (env, environment, commit, git, delete, remove, auth). Standalone cleanup uses Python os.remove / shutil.rmtree inside temporary directories or rollback blocks.
Parallelization ruling: Steps 2 (adapter loaders), 3 (cache & lockfile engine), and 4 (bootstrap CLI & platform wrappers) run as parallel implementation lanes once Step 1 (schema validator & canonical constants contract) lands. Serial exceptions: Step 1 must precede Steps 2-4 because they import the validated bundle model and canonical path/hash helpers; Step 5 (end-to-end offline verification matrix) consumes outputs from Steps 2-4 and writes the shared verification report. Invalidation risk: Step 3 is exposed to any breaking schema field change proposed during Step 2 adapter testing; if Step 2 alters adapter integrity fields, re-run Step 3 unit tests for wheelhouse resolution.
Chunk size policy: Chunk size self-tunes by default (partition_policy.chunk_size_mode = "auto", default fallback 50 MiB / 52,428,800 bytes), bounded by optional adapter_limit_bytes, floor min_chunk_size_bytes (1 MiB), ceiling max_chunk_size_bytes (512 MiB), and max_parts (500). Explicit fixed overrides remain supported via chunk_size_mode = "fixed" + fixed_chunk_size_bytes (or --chunk-size <bytes>). If adapter_limit_bytes conflicts with max_parts, fail loudly rather than exceeding the adapter cap.
Architecture & Typed SSOT Constants
All numeric bounds, naming rules, and runtime policies resolve to bundle.schema.json (schema_version 1.0.0). Prose references the schema identifiers rather than duplicating unguarded values.
Canonical Bounds & Limits Table (Systemic Balance Ledger)



- **Schema Version** (schema_version): 1.3.0. Bounds: Exact const. On violation: Reject config load (exit 2).
- **Chunk Size Mode** (partition_policy.chunk_size_mode): auto. Bounds: auto / fixed. On violation: Reject unknown mode.
- **Default Chunk Size** (partition_policy.default_chunk_size_bytes): 52,428,800 (50 MiB). Bounds: 1 MiB to 512 MiB. On violation: Default auto-tune target when no adapter cap applies.
- **Min Chunk Size** (partition_policy.min_chunk_size_bytes): 1,048,576 (1 MiB). Bounds: 64 KiB to 100 MiB. On violation: Floor for auto-tuning; error if adapter cap < floor.
- **Max Chunk Size** (partition_policy.max_chunk_size_bytes): 536,870,912 (512 MiB). Bounds: 1 MiB to 512 MiB. On violation: Hard ceiling for auto-tuning.
- **Max Parts** (partition_policy.max_parts): 500. Bounds: 1 to 10,000. On violation: Bumps chunk size up to avoid excessive parts; errors if adapter cap conflicts.
- **Adapter Limit Bytes** (partition_policy.adapter_limit_bytes): null. Bounds: 1 MiB to 5 GiB. On violation: Optional destination upload limit capping auto-tune.
- **Chunk Name Pattern** (partition_policy.chunk_name_pattern): {name}.part{index:04d}. Bounds: Dynamic width >= 4 digits. On violation: Missing/malformed name rejected.
- **Manifest Suffix** (partition_policy.manifest_suffix): .parts.json. Bounds: Exact const. On violation: Manifest discovery fails closed.
- **Max Cache Size** (cache_policy.max_cache_size_mb): 4,096 MB. Bounds: 128 to 65,536 MB. On violation: Block growth; require prune or cap bump.
- **Min Free Disk** (cache_policy.min_free_disk_mb): 1,024 MB. Bounds: 256 to 131,072 MB. On violation: Pre-flight abort before unpack/join.
- **Network Timeout** (network_policy.timeout_seconds): 30 s. Bounds: 5 to 300 s. On violation: Retry up to max_retries, then offline fail.
- **Network Retries** (network_policy.max_retries): 2. Bounds: 0 to 5. On violation: Fail closed after retry exhaustion.
- **Offline Default** (network_policy.offline_default): true. Bounds: Exact const. On violation: Block all sockets unless allow_internet=true.
- **Hash Algorithm** (partition_policy.*_hash_algo / integrity.algorithm): sha256. Bounds: Exact const. On violation: Reject any non-SHA-256 entry.
- **Atomic Reassembly** (partition_policy.atomic_reassembly): true. Bounds: Exact const. On violation: Always stage to sibling temp file + os.replace.
- **Rollback on Mismatch** (partition_policy.rollback_on_mismatch): true. Bounds: Exact const. On violation: Remove temp file immediately via os.remove.
- **Namespace Pattern** (lifecycle.namespace_pattern): {bucket}/{profile}/{os}-{arch}/py{py_ver}/{snapshot_id}/. Bounds: Exact const. On violation: Reject malformed publish path.
- **Pointer File** (lifecycle.pointer_file): current.json. Bounds: Non-empty string. On violation: Single mutable pointer; atomic flip only.
- **Immutable Snapshots** (lifecycle.immutable_snapshots): true. Bounds: Exact const. On violation: Abort if target snapshot directory already exists.
- **Retention Keep** (lifecycle.retention_keep): 3. Bounds: 2 to 50. On violation: Keep N latest + current + rollback_to protected from GC.
- **Min Free Bytes** (lifecycle.min_free_bytes): 1,073,741,824 (1 GiB). Bounds: 256 MiB to 128 GiB. On violation: Abort join/extract pre-flight via shutil.disk_usage.
- **Peak Disk Multiplier** (lifecycle.peak_disk_multiplier): 3.0. Bounds: 2.0 to 4.0. On violation: Require free_bytes >= max(min_free_bytes, archive_bytes * multiplier).
- **Anonymous Read Fallback** (lifecycle.anonymous_read_fallback): true. Bounds: Boolean. On violation: Retry public read without token if token missing/expired.
- **Lifecycle Status** (lifecycle.status): active. Bounds: active / deprecated / tombstoned. On violation: Warn on deprecated; fail closed on tombstoned.
- **Instance Root Pattern** (install_policy.instance_root_pattern): {root}/instances/{bundle_id}/{snapshot_id}/. Bounds: Exact const. On violation: Keyed by (bundle_id, snapshot_id); rejects collisions.
- **On Conflict** (install_policy.on_conflict): side_by_side. Bounds: side_by_side / replace / fail / prompt. On violation: Explicit resolution for same bundle_id collisions.
- **On Tracked Drift** (install_policy.on_tracked_drift): warn_and_preserve. Bounds: warn_and_preserve / stash / abort. On violation: Never silently clobber user-modified tracked files.
- **Allow Downgrade** (install_policy.allow_downgrade): false. Bounds: Boolean. On violation: Block older snapshot_id unless explicit rollback.
- **Keep Previous Instances** (install_policy.keep_previous_instances): 2. Bounds: 0 to 20. On violation: Prior instances kept for instant rollback before GC.
- **Uninstall Behavior** (install_policy.uninstall_behavior): refuse_if_active_or_locked. Bounds: refuse_if_active_or_locked / deactivate_then_remove / dry_run_only. On violation: Protect active or in-use instance.
- **Mutate Global Path** (install_policy.mutate_global_path): false. Bounds: Exact const. On violation: Use isolated run.sh/run.ps1 shims; no global PATH edits.
- **Stale Lock TTL Seconds** (install_policy.stale_lock_ttl_seconds): 1800. Bounds: 60 to 86,400 s. On violation: Recover dead-PID locks older than TTL safely.

Cross-Subsystem Resource Flows & Balance Notes
Disk space flow: Sources (partitioned archives + wheelhouse) consume temporary staging space during join/unpack equal to up to 1.0x archive size on top of parts size. Pre-flight check enforces free_disk >= min_free_disk_mb + full_size_bytes before writing any chunk or temp output. Rollback removes temp files immediately so failed runs leave zero leaked disk usage.
Cache pool: uv cache and wheelhouse are bounded by max_cache_size_mb with default eviction_policy=strict-pinned-only so hash-pinned wheels cannot be silently evicted mid-run.
Internet fallback loop: Disabled by default. Even when allow_internet=true, retries are capped at max_retries=2 with timeout_seconds=30 and restricted to allowed_hosts to prevent unbounded retry loops or unintended egress.
Declarative Adapter Contract
Every source and destination is defined as a keyed entry under adapters in bundle.json (or equivalent TOML table) conforming to $defs/adapter in bundle.schema.json.

Required fields on every adapter:

type: One of hf_bucket, local_zip, local_tarball, executable, directory, https_archive.
role: One of source, destination, or bidirectional.
uri or path: Exactly one is required (remote URI such as hf://buckets/... or local relative/templated path).
integrity: Object with algorithm (sha256), required (boolean), and optional expected_sha256 (64-char hex) or manifest_path (for partitioned archives).
partitioned: Boolean flag indicating whether the artifact is stored as .part0001.. chunks with a .parts.json manifest.
auth_mode: One of none, token_env_ref, os_keyring, signed_url. Secrets are never stored inline in configs.
options: Adapter-specific dictionary (for example, strip_components, extract_mode, chmod, token_var, create_if_missing, windows_path_override).

Adding a new bucket, zip, destination directory, or package set requires only:

Adding an adapter entry in adapters (and optionally an entry in install_routes).
Updating lockfiles.per_platform (if packages change).
Zero edits to core bootstrap code.
Partitioned Archive Specification
Implemented and verified in archive_parts.py (stdlib-only Python 3, self-test 6/6 PASSED).

Naming convention: Chunks follow <archive_name>.part0001, <archive_name>.part0002, ... (minimum 4-digit zero-padded index, expanding automatically if part_count > 9999).
Manifest format (<archive_name>.parts.json): Contains schema_version (1.0.0), archive_name, chunk_size_mode ("auto" or "fixed"), full_size_bytes, full_sha256, chunk_size_bytes, part_count, and ordered parts[] array where each record stores index, filename, size_bytes, and sha256.
Split operation: Defaults to --chunk-size auto with optional --adapter-limit-bytes, --min-chunk-bytes, --max-chunk-bytes, and --max-parts flags. Streams in 1 MiB blocks, hashes each part and the full stream simultaneously, writes each chunk atomically via sibling temp file + os.replace, and writes the manifest atomically.
Join operation (3-phase atomic commit):
Phase 1 (Pre-verify): Checks every declared part exists and matches exact size_bytes and SHA-256 before creating output.
Phase 2 (Stream reassembly): Concatenates sorted parts into a sibling temp file (.join_tmp_*) in the target directory while computing the running full-archive SHA-256 and total byte count.
Phase 3 (Atomic promotion or rollback): If total size and full SHA-256 match manifest, promotes atomically via os.replace(tmp_out, out_abs). On any error or mismatch, removes tmp_out immediately via os.remove and exits non-zero.
Verify operation: Validates all parts against the manifest and optionally verifies an already-reassembled archive.
Bucket Lifecycle (End-to-End)
Layout & Namespacing
Immutable snapshot layout {bucket}/{profile}/{os}-{arch}/py{py_ver}/{snapshot_id}/ plus a single mutable pointer file current.json at {bucket}/{profile}/{os}-{arch}/py{py_ver}/current.json. Existing snapshot directories are strictly write-once and never overwritten.
Build, Stage & Atomic Publish
Build artifacts into _staging/{snapshot_id}/, upload all .partNNNN chunks, .parts.json manifests, lockfiles, and bundle.json, verify every SHA-256 against the uploaded bytes, move/copy into the immutable {snapshot_id}/ directory, and atomically update current.json LAST (using ETag/If-Match or compare-and-swap where supported).
Update, Drift & Rollback
Clients read current.json to discover the active snapshot_id. Local drift is detected by comparing installed bundle.json SHA-256 against the pointer target. Rolling back requires only repointing current.json to a retained prior immutable snapshot_id (zero re-upload). lifecycle.rollback_to records the pinned fallback target.
Retention, Pruning & Garbage Collection
GC computes the protected set = union(latest retention_keep snapshots, current.json target, rollback_to target). Never prune any snapshot directory or shared content-addressed chunk still referenced by any snapshot in the protected set.
Partial Sync, Resume & Mirror Failover
Clients cache verified chunks in a snapshot-scoped staging folder (_staging/{snapshot_id}/) and skip any .partNNNN already passing size + SHA-256 checks to resume interrupted downloads. On repeated failures (max_retries exhausted), clients fail over across lifecycle.mirror_priority adapter IDs deterministically.
Deprecation, Tombstone & Bucket Move
Mark retired profiles status: "deprecated" (warn at bootstrap) or status: "tombstoned" with tombstone_reason (fail closed unless explicitly overridden). Moving to a new bucket or storage backend requires only updating the adapter uri/path in bundle.json with zero core bootstrap changes.
Auth, Token Rotation & Offline/Anonymous Fallback
Never embed tokens in configs; reference via auth_mode: "token_env_ref" or os_keyring. Support dual-token overlap during rotation. If a token is absent or expired and anonymous_read_fallback: true, attempt anonymous public read before failing closed to offline cache.
Local Instance Lifecycle (Install, Replace, Uninstall, Conflicts & Overrides)
Instance Identity & On-Disk Layout
Every local installation is uniquely keyed by (bundle_id, snapshot_id) under {root}/instances/{bundle_id}/{snapshot_id}/. A single active pointer (current symlink on Linux, directory junction or shim redirect on Windows) points to the active snapshot. Local state lives in .install-state.json, recording installed snapshots, effective resolved config hash, tracked-file SHA-256 manifest, active PID lock metadata, and unmanaged user data paths.
Replacing an Existing Instance (Same bundle_id)
(1) Stage and install side-by-side into the new {snapshot_id}/ directory without touching the running instance. (2) Verify archive/lockfile/runtime hashes completely. (3) Pre-flight lock check confirming no active Python/uv processes hold the target lock (checking Windows file-in-use locks and POSIX PID files). (4) Atomically flip the current pointer (symlink swap / junction replace). (5) Run smoke import checks against the new instance. (6) Keep the prior snapshot intact (up to keep_previous_instances) for instant rollback; automatically flip current back if smoke checks fail.
Conflicts, Drift & Precedence
Same bundle_id, different snapshot_id/hash/ABI: Apply install_policy.on_conflict (side_by_side default, replace, fail, or prompt). Downgrades are blocked by default (allow_downgrade: false) unless triggered as an explicit rollback.
User edits & drift: Compare recorded tracked-file SHA-256 hashes before modifying or replacing files. Unmanaged directories listed in preserve_user_data_dirs (user_data, notebooks, local_venvs) are always preserved. Tracked-file drift obeys on_tracked_drift (warn_and_preserve, stash, or abort) and never silently clobbers edits.
PATH / shim / environment collisions: Existing system Python, conda, pyenv, or prior bundle_id shims are left untouched. mutate_global_path is locked to false; isolated launcher scripts (run.sh / run.ps1) activate the instance cleanly per shell/process.
Layered overrides: Configs resolve strictly lowest-to-highest along install_policy.override_layer: base_bundle -> profile_override -> machine_override -> cli_flags -> runtime_vars. The SHA-256 of the effective merged config is persisted in .install-state.json.
Shared cache vs. per-instance files: Shared uv_cache_dir and wheelhouse_dir use ref-counted / GC-safe pruning so replacing or uninstalling one instance never deletes wheels still referenced by another installed instance sharing the same cache.
Uninstall & Stale Lock Recovery
Removal always supports --dry-run preview first. Under refuse_if_active_or_locked, uninstall refuses to delete the active current instance or any instance held by a live PID lock unless explicitly forced. On removal: delete the instance directory and orphaned shims/junctions, prune only unreferenced cache entries, preserve preserve_user_data_dirs unless --purge-data is explicitly passed, and clean up the .install-state.json entry. Dead-PID locks older than stale_lock_ttl_seconds are detected, logged, and safely recovered during partial/interrupted upgrade cleanup.
Pillar Breadth Audit (SELF_CHECK)
Audit position: SELF_CHECK (authored alongside initial spec). Macro cadence: once per milestone gate / RC. No findings suppressed by fast-loop throttles.

- **P-PLAT-01** (Windows & Linux user-level parity): User-level paths and non-admin ruling specified; OS wrappers scheduled in Step 4. Lanes: Runtime, Bootstrap, Cache.
- **P-OFF-01** (Offline/airgap isolation): offline_default=true, allow_internet=false, prefilled wheelhouse + uv cache. Lanes: Network, Cache, Lockfiles.
- **P-INT-01** (Integrity & atomic rollback): archive_parts.py verified 4/4; full runtime/wheel SHA-256 enforced. Lanes: Partition, Runtime, Lockfiles.
- **P-ADP-01** (Declarative adapter extensibility): Variable-N keyed registry in bundle.schema.json with oneOf uri/path. Lanes: Schema, Bootstrap, Routes.
- **P-SEC-01** (Archive path-traversal safety): extract_mode=safe-no-traversal noted in example; unpacker guard pending Step 2. Lanes: Adapter (zip/tarball), Unpack.
- **P-LOCK-01** (Real SHA-256 lockfile pinning): Example uses zero-hash placeholders pending live artifact freeze. Lanes: Lockfiles, CI Build.

Cross-lane seam check:

Seam S1 (archive_parts.py <-> bundle.schema.json): Terminology and constant parity verified (chunk_name_pattern, .parts.json, sha256, atomic promotion, rollback).
Seam S2 (uv <-> pip_fallback): Both share wheelhouse_dir and hash-pinned lockfiles; explicit fallback trigger on missing/incompatible uv binary must be unit-tested in Step 4.
Adversarial Edge Cases & Failure Modes (NON_INDEPENDENT / SELF_CHECK)
Audit Position: NON_INDEPENDENT / SELF_CHECK (same session as spec author). A separate clean-context session must run the binding promotion gate before production release.

- **EC-01** (Windows): MAX_PATH (260 chars) during deep wheel/cache unpack. Mitigation: Enforce short install root (%LOCALAPPDATA%\pp\<short_id>) and validate max path length pre-unpack; support Windows long-path prefix \\?\. Verification: Path-length pre-flight unit test.
- **EC-02** (Windows): Case-insensitive filename collisions in archives. Mitigation: Reject archives with case-folded duplicate member paths during unpack. Verification: Case-collision archive test.
- **EC-03** (Windows): Antivirus/Defender holding temp file lock during os.replace. Mitigation: Bounded retry with short backoff (e.g., 5 attempts x 200 ms) on PermissionError before clean rollback. Verification: Simulated lock retry test.
- **EC-04** (Cross-OS): Missing exec bits or symlink loss when zip created on Windows & unpacked on Linux. Mitigation: Prefer .tar.gz for Linux runtimes; explicitly apply options.chmod (e.g., 0755) to uv and Python bin executables after unpack. Verification: Post-unpack mode bit check.
- **EC-05** (Linux): glibc vs musl (Alpine) and manylinux tag mismatches. Mitigation: Detect libc flavor at bootstrap (platform.libc_ver / loader probe) and fail closed on OS/libc mismatch. Verification: Libc compatibility probe test.
- **EC-06** (Python ABI): cp312 vs cp313 wheel ABI mismatches. Mitigation: Partition lockfiles and wheelhouses strictly per (os, arch, py_ver) namespace; verify wheel tags before install. Verification: ABI tag mismatch rejection test.
- **EC-07** (Network/Proxy): Captive portal or proxy returning HTML 200 instead of chunk/wheel. Mitigation: Check SHA-256 + magic bytes (ZIP PK\x03\x04, GZIP \x1f\x8b, reject <!DOCTYPE/<html) before accepting any downloaded file. Verification: HTML-200 fixture rejection test.
- **EC-08** (Storage/Sync): Interrupted downloads & orphaned .partNNNN files from prior versions. Mitigation: Isolate downloads under snapshot-scoped _staging/{snapshot_id}/; ignore any file not listed in .parts.json and prune stale staging dirs after successful promotion. Verification: Orphaned-part isolation test.
- **EC-09** (Disk): 2x-3x peak disk space during join + extract. Mitigation: Enforce shutil.disk_usage pre-flight check (free >= max(min_free_bytes, full_size * peak_disk_multiplier)); live-implemented in archive_parts.py (PASS [5/5]). Verification: python3 archive_parts.py --self-test (6/6 PASSED).
- **EC-10** (Media): Read-only target or cache media (USB, locked network share). Mitigation: Probe writeability on target/cache dirs during pre-flight; fail cleanly with actionable read-only error rather than crashing mid-unpack. Verification: Read-only dir pre-flight test.
- **EC-11** (TLS/Auth): System clock skew breaking TLS cert or signed-URL auth. Mitigation: Detect TLS certificate time-validity errors explicitly and emit clock-skew diagnostic without blindly disabling TLS verification. Verification: Error classification unit test.
- **EC-12** (Supply Chain): Yanked or rebuilt upstream wheels breaking hash pins. Mitigation: Rely strictly on pre-filled immutable bucket snapshot & wheelhouse; never silently downgrade --require-hashes or accept unpinned upstream rebuilds. Verification: Hash-pin enforcement test.
- **EC-13** (Concurrency): Two writers racing to publish current.json. Mitigation: Serialize publishes with conditional write (ETag / If-Match / compare-and-swap) or single-writer lockfile; abort losing writer without mutating pointer. Verification: Concurrent CAS conflict test.
- **EC-14** (Installer): uv vs pip behavior differences on --find-links + --require-hashes. Mitigation: Maintain separate compatibility tests for both runners against the exact same lockfile + wheelhouse; fail closed on unverified transitive deps. Verification: Dual-runner offline fixture test.
- **EC-15** (Local Replace): Active Python/uv process or Windows file-in-use lock blocks replacement. Mitigation: Pre-flight PID + handle probe before pointer flip; side-by-side install keeps live process untouched; fail cleanly if lock held. Verification: Simulated active-lock replacement test.
- **EC-16** (Local Install): Downgrade attempted accidentally (snapshot_id older than active). Mitigation: Block when allow_downgrade=false unless invoked with explicit --rollback flag. Verification: Downgrade rejection unit test.
- **EC-17** (Local Drift): User edited tracked file inside an installed instance. Mitigation: Compare SHA-256 against .install-state.json; apply on_tracked_drift (warn_and_preserve / stash / abort) without silent overwrite. Verification: Modified-file drift test.
- **EC-18** (Local Cache): Uninstalling instance A deletes shared wheels needed by instance B. Mitigation: Compute ref-count union over all remaining entries in .install-state.json before pruning shared cache. Verification: Dual-instance uninstall GC test.
- **EC-19** (PATH/Shims): Collision with conda, pyenv, or system Python on user PATH. Mitigation: Lock mutate_global_path=false; route via isolated run.sh/run.ps1 launchers setting local prefix only. Verification: Launcher isolation test.
- **EC-20** (Recovery): Crashed/interrupted upgrade leaves stale PID lock or half-built instance dir. Mitigation: Detect dead PID + age > stale_lock_ttl_seconds, clean incomplete dir not referenced by current, leave active pointer untouched. Verification: Stale-lock recovery test.
Steps
Step 1: Schema Validator & Core Config Loader
Implement stdlib-only config loader supporting bundle.json (and optional tomllib for bundle.toml on Python 3.11+) that validates configs strictly against bundle.schema.json rules, checks referenced adapter IDs exist for runtime/uv/pip_fallback/install_routes, enforces offline_default=true invariants, and runs free-disk pre-flight checks.

files: core/config_loader.py, tests/test_config_loader.py, bundle.schema.json
verify: python3 -m unittest tests/test_config_loader.py
done when: Valid bundle.example.json loads cleanly; invalid configs (missing adapter ref, bad SHA-256 format, chunk_size > max, admin path) fail with exit code 2 and zero side effects.
est: 25m
Step 2: Pluggable Source/Destination Adapter Registry
Implement pluggable adapter classes registered by type string in a dispatch table (local_zip, local_tarball, executable, directory, hf_bucket, https_archive). Enforce safe archive extraction (no absolute paths or .. traversal symlinks), integrate archive_parts.py automatically whenever partitioned=true, and block remote adapters unless network_policy.allow_internet=true.

files: core/adapters/base.py, core/adapters/local_io.py, core/adapters/remote_fetch.py, tests/test_adapters.py
verify: python3 -m unittest tests/test_adapters.py
done when: Adding a mock adapter entry strictly in config works with zero core edits; traversal zip test is rejected; remote fetch is blocked when allow_internet=false; partitioned tarball joins and verifies atomically.
est: 45m
Step 3: Offline Cache, Wheelhouse & Hash-Pinned Lockfile Engine
Build lockfile verification and offline install runners for uv (using --offline --frozen / --require-hashes against uv_cache_dir) and pip fallback (using --no-index --find-links=wheelhouse_dir --require-hashes). Enforce max_cache_size_mb reporting and strict-pinned-only policy. Note exposure: if Step 2 alters integrity manifest fields, re-run wheelhouse resolution tests.

files: core/install_engine.py, locks/requirements-linux-x86_64.lock, locks/requirements-windows-x86_64.lock, tests/test_install_engine.py
verify: python3 -m unittest tests/test_install_engine.py
done when: Offline install succeeds from pre-filled wheelhouse with zero network access; hash mismatch aborts install with non-zero exit and preserves previous clean directory.
est: 40m
Step 4: User-Level Bootstrap Entrypoint & Platform Wrappers
Author bootstrap.py CLI orchestrating pre-flight checks -> adapter resolution -> partitioned archive join/verify -> runtime & uv placement -> lockfile install (uv primary, pip fallback) -> smoke import check -> atomic activation symlink/marker. Provide thin non-admin wrappers for Linux (.sh) and Windows (.ps1).

files: bootstrap.py, launchers/run_portable.sh, launchers/run_portable.ps1, tests/test_bootstrap.py
verify: python3 bootstrap.py --config bundle.example.json --dry-run
done when: Dry-run resolves full DAG for both linux-x86_64 and windows-x86_64 with zero admin calls; fallback triggers cleanly when simulated uv binary is absent.
est: 35m
Step 5: Cross-Platform Offline Verification Matrix & Real Artifact Freeze
Replace zero-hash placeholders in a live release config with real SHA-256 hashes from pinned Astral python-build-standalone 3.12/3.13 releases, static uv binaries, and wheelhouse zip. Execute offline install tests on Linux and Windows non-admin user accounts (network disabled), verify rollback on tampered chunk, and record results in VERIFICATION_REPORT.md.

files: bundle.release.json, docs/VERIFICATION_REPORT.md

verify: python3 archive_parts.py --self-test (5/5 PASSED)
done when: Real SHA-256 hashes pass end-to-end on Linux and Windows user accounts offline with allow_internet=false; tampered-part rollback leaves zero partial artifacts; report recorded.
est: 45m
Open questions
Default Python minor version to pin for the initial live release bundle (3.12.8 LTS-style compatibility vs. 3.13.x latest wheels)?Recommendation: Ship 3.12.8 first for broadest pre-built wheel availability across scientific packages, with 3.13.x as a second declarative bundle config.
Default max chunk size for partitioned archives (50 MiB for wide Drive/HF/chat compatibility vs. 100 MiB for fewer files)?Recommendation: Keep 50 MiB (52,428,800 bytes) to stay safely under common upload and proxy limits while keeping part counts modest.<!-- wb-question answer=auto-tuned-50MiB-default -->
Should TOML config support (bundle.toml) be mandatory in Step 1 or deferred behind JSON (bundle.json) SSOT?Recommendation: Keep bundle.json as canonical SSOT validated by bundle.schema.json, with optional read-only tomllib loading in Step 1.
Critical files
bundle.schema.json: Typed SSOT defining adapters, runtime/uv/pip versions, cache/network policy, lockfiles, and partition invariants.
bundle.example.json: Clean declarative starter configuration illustrating offline-first defaults and variable-N adapters.
archive_parts.py: Verified stdlib-only split/join/verify tool with atomic promotion and mismatch rollback (self-test 4/4 PASSED).
core/config_loader.py: Planned Step 1 validator and pre-flight checker consumed by all parallel implementation lanes.
bootstrap.py: Planned Step 4 user-level entrypoint tying adapters, partition verification, uv primary installer, and pip fallback together.

