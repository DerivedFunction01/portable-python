import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import archive_parts  # noqa: E402
from core import config_loader  # noqa: E402
from core.adapters import get_adapter  # noqa: E402
from core.adapters.base import AdapterError  # noqa: E402
from core.adapters.local_io import safe_extract_tar, safe_extract_zip  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def bundle():
    return config_loader.load_config(os.path.join(ROOT, "bundle.example.json"))


class TestAdapters(unittest.TestCase):
    def test_traversal_zip_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "bad.zip")
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("../escape.txt", "x")
            with self.assertRaises(AdapterError):
                safe_extract_zip(path, os.path.join(td, "out"))

    def test_case_collision_zip_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "case.zip")
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("A.txt", "1")
                zf.writestr("a.txt", "2")
            with self.assertRaises(AdapterError):
                safe_extract_zip(path, os.path.join(td, "out"), case_fold_check=True)

    def test_traversal_tar_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "bad.tar.gz")
            with tarfile.open(path, "w:gz") as tf:
                info = tarfile.TarInfo("/etc/passwd")
                data = b"x"
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            with self.assertRaises(AdapterError):
                safe_extract_tar(path, os.path.join(td, "out"))

    def test_internal_relative_symlink_allowed_escaping_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            good = os.path.join(td, "good.tar.gz")
            with tarfile.open(good, "w:gz") as tf:
                data = b"target"
                info = tarfile.TarInfo("pkg/a/real.txt")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
                link = tarfile.TarInfo("pkg/b/link.txt")
                link.type = tarfile.SYMTYPE
                link.linkname = "../a/real.txt"
                tf.addfile(link)
            out = safe_extract_tar(good, os.path.join(td, "out-good"))
            self.assertTrue(os.path.islink(os.path.join(out, "pkg", "b", "link.txt")))
            bad = os.path.join(td, "bad.tar.gz")
            with tarfile.open(bad, "w:gz") as tf:
                link = tarfile.TarInfo("pkg/link.txt")
                link.type = tarfile.SYMTYPE
                link.linkname = "../../etc/passwd"
                tf.addfile(link)
            with self.assertRaises(AdapterError):
                safe_extract_tar(bad, os.path.join(td, "out-bad"))

    def test_remote_blocked_offline(self):
        b = bundle()
        spec = {"type": "https_archive", "role": "source",
                "uri": "https://huggingface.co/x.tar.gz",
                "integrity": {"algorithm": "sha256", "required": False},
                "partitioned": False, "auth_mode": "none", "options": {}}
        adapter = get_adapter("remote_test", spec, b)
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(AdapterError):
                adapter.fetch(td)

    def test_config_only_adapter(self):
        b = bundle()
        with tempfile.TemporaryDirectory() as td:
            spec = {"type": "directory", "role": "destination", "path": os.path.join(td, "newdir"),
                    "integrity": {"algorithm": "sha256", "required": False},
                    "partitioned": False, "auth_mode": "none",
                    "options": {"create_if_missing": True}}
            adapter = get_adapter("mock_dest", spec, b)
            self.assertEqual(adapter.fetch(td), os.path.join(td, "newdir"))
            self.assertTrue(os.path.isdir(os.path.join(td, "newdir")))

    def test_partitioned_tarball_round_trip(self):
        b = bundle()
        with tempfile.TemporaryDirectory() as td:
            payload = os.path.join(td, "pkg")
            os.makedirs(payload)
            with open(os.path.join(payload, "hello.txt"), "w") as fh:
                fh.write("hello portable")
            tar_path = os.path.join(td, "pkg.tar.gz")
            with tarfile.open(tar_path, "w:gz") as tf:
                tf.add(payload, arcname="pkg")
            archive_parts.split_archive(tar_path, td, chunk_size=64)
            os.remove(tar_path)
            spec = {"type": "local_tarball", "role": "source", "path": tar_path,
                    "integrity": {"algorithm": "sha256", "required": False},
                    "partitioned": True, "auth_mode": "none", "options": {}}
            adapter = get_adapter("pkg", spec, b)
            out = os.path.join(td, "extracted")
            adapter.extract(out, td)
            with open(os.path.join(out, "pkg", "hello.txt")) as fh:
                self.assertEqual(fh.read(), "hello portable")


if __name__ == "__main__":
    unittest.main()
