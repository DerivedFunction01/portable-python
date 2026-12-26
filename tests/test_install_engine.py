import hashlib
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from core import install_engine  # noqa: E402


def build_wheel(wheelhouse, name="demopkg", version="1.0.0"):
    distinfo = f"{name}-{version}.dist-info"
    files = {
        f"{name}/__init__.py": f'__version__ = "{version}"\nVALUE = 42\n',
        f"{distinfo}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
        f"{distinfo}/WHEEL": "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{distinfo}/RECORD": "",
    }
    path = os.path.join(wheelhouse, f"{name}-{version}-py3-none-any.whl")
    with zipfile.ZipFile(path, "w") as zf:
        for arc, data in files.items():
            zf.writestr(arc, data)
    return path


class TestInstallEngine(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.wheelhouse = os.path.join(self.td.name, "wheelhouse")
        os.makedirs(self.wheelhouse)
        self.wheel = build_wheel(self.wheelhouse)
        self.digest = install_engine.sha256_file(self.wheel)
        self.lockfile = os.path.join(self.td.name, "requirements.lock")
        with open(self.lockfile, "w") as fh:
            fh.write(f"demopkg==1.0.0 \\\n    --hash=sha256:{self.digest}\n")

    def tearDown(self):
        self.td.cleanup()

    def test_parse_and_verify(self):
        entries = install_engine.parse_lockfile(self.lockfile)
        self.assertEqual(entries[0]["name"], "demopkg")
        resolved = install_engine.verify_wheelhouse(self.wheelhouse, entries)
        self.assertIn("demopkg", resolved)

    def test_hash_mismatch_aborts(self):
        with open(self.lockfile, "w") as fh:
            fh.write("demopkg==1.0.0 \\\n    --hash=sha256:" + "0" * 64 + "\n")
        entries = install_engine.parse_lockfile(self.lockfile)
        with self.assertRaises(install_engine.InstallError):
            install_engine.verify_wheelhouse(self.wheelhouse, entries)

    def test_missing_wheel_aborts(self):
        entries = install_engine.parse_lockfile(self.lockfile)
        entries.append({"name": "ghost", "version": "9.9", "hashes": ["0" * 64]})
        with self.assertRaises(install_engine.InstallError):
            install_engine.verify_wheelhouse(self.wheelhouse, entries)

    def test_unpinned_entry_rejected(self):
        with open(self.lockfile, "w") as fh:
            fh.write("demopkg==1.0.0\n")
        with self.assertRaises(install_engine.InstallError):
            install_engine.parse_lockfile(self.lockfile)

    def test_pip_fallback_installs_offline(self):
        target = os.path.join(self.td.name, "target")
        runner = install_engine.install(sys.executable, self.lockfile, self.wheelhouse,
                                        uv_exe=None, target_dir=target, use_fallback=True)
        self.assertEqual(runner, "pip-fallback")
        sys.path.insert(0, target)
        try:
            import demopkg
            self.assertEqual(demopkg.VALUE, 42)
        finally:
            sys.path.remove(target)
            sys.modules.pop("demopkg", None)

    def test_prune_unreferenced(self):
        keep = {os.path.basename(self.wheel)}
        extra = build_wheel(self.wheelhouse, name="orphan", version="0.1")
        removed = install_engine.prune_unreferenced(self.wheelhouse, keep)
        self.assertEqual(removed, [os.path.basename(extra)])
        self.assertTrue(os.path.exists(self.wheel))


if __name__ == "__main__":
    unittest.main()
