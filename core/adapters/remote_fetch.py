"""Remote adapters: hf_bucket and https_archive.

Both are blocked unless network_policy.allow_internet is true, and then only
for hosts in network_policy.allowed_hosts. Downloaded bytes must pass
SHA-256 (when an expected hash is declared) and magic-byte checks: an HTML
error page returned with a success status is rejected.
"""
from __future__ import annotations

import os
import urllib.request
from urllib.parse import urlparse

from .base import Adapter, AdapterError, register

MAGIC = {
    ".gz": b"\x1f\x8b", ".tgz": b"\x1f\x8b",
    ".zip": b"PK\x03\x04", ".whl": b"PK\x03\x04",
}


def _guard_network(adapter, url):
    policy = adapter.bundle["network_policy"]
    if not policy.get("allow_internet"):
        raise AdapterError(
            f"adapter {adapter.id}: remote fetch blocked, network_policy.allow_internet is false")
    host = urlparse(url).hostname or ""
    allowed = policy.get("allowed_hosts", [])
    if allowed and host not in allowed:
        raise AdapterError(f"adapter {adapter.id}: host {host!r} not in allowed_hosts")
    return policy


def _check_magic(path):
    suffix = "".join(os.path.splitext(path)[1:]) or os.path.splitext(path)[1]
    ext = os.path.splitext(path)[1].lower()
    magic = MAGIC.get(ext)
    if magic is None:
        return
    with open(path, "rb") as fh:
        head = fh.read(16)
    if head.lstrip().lower().startswith((b"<!doctype", b"<html")):
        raise AdapterError(f"{path}: downloaded content is HTML, not an archive")
    if not head.startswith(magic):
        raise AdapterError(f"{path}: magic bytes do not match extension {ext}")


def download(adapter, url, dest_path):
    policy = _guard_network(adapter, url)
    headers = {}
    if adapter.spec.get("auth_mode") == "token_env_ref":
        token_var = adapter.options.get("token_var", "HF_TOKEN")
        token = os.environ.get(token_var)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        elif not adapter.bundle["lifecycle"].get("anonymous_read_fallback", True):
            raise AdapterError(f"adapter {adapter.id}: {token_var} not set and anonymous fallback is off")
    req = urllib.request.Request(url, headers=headers)
    tmp = dest_path + ".download_tmp"
    try:
        with urllib.request.urlopen(req, timeout=policy.get("timeout_seconds", 30)) as resp, open(tmp, "wb") as fh:
            while True:
                block = resp.read(1024 * 1024)
                if not block:
                    break
                fh.write(block)
        _check_magic(tmp)
        os.replace(tmp, dest_path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    adapter.verify_integrity(dest_path)
    return dest_path


def hf_bucket_file_url(uri, filename=None):
    """Map hf://buckets/<ns>/<name>/<path> to its public resolve URL."""
    if not uri.startswith("hf://buckets/"):
        raise AdapterError(f"not an hf bucket uri: {uri}")
    rest = uri[len("hf://buckets/"):]
    parts = rest.split("/", 2)
    if len(parts) < 2:
        raise AdapterError(f"malformed hf bucket uri: {uri}")
    namespace, name = parts[0], parts[1]
    path = parts[2] if len(parts) > 2 else ""
    if filename:
        path = (path.rstrip("/") + "/" + filename) if path else filename
    return f"https://huggingface.co/buckets/{namespace}/{name}/resolve/{path}"


@register
class HfBucketAdapter(Adapter):
    type_name = "hf_bucket"

    def file_url(self, filename=None):
        return hf_bucket_file_url(self.spec["uri"], filename)

    def fetch(self, dest_dir, base_dir=".", filename=None):
        if filename is None:
            raise AdapterError(f"adapter {self.id}: hf_bucket fetch requires a filename")
        os.makedirs(dest_dir, exist_ok=True)
        return download(self, self.file_url(filename), os.path.join(dest_dir, filename))


@register
class HttpsArchiveAdapter(Adapter):
    type_name = "https_archive"

    def fetch(self, dest_dir, base_dir="."):
        os.makedirs(dest_dir, exist_ok=True)
        name = os.path.basename(urlparse(self.spec["uri"]).path)
        return download(self, self.spec["uri"], os.path.join(dest_dir, name))
