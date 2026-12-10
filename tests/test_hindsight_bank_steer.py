import importlib.util
import json
import sys
import types

import pytest
from pathlib import Path

spec = importlib.util.spec_from_file_location("steer", Path(__file__).parents[1] / "scripts/hindsight-bank-steer.py")
steer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(steer)


def profile(tmp_path, name, **extra):
    folder = tmp_path / "profiles" / name / "hindsight"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"bank_id": "agent", "api_url": "http://fake", "bank_mission": "mission", **extra}))


def test_states_and_no_writes(tmp_path):
    profile(tmp_path, "a", bank_id_template="project-{project}")
    for current, state in [(None, "missing"), ({"overrides": {}}, "empty"),
                           ({"overrides": {"reflect_mission": "other"}}, "kept"),
                           ({"overrides": {"reflect_mission": "mission"}}, "matching")]:
        calls = []
        def fake(method, url, key, body=None):
            calls.append((method, url))
            return current
        rows = steer.steer(tmp_path, apply=False, transport=fake)
        assert rows[0]["state"] == state
        assert len(calls) == 1 and calls[0][0] == "GET" and "/agent/config" in calls[0][1]


def test_missing_and_template(tmp_path):
    profile(tmp_path, "a")
    calls = []
    def fake(method, url, key, body=None):
        calls.append((method, body))
        return None if method == "GET" else {}
    assert steer.steer(tmp_path, apply=True, transport=fake)[0]["state"] == "missing"
    assert [c[0] for c in calls] == ["GET", "PUT", "PATCH"]
    manifest = {"bank": {"reflect_mission": "template"}}
    (tmp_path / "profiles/a/template.json").write_text(json.dumps(manifest))
    path = tmp_path / "profiles/a/hindsight/config.json"
    config = json.loads(path.read_text())
    config["bank_template"] = "template.json"
    path.write_text(json.dumps(config))
    calls.clear()
    steer.steer(tmp_path, apply=True, transport=fake)
    assert calls == [("GET", None), ("POST", manifest)]


def test_conflict_and_error(tmp_path):
    profile(tmp_path, "a")
    profile(tmp_path, "b", bank_mission="different")
    def fail(*args):
        raise OSError("offline")
    assert steer.steer(tmp_path, apply=True, transport=fail)[0]["state"] == "conflict"
    assert steer.steer(tmp_path, names=["a"], transport=fail)[0]["state"] == "conflict"
    (tmp_path / "profiles/b/hindsight/config.json").unlink()
    assert steer.steer(tmp_path, names=["a"], transport=fail)[0]["state"] == "error"


@pytest.fixture(autouse=True)
def fake_hermes(monkeypatch):
    # No actual Hermes installation, vault, profile, or network is used.
    for name in ("agent", "hermes_cli"):
        module = types.ModuleType(name)
        module.__path__ = []
        monkeypatch.setitem(sys.modules, name, module)
    loader = types.ModuleType("hermes_cli.env_loader")
    loader.hydrate_profile_secret_sources = lambda home: None
    scope = types.ModuleType("agent.secret_scope")
    scope.build_profile_secret_scope = lambda home: {"HINDSIGHT_API_KEY": (home / "secret").read_text()} if (home / "secret").exists() else {}
    guard = types.ModuleType("agent.op_ref_guard")
    guard.is_unresolved_op_ref = lambda value: value.startswith("op://")
    monkeypatch.setitem(sys.modules, loader.__name__, loader)
    monkeypatch.setitem(sys.modules, scope.__name__, scope)
    monkeypatch.setitem(sys.modules, guard.__name__, guard)


def test_profile_scoped_credentials(tmp_path, monkeypatch):
    profile(tmp_path, "a", bank_id="one")
    profile(tmp_path, "b", bank_id="two")
    (tmp_path / "profiles/a/secret").write_text("fake-a")
    (tmp_path / "profiles/b/secret").write_text("fake-b")
    monkeypatch.setenv("HINDSIGHT_API_KEY", "caller")
    calls = []
    steer.steer(tmp_path, transport=lambda method, url, key: calls.append((url, key)) or {"overrides": {}})
    assert [key for _, key in calls] == ["fake-a", "fake-b"]
    (tmp_path / "profiles/b/secret").unlink()
    assert steer.profile_key(tmp_path / "profiles/b", {}) == ""


def test_bad_template_shared_bank_cannot_write(tmp_path):
    profile(tmp_path, "a")
    profile(tmp_path, "b", bank_template="missing.json")
    calls = []
    rows = steer.steer(tmp_path, names=["a"], apply=True, transport=lambda *args: calls.append(args) or {"overrides": {}})
    assert rows[0]["state"] == "conflict"
    assert "b" in rows[0]["warning"]
    assert [c[0] for c in calls] == ["GET"]


def test_bad_template_keeps_existing_or_falls_back(tmp_path):
    profile(tmp_path, "a", bank_template="missing.json")
    calls = []
    def fake(method, url, key, body=None):
        calls.append((method, body))
        return {"overrides": {"reflect_mission": "existing"}} if method == "GET" else {}
    row = steer.steer(tmp_path, apply=True, transport=fake)[0]
    assert row["state"] == "kept" and row["warning"]
    assert [c[0] for c in calls] == ["GET"]
    calls.clear()
    def empty(method, url, key, body=None):
        calls.append((method, body))
        return {"overrides": {}} if method == "GET" else {}
    row = steer.steer(tmp_path, apply=True, transport=empty)[0]
    assert row["state"] == "empty" and row["warning"]
    assert calls == [("GET", None), ("PATCH", {"updates": {"reflect_mission": "mission"}})]
