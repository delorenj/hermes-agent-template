"""A delta that replaces a base mapping with a list or scalar breaks the whole profile.

2026-12-06: delonet-director's delta wrote `plugins: [deterministic-telegram-tts]` over the base
`plugins: {enabled: [...], entries: {...}}`. The render succeeded, Hermes then refused the profile
("plugins must be a mapping") and the gateway skipped it. The renderer now refuses that shape at
render time and points at list_patches, which is how a delta adds to a base list.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("hermes_profile_config", ROOT / "scripts/hermes-profile-config.py")
hpc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hpc)

BASE = {"plugins": {"enabled": ["a", "b"], "entries": {"a": {"x": 1}}}, "model": {"default": "m"}}


def test_list_over_a_base_mapping_is_refused_with_the_key_path():
    with pytest.raises(ValueError, match=r"base mapping plugins with a list.*list_patches"):
        hpc.deep_merge(BASE, {"plugins": ["c"]})


def test_scalar_over_a_nested_base_mapping_is_refused():
    with pytest.raises(ValueError, match=r"plugins\.entries\.a"):
        hpc.deep_merge(BASE, {"plugins": {"entries": {"a": "on"}}})


def test_none_over_a_mapping_still_keeps_the_base():
    assert hpc.deep_merge(BASE, {"plugins": None})["plugins"] == BASE["plugins"]


def test_list_patch_is_the_supported_way_to_add_a_plugin():
    out = hpc.deep_merge(BASE, {"x-pjangler-merge": {"list_patches": {"plugins.enabled": {"add": ["c"]}}}})
    assert out["plugins"]["enabled"] == ["a", "b", "c"]
    assert out["plugins"]["entries"] == {"a": {"x": 1}}


def test_new_keys_and_list_over_list_still_replace():
    out = hpc.deep_merge({"l": [1], "m": {}}, {"l": [2], "n": [3]})
    assert out["l"] == [2] and out["n"] == [3]
