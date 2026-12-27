import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from core import install_engine  # noqa: E402

FAKE_PIP_MAIN = """
import json
import os
import sys
import zipfile


def _value(args, flag):
    return args[args.index(flag) + 1] if flag in args else None


def main():
    args = sys.argv[1:]
    record = os.environ.get("STUB_RECORD")
    if record:
        with open(record, "w") as fh:
            json.dump({"argv": args, "pip_no_index": os.environ.get("PIP_NO_INDEX")}, fh)
    if os.environ.get("STUB_FAIL"):
        print("fake pip failure", file=sys.stderr)
        return 1
    if not args or args[0] != "install":
        print("fake pip: unexpected invocation", file=sys.stderr)
        return 2
    links = _value(args, "--find-links")
    lockfile = _value(args, "-r")
    target = _value(args, "--target")
    names = []
    with open(lockfile) as fh:
        for line in fh:
            line = line.strip()
            if "==" in line:
                names.append(line.split("==")[0].strip())
    wheels = {}
    for entry in sorted(os.listdir(links)):
        for name in names:
            if entry.startswith(name + "-") and entry.endswith(".whl"):
                wheels[name] = os.path.join(links, entry)
    if len(wheels) != len(names):
        print("fake pip: wheel not found", file=sys.stderr)
        return 1
    os.makedirs(target, exist_ok=True)
    for path in wheels.values():
        with zipfile.ZipFile(path) as zf:
            zf.extractall(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
"""


def _pip_available():
    proc = subprocess.run(
        [sys.executable, "-m", "pip", "--version"], capture_output=True, check=False
    )
    return proc.returncode == 0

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

    def _fake_pip_dir(self):
        root = os.path.join(self.td.name, "fake-pip")
        pkg = os.path.join(root, "pip")
        os.makedirs(pkg)
        with open(os.path.join(pkg, "__init__.py"), "w") as fh:
            fh.write("")
        with open(os.path.join(pkg, "__main__.py"), "w") as fh:
            fh.write(FAKE_PIP_MAIN)
        return root

    def test_pip_fallback_installs_offline(self):
        target = os.path.join(self.td.name, "target")
        record = os.path.join(self.td.name, "pip-record.json")
        env = {"PYTHONPATH": self._fake_pip_dir(), "STUB_RECORD": record}
        with mock.patch.dict(os.environ, env):
            runner = install_engine.install(sys.executable, self.lockfile, self.wheelhouse,
                                            uv_exe=None, target_dir=target, use_fallback=True)
        self.assertEqual(runner, "pip-fallback")
        with open(record) as fh:
            seen = json.load(fh)
        self.assertEqual(seen["argv"][0], "install")
        for flag in ("--no-index", "--find-links", "--require-hashes", "-r", "--target"):
            self.assertIn(flag, seen["argv"])
        self.assertEqual(seen["pip_no_index"], "1")
        sys.path.insert(0, target)
        try:
            import demopkg
            self.assertEqual(demopkg.VALUE, 42)
        finally:
            sys.path.remove(target)
            sys.modules.pop("demopkg", None)

    def test_pip_fallback_failure_raises(self):
        target = os.path.join(self.td.name, "target")
        env = {"PYTHONPATH": self._fake_pip_dir(), "STUB_FAIL": "1"}
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(install_engine.InstallError):
                install_engine.install(sys.executable, self.lockfile, self.wheelhouse,
                                       uv_exe=None, target_dir=target, use_fallback=True)

    @unittest.skipUnless(_pip_available(), "no real pip in this interpreter")
    def test_pip_fallback_real_pip(self):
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
