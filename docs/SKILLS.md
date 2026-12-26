# Registered Skills

Each skill is registered in the workspace custom-skills tree under its own name and carries one act from the spec.

- `portable_python_partitioning` carries the partitioned-archive act: split, join, and verify in `archive_parts.py`, including self-tuned chunk sizing.
- `portable_python_config` carries spec Step 1: the schema validator and core config loader.
- `portable_python_adapters` carries spec Step 2: the pluggable source and destination adapter registry.
- `portable_python_install_engine` carries spec Step 3: the offline cache, wheelhouse, and hash-pinned lockfile engine.
- `portable_python_bootstrap` carries spec Step 4: the user-level bootstrap entrypoint and platform wrappers, including local instance install, replace, and uninstall.
- `portable_python_verification` carries spec Step 5: the cross-platform offline verification matrix and the real artifact freeze.
