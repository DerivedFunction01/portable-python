import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import bootstrap  # noqa: E402
from core import config_loader  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def bundle():
    return config_loader.load_config(os.path.join(ROOT, "bundle.example.json"))


def make_instance(root, b, snapshot_id, files=("a.txt",)):
    inst = bootstrap.instance_dir(root, b, snapshot_id)
    os.makedirs(inst, exist_ok=True)
    for name in files:
        with open(os.path.join(inst, name), "w") as fh:
            fh.write(f"content of {name} in {snapshot_id}")
    return inst


class TestBootstrapLifecycle(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = self.td.name
        self.b = bundle()

    def tearDown(self):
        self.td.cleanup()

    def _register(self, snapshot_id):
        inst = make_instance(self.root, self.b, snapshot_id)
        state = bootstrap.load_state(self.root, self.b)
        state["instances"][snapshot_id] = {
            "platform": "linux-x86_64", "runner": "uv", "config_hash": "x",
            "tracked": bootstrap.tracked_hashes(inst), "wheels": []}
        bootstrap.save_state(self.root, self.b, state)
        return inst

    def test_dry_run_plan(self):
        result = bootstrap.install(self.b, self.root, "linux-x86_64", ".", dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual(result["plan"]["runtime_adapter"], "runtime_linux_tarball")
        self.assertFalse(os.path.exists(os.path.join(self.root, "instances")))

    def test_downgrade_blocked(self):
        state = bootstrap.load_state(self.root, self.b)
        state["active"] = "20270101T0000Z-r9"
        bootstrap.save_state(self.root, self.b, state)
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.install(self.b, self.root, "linux-x86_64", ".", dry_run=True)

    def test_flip_pointer_and_rollback(self):
        older, newer = "20260101T0000Z-r1", self.b["snapshot_id"]
        self._register(older)
        self._register(newer)
        state = bootstrap.load_state(self.root, self.b)
        state["active"] = newer
        state["instances"] = {k: v for k, v in state["instances"].items()}
        bootstrap.save_state(self.root, self.b, state)
        self.b.data["lifecycle"]["rollback_to"] = older
        result = bootstrap.rollback(self.b, self.root)
        self.assertEqual(result["rolled_back_to"], older)
        pointer = os.path.join(self.root, "instances", self.b["bundle_id"], "current")
        self.assertEqual(os.path.realpath(pointer), os.path.realpath(bootstrap.instance_dir(self.root, self.b, older)))

    def test_drift_detected(self):
        snapshot_id = self.b["snapshot_id"]
        inst = self._register(snapshot_id)
        self.assertEqual(bootstrap.check_drift(self.root, self.b, snapshot_id), [])
        with open(os.path.join(inst, "a.txt"), "w") as fh:
            fh.write("user edit")
        self.assertEqual(bootstrap.check_drift(self.root, self.b, snapshot_id), ["a.txt"])

    def test_uninstall_refuses_active(self):
        snapshot_id = self.b["snapshot_id"]
        self._register(snapshot_id)
        state = bootstrap.load_state(self.root, self.b)
        state["active"] = snapshot_id
        bootstrap.save_state(self.root, self.b, state)
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.uninstall(self.b, self.root)
        result = bootstrap.uninstall(self.b, self.root, dry_run=True)
        self.assertTrue(result["dry_run"])

    def test_uninstall_preserves_user_data(self):
        snapshot_id = "20260101T0000Z-r1"
        inst = self._register(snapshot_id)
        os.makedirs(os.path.join(inst, "user_data"))
        with open(os.path.join(inst, "user_data", "notes.txt"), "w") as fh:
            fh.write("keep me")
        result = bootstrap.uninstall(self.b, self.root, snapshot_id=snapshot_id)
        self.assertIn("user_data", result["preserved"])
        self.assertFalse(os.path.exists(inst))

    def test_stale_lock_recovered_live_lock_refused(self):
        snapshot_id = self.b["snapshot_id"]
        lock_dir = os.path.join(self.root, "instances", self.b["bundle_id"], ".locks")
        os.makedirs(lock_dir)
        lock_path = os.path.join(lock_dir, f"{snapshot_id}.lock.json")
        with open(lock_path, "w") as fh:
            json.dump({"pid": 999999, "created": time.time() - 100000, "snapshot_id": snapshot_id}, fh)
        acquired = bootstrap.acquire_lock(self.root, self.b, snapshot_id)
        bootstrap.release_lock(acquired)
        with open(lock_path, "w") as fh:
            json.dump({"pid": os.getpid(), "created": time.time(), "snapshot_id": snapshot_id}, fh)
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.acquire_lock(self.root, self.b, snapshot_id)
        os.remove(lock_path)


if __name__ == "__main__":
    unittest.main()
