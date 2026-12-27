import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from core import config_loader  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")

def example():
    with open(os.path.join(ROOT, "bundle.example.json"), encoding="utf-8") as fh:
        return json.load(fh)

def load_data(data):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump(data, fh)
        path = fh.name
    try:
        return config_loader.load_config(path)
    finally:
        os.remove(path)

class TestConfigLoader(unittest.TestCase):
    def test_example_loads(self):
        bundle = config_loader.load_config(os.path.join(ROOT, "bundle.example.json"))
        self.assertEqual(bundle["schema_version"], "1.3.0")
        self.assertEqual(len(bundle.adapters), 7)

    def test_pool_example_loads(self):
        bundle = config_loader.load_config(os.path.join(ROOT, "bundle.pool.example.json"))
        self.assertEqual(bundle["schema_version"], "1.4.0")
        self.assertIn("linux-x86_64", bundle["pool"]["wheels"])

    def test_pool_requires_140(self):
        data = example()
        data["pool"] = {"bucket_uri": "hf://buckets/example-org/pool",
                        "wheels": {"linux-x86_64": [], "windows-x86_64": []}}
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_140_requires_pool(self):
        with open(os.path.join(ROOT, "bundle.pool.example.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        del data["pool"]
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_pool_missing_platform_fails(self):
        with open(os.path.join(ROOT, "bundle.pool.example.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        del data["pool"]["wheels"]["windows-x86_64"]
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_pool_duplicate_wheel_fails(self):
        with open(os.path.join(ROOT, "bundle.pool.example.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        data["pool"]["wheels"]["linux-x86_64"] *= 2
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_missing_adapter_ref_fails(self):
        data = example()
        data["runtime"]["targets"]["linux-x86_64"]["source_adapter"] = "nope"
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_bad_hash_format_fails(self):
        data = example()
        data["runtime"]["targets"]["linux-x86_64"]["sha256"] = "xyz"
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_chunk_above_max_fails(self):
        data = example()
        data["partition_policy"]["default_chunk_size_bytes"] = 600 * 1024 * 1024
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_wrong_schema_version_fails(self):
        data = example()
        data["schema_version"] = "1.2.0"
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_fixed_mode_requires_size(self):
        data = example()
        data["partition_policy"]["chunk_size_mode"] = "fixed"
        data["partition_policy"]["fixed_chunk_size_bytes"] = None
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_tombstoned_fails(self):
        data = example()
        data["lifecycle"]["status"] = "tombstoned"
        data["lifecycle"]["tombstone_reason"] = "retired"
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_unknown_field_fails(self):
        data = example()
        data["surprise"] = True
        with self.assertRaises(config_loader.ConfigError):
            load_data(data)

    def test_preflight_admin_path_rejected(self):
        bundle = config_loader.load_config(os.path.join(ROOT, "bundle.example.json"))
        with self.assertRaises(config_loader.ConfigError):
            config_loader.preflight(bundle, "/usr/local/portable-python")

if __name__ == "__main__":
    unittest.main()
