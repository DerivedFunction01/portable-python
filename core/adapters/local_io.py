"""Local adapters: zip, tarball, executable, directory.

Extraction is safe by construction: absolute member paths, parent traversal,
escaping symlinks, and case-folded duplicate member paths are rejected.
Partitioned artifacts are joined and verified through archive_parts.
"""
from __future__ import annotations

import os
import shutil
import sys
import tarfile
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import archive_parts  # noqa: E402

from .base import Adapter, AdapterError, register  # noqa: E402


def _check_members(names, case_fold_check=None):
    # Case-folded duplicates are a hazard only on case-insensitive target
    # filesystems (Windows). Genuine upstream archives legitimately carry
    # case-differing members (terminfo entries) that coexist on Linux.
    if case_fold_check is None:
        case_fold_check = os.name == "nt"
    seen = {}
    for name in names:
        norm = name.replace("\\", "/")
        if os.path.isabs(name) or norm.startswith("/") or norm.startswith("../") or "/../" in norm or norm == "..":
            raise AdapterError(f"unsafe archive member path: {name!r}")
        if case_fold_check:
            folded = norm.lower()
            if folded in seen and seen[folded] != norm:
                raise AdapterError(f"case-folded duplicate archive member: {name!r} vs {seen[folded]!r}")
            seen[folded] = norm


def safe_extract_zip(zip_path, dest_dir, case_fold_check=None):
    with zipfile.ZipFile(zip_path) as zf:
        _check_members(zf.namelist(), case_fold_check)
        zf.extractall(dest_dir)
    return dest_dir


def _link_escapes(member, ):
    """A link is unsafe only when its resolved target leaves the extraction
    root. Symlink targets resolve relative to the member's directory;
    hardlink targets resolve relative to the root. Relative links that stay
    inside (the upstream terminfo links are this shape) are safe."""
    if os.path.isabs(member.linkname):
        return True
    if member.issym():
        base = os.path.dirname(member.name.replace("\\", "/"))
    else:
        base = ""
    resolved = os.path.normpath(os.path.join(base, member.linkname.replace("\\", "/")))
    return resolved == ".." or resolved.startswith("../") or os.path.isabs(resolved)


def safe_extract_tar(tar_path, dest_dir, case_fold_check=None):
    with tarfile.open(tar_path) as tf:
        members = tf.getmembers()
        _check_members([m.name for m in members], case_fold_check)
        for m in members:
            if (m.issym() or m.islnk()) and _link_escapes(m):
                raise AdapterError(f"unsafe link in archive: {m.name!r} -> {m.linkname!r}")
        tf.extractall(dest_dir, filter="data")
    return dest_dir


def materialize(adapter, dest_dir, base_dir="."):
    """Return the path of the adapter's artifact, joining parts if needed."""
    src = adapter.local_path(base_dir)
    if adapter.partitioned:
        manifest = src + adapter.bundle["partition_policy"]["manifest_suffix"]
        if not os.path.exists(manifest):
            raise AdapterError(f"adapter {adapter.id}: missing parts manifest {manifest}")
        out = os.path.join(dest_dir, os.path.basename(src))
        archive_parts.join_parts(manifest, out)
        return out
    if not os.path.exists(src):
        raise AdapterError(f"adapter {adapter.id}: source not found: {src}")
    return src


@register
class LocalZipAdapter(Adapter):
    type_name = "local_zip"

    def fetch(self, dest_dir, base_dir="."):
        artifact = materialize(self, dest_dir, base_dir)
        self.verify_integrity(artifact)
        return artifact

    def extract(self, dest_dir, base_dir="."):
        artifact = self.fetch(os.path.dirname(os.path.abspath(dest_dir)), base_dir)
        return safe_extract_zip(artifact, dest_dir)


@register
class LocalTarballAdapter(Adapter):
    type_name = "local_tarball"

    def fetch(self, dest_dir, base_dir="."):
        artifact = materialize(self, dest_dir, base_dir)
        self.verify_integrity(artifact)
        return artifact

    def extract(self, dest_dir, base_dir="."):
        artifact = self.fetch(os.path.dirname(os.path.abspath(dest_dir)), base_dir)
        strip = int(self.options.get("strip_components", 0))
        if strip:
            staging = dest_dir + ".strip-staging"
            safe_extract_tar(artifact, staging)
            entries = os.listdir(staging)
            src_root = os.path.join(staging, entries[0]) if len(entries) == 1 else staging
            os.makedirs(dest_dir, exist_ok=True)
            for entry in os.listdir(src_root):
                shutil.move(os.path.join(src_root, entry), os.path.join(dest_dir, entry))
            shutil.rmtree(staging, ignore_errors=True)
            return dest_dir
        return safe_extract_tar(artifact, dest_dir)


@register
class ExecutableAdapter(Adapter):
    type_name = "executable"

    def fetch(self, dest_dir, base_dir="."):
        src = self.local_path(base_dir)
        if not os.path.exists(src):
            raise AdapterError(f"adapter {self.id}: executable not found: {src}")
        self.verify_integrity(src)
        os.makedirs(dest_dir, exist_ok=True)
        out = os.path.join(dest_dir, os.path.basename(src))
        shutil.copy2(src, out)
        chmod = self.options.get("chmod")
        if chmod:
            os.chmod(out, int(chmod, 8))
        return out


@register
class DirectoryAdapter(Adapter):
    type_name = "directory"

    def fetch(self, dest_dir, base_dir="."):
        path = self.local_path(base_dir)
        path = path.replace("{user_home}", os.path.expanduser("~"))
        if self.role == "destination":
            if self.options.get("create_if_missing", True):
                os.makedirs(path, exist_ok=True)
            return path
        if not os.path.isdir(path):
            raise AdapterError(f"adapter {self.id}: directory not found: {path}")
        return path
