"""board-lease refuses an owner string in the lockfile slot (a stale lease named
"hermes:tolt-pm:tolt-311-review" was left at a repo root on 2026-12-04)."""
import json
import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "template" / ".scripts" / "board-lease.py"


def run(cwd, *args, env_extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_BOARD_LEASE")}
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, env=env,
                          capture_output=True, text=True)


def test_owner_in_lockfile_slot_is_refused_and_writes_nothing(tmp_path):
    for owner in ("hermes:tolt-pm:tolt-311-review", "claude:job", "interactive"):
        r = run(tmp_path, "acquire", owner)
        assert r.returncode == 2, r
        assert "owner, not a lock path" in r.stderr
    assert list(tmp_path.iterdir()) == []


def test_owner_in_lockfile_slot_uses_exported_lease_path(tmp_path):
    lock = tmp_path / "runtime" / "wip-driver.lock"
    lock.parent.mkdir()
    r = run(tmp_path, "acquire", "hermes:pm:t1", env_extra={"HERMES_BOARD_LEASE_PATH": str(lock)})
    assert r.returncode == 0, r
    assert json.loads(lock.read_text())["owner"] == "hermes:pm:t1"
    assert not (tmp_path / "hermes:pm:t1").exists()


def test_normal_lock_paths_still_work(tmp_path):
    r = run(tmp_path, "acquire", "wip-driver.lock", "hermes:pm:t1")
    assert r.returncode == 0, r
    assert run(tmp_path, "release", "wip-driver.lock", "hermes:pm:t1").returncode == 0
