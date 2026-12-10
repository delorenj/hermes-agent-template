"""memory-recall: first-turn memory for every non-specialist desk, one shared token budget."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

PROFILE_RENDERER = Path(__file__).resolve().parents[1] / "scripts" / "hermes-profile-config.py"


def _fleet(tmp_path: Path, banks: list[str], toml: str | None = None) -> tuple[Path, dict]:
    home = tmp_path / "home"
    fleet = home / ".hermes"
    (fleet / "profiles").mkdir(parents=True)
    (fleet / "config.yaml").write_text("operator: {}\n", encoding="utf-8")
    banks_file = tmp_path / "banks.txt"
    banks_file.write_text("\n".join(banks) + "\n", encoding="utf-8")
    config_toml = tmp_path / "template-config.toml"
    config_toml.write_text(toml or "", encoding="utf-8")
    fake_steer = tmp_path / "fake-steer.py"
    fake_steer.write_text("pass\n")
    env = os.environ.copy()
    env.update(HOME=str(home), HERMES_FLEET_HOME=str(fleet), HINDSIGHT_BANKS_FILE=str(banks_file),
               HINDSIGHT_STEER_SCRIPT=str(fake_steer), HERMES_TEMPLATE_CONFIG=str(config_toml))
    env.pop("HERMES_AGENTS_REGISTRY", None)
    return fleet, env


def _desk(fleet: Path, name: str, bank_id: str | None = None, specialist: bool = False, **extra) -> Path:
    desk = fleet / "profiles" / name
    (desk / "hindsight").mkdir(parents=True)
    pin = desk / "hindsight" / "config.json"
    pin.write_text(json.dumps({"bank_id": bank_id or f"agent-{name}", **extra}) + "\n", encoding="utf-8")
    if specialist:
        (desk / "specialist-projection.json").write_text("{}", encoding="utf-8")
    return pin


def _registry(fleet: Path, agents: dict) -> None:
    (fleet / "agents-registry.yaml").write_text(yaml.safe_dump({"agents": agents}), encoding="utf-8")


def _run(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(PROFILE_RENDERER), "memory-recall", *args],
                          env=env, text=True, capture_output=True, check=False)


def test_pm_gets_recall_sync_project_bank_and_shared_budget(tmp_path: Path) -> None:
    fleet, env = _fleet(tmp_path, ["agent-flume-pm", "flume", "33GOD", "HeyMa"])
    home = Path(env["HOME"])
    flume = home / "code" / "33GOD" / "flume"
    flume.mkdir(parents=True)
    pin = _desk(fleet, "flume-pm")
    _registry(fleet, {"flume-pm": {"role": "pm", "project_path": str(flume), "profile_name": "flume-pm"}})
    result = _run(env, "--profile", "flume-pm")
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(pin.read_text(encoding="utf-8"))
    assert payload["bank_id"] == "agent-flume-pm"
    assert payload["recall_sync"] is True
    assert payload["recall_additional_banks"] == ["flume", "33GOD"]
    assert payload["recall_max_tokens"] == 4096 // 3
    assert payload["bank_mission"].startswith("Long-term memory of ")
    assert pin.stat().st_mode & 0o777 == 0o600
    before = pin.read_bytes()
    again = _run(env, "--profile", "flume-pm")
    assert "changed 0" in again.stdout and pin.read_bytes() == before


def test_bank_case_is_preserved_and_unknown_banks_are_left_out(tmp_path: Path) -> None:
    fleet, env = _fleet(tmp_path, ["agent-heyma-pm", "HeyMa"])
    home = Path(env["HOME"])
    (home / "HeyMa").mkdir()
    (home / "code" / "storefront").mkdir(parents=True)
    heyma, store = _desk(fleet, "heyma-pm"), _desk(fleet, "storefront-pm")
    _registry(fleet, {
        "heyma-pm": {"role": "pm", "project_path": str(home / "HeyMa"), "profile_name": "heyma-pm"},
        "storefront-pm": {"role": "pm", "project_path": str(home / "code" / "storefront"), "profile_name": "storefront-pm"},
    })
    assert _run(env).returncode == 0
    assert json.loads(heyma.read_text())["recall_additional_banks"] == ["HeyMa"]
    unborn = json.loads(store.read_text())
    assert unborn["recall_additional_banks"] == [] and unborn["recall_max_tokens"] == 4096 and unborn["recall_sync"] is True


def test_specialists_are_left_to_the_flume_projection(tmp_path: Path) -> None:
    fleet, env = _fleet(tmp_path, ["agent-penny", "flume"])
    pin = _desk(fleet, "penny", specialist=True)
    before = pin.read_bytes()
    result = _run(env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "portable specialist" in result.stdout and pin.read_bytes() == before


def test_project_path_flag_serves_a_desk_the_registry_does_not_know_yet(tmp_path: Path) -> None:
    fleet, env = _fleet(tmp_path, ["agent-new-pm", "newrepo"])
    repo = Path(env["HOME"]) / "code" / "newrepo"
    repo.mkdir(parents=True)
    pin = _desk(fleet, "new-pm")
    assert _run(env, "--profile", "new-pm", "--project-path", str(repo)).returncode == 0
    assert json.loads(pin.read_text())["recall_additional_banks"] == ["newrepo"]
    assert _run(env, "--project-path", str(repo)).returncode != 0  # one checkout cannot serve every desk


def test_hand_written_mission_survives_and_check_flags_drift(tmp_path: Path) -> None:
    fleet, env = _fleet(tmp_path, ["agent-x-pm", "x"])
    repo = Path(env["HOME"]) / "code" / "x"
    repo.mkdir(parents=True)
    pin = _desk(fleet, "x-pm", bank_mission="Mine, not generated.")
    _registry(fleet, {"x-pm": {"role": "pm", "project_path": str(repo), "profile_name": "x-pm"}})
    assert _run(env, "--check").returncode == 1
    assert "bank_mission" not in json.loads(pin.read_text()) or json.loads(pin.read_text())["bank_mission"] == "Mine, not generated."
    assert _run(env).returncode == 0
    assert json.loads(pin.read_text())["bank_mission"] == "Mine, not generated."
    assert _run(env, "--check").returncode == 0


def test_token_budget_is_one_configurable_number(tmp_path: Path) -> None:
    fleet, env = _fleet(tmp_path, ["agent-x-pm", "x", "33GOD"],
                        toml="[hindsight]\nrecall_total_tokens = 3000\nrecall_floor_tokens = 900\n")
    repo = Path(env["HOME"]) / "code" / "33GOD" / "x"
    repo.mkdir(parents=True)
    pin = _desk(fleet, "x-pm")
    _registry(fleet, {"x-pm": {"role": "pm", "project_path": str(repo), "profile_name": "x-pm"}})
    assert _run(env).returncode == 0
    assert json.loads(pin.read_text())["recall_max_tokens"] == 1000  # 3000 // (1 + 2), above the 900 floor


def test_an_unreachable_bank_list_changes_nothing(tmp_path: Path) -> None:
    fleet, env = _fleet(tmp_path, [])
    pin = _desk(fleet, "x-pm")
    before = pin.read_bytes()
    env["HINDSIGHT_BANKS_FILE"] = str(tmp_path / "missing.txt")
    result = _run(env)
    assert result.returncode == 0 and pin.read_bytes() == before
    assert _run(env, "--check").returncode == 1


def test_semantic_relevance_floor_replaces_retired_reranker_floor_and_owner_floor_survives(tmp_path: Path) -> None:
    fleet, env = _fleet(tmp_path, ["agent-a-pm", "agent-b-pm", "agent-c-pm"])
    fresh = _desk(fleet, "a-pm")
    retired = _desk(fleet, "b-pm", recall_min_scores={"reranker": 0.1})
    owned = _desk(fleet, "c-pm", recall_min_scores={"semantic": 0.7})
    assert _run(env).returncode == 0
    assert json.loads(fresh.read_text())["recall_min_scores"] == {"semantic": 0.55}
    assert json.loads(retired.read_text())["recall_min_scores"] == {"semantic": 0.55}
    assert json.loads(owned.read_text())["recall_min_scores"] == {"semantic": 0.7}
