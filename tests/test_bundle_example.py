"""Stdlib-only structural checks for the starter bundle against the schema SSOT.

Covers what the schema states declaratively without a JSON Schema engine:
required top-level keys, the schema_version const, adapter cross-references,
hash formats, and partition-policy bound consistency. Full JSON Schema
validation, when an engine is available, must also pass with zero errors.
"""
import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


class TestBundleExample(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = load("bundle.schema.json")
        cls.example = load("bundle.example.json")

    def test_required_keys_present_no_extras(self):
        props = set(self.schema["properties"])
        self.assertLessEqual(set(self.schema["required"]), set(self.example))
        self.assertLessEqual(set(self.example), props)

    def test_schema_version_const(self):
        const = self.schema["properties"]["schema_version"]["const"]
        self.assertEqual(self.example["schema_version"], const)

    def test_adapter_cross_references_resolve(self):
        adapters = set(self.example["adapters"])
        refs = [v["source_adapter"] for v in self.example["runtime"]["targets"].values()]
        refs += [v["source_adapter"] for v in self.example["uv"]["targets"].values()]
        refs.append(self.example["pip_fallback"]["wheel_adapter"])
        for route in self.example.get("install_routes", []):
            refs += [route["source"], route["destination"]]
        refs += self.example["lifecycle"]["mirror_priority"]
        for ref in refs:
            self.assertIn(ref, adapters)

    def test_hash_fields_are_sha256_hex(self):
        hashes = [v["sha256"] for v in self.example["runtime"]["targets"].values()]
        hashes += [v["sha256"] for v in self.example["uv"]["targets"].values()]
        hashes += [v["sha256"] for v in self.example["lockfiles"]["per_platform"].values()]
        hashes.append(self.example["pip_fallback"]["sha256"])
        for h in hashes:
            self.assertRegex(h, SHA256)

    def test_partition_bounds_consistent(self):
        pp = self.example["partition_policy"]
        self.assertLessEqual(pp["min_chunk_size_bytes"], pp["default_chunk_size_bytes"])
        self.assertLessEqual(pp["default_chunk_size_bytes"], pp["max_chunk_size_bytes"])
        self.assertIn(pp["chunk_size_mode"], ("auto", "fixed"))
        if pp["chunk_size_mode"] == "fixed":
            self.assertIsNotNone(pp["fixed_chunk_size_bytes"])

    def test_offline_invariants(self):
        np_ = self.example["network_policy"]
        self.assertIs(np_["offline_default"], True)
        self.assertIs(self.example["lifecycle"]["immutable_snapshots"], True)
        self.assertIs(self.example["install_policy"]["mutate_global_path"], False)


if __name__ == "__main__":
    unittest.main()
