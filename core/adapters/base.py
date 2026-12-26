"""Step 2: pluggable adapter registry.

Adapters are registered by their config `type` string in REGISTRY. Adding a
new adapter kind is one registration; adding a new source or destination of
an existing kind is config only.
"""
from __future__ import annotations

import hashlib
import os


class AdapterError(Exception):
    pass


REGISTRY = {}


def register(cls):
    REGISTRY[cls.type_name] = cls
    return cls


def get_adapter(adapter_id, spec, bundle):
    try:
        cls = REGISTRY[spec["type"]]
    except KeyError:
        raise AdapterError(f"no adapter class registered for type {spec['type']!r}") from None
    return cls(adapter_id, spec, bundle)


class Adapter:
    type_name = None

    def __init__(self, adapter_id, spec, bundle):
        self.id = adapter_id
        self.spec = spec
        self.bundle = bundle
        self.options = spec.get("options", {})

    @property
    def role(self):
        return self.spec["role"]

    @property
    def partitioned(self):
        return bool(self.spec.get("partitioned"))

    def local_path(self, base_dir="."):
        path = self.spec.get("path")
        if path is None:
            raise AdapterError(f"adapter {self.id} has no local path")
        return path if os.path.isabs(path) else os.path.join(base_dir, path)

    def verify_integrity(self, file_path):
        integrity = self.spec.get("integrity", {})
        if not integrity.get("required"):
            return None
        expected = integrity.get("expected_sha256")
        if expected:
            digest = hashlib.sha256()
            with open(file_path, "rb") as fh:
                for block in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != expected:
                raise AdapterError(f"adapter {self.id}: SHA-256 mismatch for {file_path}")
            return digest.hexdigest()
        return None

    def fetch(self, dest_dir, base_dir="."):
        raise NotImplementedError

    def __repr__(self):
        return f"<{type(self).__name__} {self.id}>"


# Importing the implementation modules registers their classes.
from . import local_io, remote_fetch  # noqa: E402,F401
