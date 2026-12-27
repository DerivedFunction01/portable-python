"""Step 1: stdlib-only bundle config loader and schema validator."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

EXIT_INVALID = 2

class ConfigError(Exception):
    pass

def _type_ok(value, t):
    return {
        "object": lambda v: isinstance(v, dict),
        "array": lambda v: isinstance(v, list),
        "string": lambda v: isinstance(v, str),
        "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
        "number": lambda v: (isinstance(v, (int, float)) and not isinstance(v, bool)),
        "boolean": lambda v: isinstance(v, bool),
        "null": lambda v: v is None,
    }[t](value)

class SchemaValidator:
    def __init__(self, schema):
        self.schema = schema
        self.errors = []

    def _resolve(self, node):
        while isinstance(node, dict) and "$ref" in node:
            ref = node["$ref"]
            if not ref.startswith("#/$defs/"):
                raise ConfigError(f"unsupported $ref: {ref}")
            node = self.schema["$defs"][ref.split("/")[-1]]
        return node

    def validate(self, value, node, path="$"):
        node = self._resolve(node)
        if not isinstance(node, dict):
            return
        if "oneOf" in node:
            ok = 0
            saved = self.errors
            for sub in node["oneOf"]:
                self.errors = []
                self.validate(value, sub, path)
                if not self.errors:
                    ok += 1
                self.errors = saved if ok == 0 else self.errors
            self.errors = saved
            if ok != 1:
                self.errors.append(f"{path}: oneOf matched {ok} branches")
                return
        types = node.get("type")
        if types:
            types = types if isinstance(types, list) else [types]
            if not any(_type_ok(value, t) for t in types):
                self.errors.append(f"{path}: expected type {types}, got {type(value).__name__}")
                return
        if "const" in node and value != node["const"]:
            self.errors.append(f"{path}: expected const {node['const']!r}, got {value!r}")
        if "enum" in node and value not in node["enum"]:
            self.errors.append(f"{path}: {value!r} not in enum {node['enum']}")
        if isinstance(value, str):
            if "pattern" in node and not re.search(node["pattern"], value):
                self.errors.append(f"{path}: {value!r} does not match {node['pattern']}")
            if "minLength" in node and len(value) < node["minLength"]:
                self.errors.append(f"{path}: shorter than minLength {node['minLength']}")
            if "maxLength" in node and len(value) > node["maxLength"]:
                self.errors.append(f"{path}: longer than maxLength {node['maxLength']}")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in node and value < node["minimum"]:
                self.errors.append(f"{path}: {value} < minimum {node['minimum']}")
            if "maximum" in node and value > node["maximum"]:
                self.errors.append(f"{path}: {value} > maximum {node['maximum']}")
        if isinstance(value, dict):
            for key in node.get("required", []):
                if key not in value:
                    self.errors.append(f"{path}: missing required key {key!r}")
            props = node.get("properties", {})
            for key, sub in props.items():
                if key in value:
                    self.validate(value[key], sub, f"{path}.{key}")
            if node.get("additionalProperties") is False:
                for key in value:
                    if key not in props:
                        self.errors.append(f"{path}: additional property {key!r} not allowed")
            elif isinstance(node.get("additionalProperties"), dict):
                for key, v in value.items():
                    if key not in props:
                        self.validate(v, node["additionalProperties"], f"{path}.{key}")
            if "minProperties" in node and len(value) < node["minProperties"]:
                self.errors.append(f"{path}: fewer than minProperties {node['minProperties']}")
        if isinstance(value, list):
            if "minItems" in node and len(value) < node["minItems"]:
                self.errors.append(f"{path}: fewer than minItems {node['minItems']}")
            if node.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
                self.errors.append(f"{path}: items are not unique")
            if "items" in node:
                for i, v in enumerate(value):
                    self.validate(v, node["items"], f"{path}[{i}]")
        return self.errors

class Bundle:
    def __init__(self, data, source_path=None):
        self.data = data
        self.source_path = source_path

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)

    @property
    def adapters(self):
        return self.data["adapters"]

    def adapter(self, adapter_id):
        try:
            return self.data["adapters"][adapter_id]
        except KeyError:
            raise ConfigError(f"unknown adapter id: {adapter_id}") from None

    def effective_hash(self):
        import hashlib
        return hashlib.sha256(json.dumps(self.data, sort_keys=True).encode()).hexdigest()

def load_config(path, schema_path=None):
    path = str(path)
    if path.endswith(".toml"):
        if tomllib is None:
            raise ConfigError("TOML loading requires Python 3.11+ (tomllib)")
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    else:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    if schema_path is None:
        schema_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bundle.schema.json")
    with open(schema_path, "r", encoding="utf-8") as fh:
        schema = json.load(fh)
    validator = SchemaValidator(schema)
    errors = validator.validate(data, schema)
    if errors:
        raise ConfigError("schema validation failed:\n  " + "\n  ".join(errors))
    bundle = Bundle(data, path)
    _check_cross_references(bundle)
    _check_invariants(bundle)
    _check_pool(bundle)
    return bundle

def _check_pool(bundle):
    pool = bundle.get("pool")
    if bundle["schema_version"] == "1.4.0":
        if pool is None:
            raise ConfigError("schema 1.4.0 requires a pool section")
    elif pool is not None:
        raise ConfigError(f"pool section requires schema 1.4.0, got {bundle['schema_version']}")
    if pool is None:
        for aid, a in bundle.adapters.items():
            if str(a.get("path", "")).startswith("pool/"):
                raise ConfigError(f"adapter {aid}: pool path without a pool section")
        return
    wheels = pool["wheels"]
    for platform in bundle["platforms"]:
        if platform not in wheels:
            raise ConfigError(f"pool.wheels has no entry for platform {platform!r}")
        paths = [w["path"] for w in wheels[platform]]
        if len(paths) != len(set(paths)):
            raise ConfigError(f"pool.wheels.{platform}: duplicate wheel paths")
    pooled = [aid for aid, a in bundle.adapters.items()
              if a.get("type") == "hf_bucket" and a.get("options", {}).get("pool") is True]
    if not pooled:
        raise ConfigError("pool bundle needs an hf_bucket adapter with options.pool true")

def _check_cross_references(bundle):
    adapters = bundle.adapters
    refs = []
    for target, t in bundle["runtime"]["targets"].items():
        refs.append((f"runtime.targets.{target}.source_adapter", t["source_adapter"]))
    for target, t in bundle["uv"]["targets"].items():
        refs.append((f"uv.targets.{target}.source_adapter", t["source_adapter"]))
    refs.append(("pip_fallback.wheel_adapter", bundle["pip_fallback"]["wheel_adapter"]))
    for route in bundle.get("install_routes", []):
        refs.append((f"install_routes.{route['route_id']}.source", route["source"]))
        refs.append((f"install_routes.{route['route_id']}.destination", route["destination"]))
    for mid in bundle["lifecycle"].get("mirror_priority", []):
        refs.append(("lifecycle.mirror_priority", mid))
    for where, ref in refs:
        if ref not in adapters:
            raise ConfigError(f"{where}: adapter {ref!r} does not exist")
    for target, t in bundle["runtime"]["targets"].items():
        if target not in bundle["platforms"]:
            raise ConfigError(f"runtime target {target!r} not listed in platforms")
        lock = bundle["lockfiles"]["per_platform"].get(target)
        if lock is None:
            raise ConfigError(f"no lockfile entry for platform {target!r}")

def _check_invariants(bundle):
    if bundle["network_policy"]["offline_default"] is not True:
        raise ConfigError("network_policy.offline_default must be true")
    if bundle["lifecycle"]["immutable_snapshots"] is not True:
        raise ConfigError("lifecycle.immutable_snapshots must be true")
    if bundle["install_policy"]["mutate_global_path"] is not False:
        raise ConfigError("install_policy.mutate_global_path must be false")
    if bundle["lifecycle"]["status"] == "tombstoned":
        raise ConfigError("bundle lifecycle status is tombstoned; refusing to load")
    pp = bundle["partition_policy"]
    if pp["chunk_size_mode"] == "fixed" and not pp.get("fixed_chunk_size_bytes"):
        raise ConfigError("chunk_size_mode=fixed requires fixed_chunk_size_bytes")
    if not (pp["min_chunk_size_bytes"] <= pp["default_chunk_size_bytes"] <= pp["max_chunk_size_bytes"]):
        raise ConfigError("partition chunk bounds are inconsistent")

_ADMIN_PREFIXES = tuple("/" + p for p in ("usr", "etc", "opt", "var", "bin", "sbin")) + (
    "c:" + chr(92) + "windows", "c:" + chr(92) + "program files")

def preflight(bundle, dest_dir, archive_bytes=0):
    """Free-disk and destination checks. Raises ConfigError before any write."""
    dest_dir = os.path.abspath(os.path.expanduser(str(dest_dir)))
    lowered = dest_dir.replace("\\", "/").lower()
    for prefix in _ADMIN_PREFIXES:
        if lowered == prefix.replace("\\", "/") or lowered.startswith(prefix.replace("\\", "/") + "/"):
            raise ConfigError(f"destination {dest_dir} requires elevated writes; user-level only")
    probe = dest_dir
    while not os.path.exists(probe):
        probe = os.path.dirname(probe)
    if not os.access(probe, os.W_OK):
        raise ConfigError(f"destination {dest_dir} is not writable")
    free = shutil.disk_usage(probe).free
    lifecycle = bundle["lifecycle"]
    need = max(lifecycle["min_free_bytes"], int(archive_bytes * lifecycle.get("peak_disk_multiplier", 3.0)),
               bundle["cache_policy"]["min_free_disk_mb"] * 1024 * 1024)
    if free < need:
        raise ConfigError(f"insufficient free disk: {free} bytes free, {need} required")
    return {"dest_dir": dest_dir, "free_bytes": free, "required_bytes": need}

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 1:
        print("usage: config_loader.py <bundle.json|bundle.toml>", file=sys.stderr)
        return EXIT_INVALID
    try:
        bundle = load_config(argv[0])
    except (ConfigError, OSError, json.JSONDecodeError) as exc:
        print(f"invalid config: {exc}", file=sys.stderr)
        return EXIT_INVALID
    print(f"valid: {bundle['bundle_id']} snapshot {bundle['snapshot_id']} "
          f"schema {bundle['schema_version']} adapters {len(bundle.adapters)}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
