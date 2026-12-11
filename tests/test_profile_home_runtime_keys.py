"""HERMES-19: the runtime's per-home bookkeeping keys survive a render and are not drift."""
import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hpc_runtime_keys", ROOT / "scripts" / "hermes-profile-config.py")
r = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r)


def test_home_runtime_keys_come_from_the_home():
    expected = {"model": "x", "_left_core_installed": ["a"]}
    current = {"model": "old", "_left_core_installed": ["a", "google"], "_default_plugins_installed": ["p"]}
    out = r.keep_home_runtime_state(expected, current)
    assert out == {"model": "x", "_left_core_installed": ["a", "google"], "_default_plugins_installed": ["p"]}
    assert r.keep_home_runtime_state(expected, {"model": "y"}) == expected


def test_write_generated_keeps_the_home_record(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({"model": "old", "_left_core_installed": ["google"]}))
    r.write_generated(path, {"model": "new", "_left_core_installed": []})
    written = yaml.safe_load(path.read_text())
    assert written == {"model": "new", "_left_core_installed": ["google"]}
