import importlib.util
import json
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
