"""hermes-upgrade.py: the pure parts of the weekly gated upstream update (tag selection,
conflict mapping, holds, candidate validity, dotted config helpers). The gates and the deploy
swap are proven by dry runs against a real candidate, not here."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("hermes_upgrade", ROOT / "scripts" / "hermes-upgrade.py")
hu = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hu)

DAY = 86400.0
NOW = 1_000_000_000.0


def tags(*pairs):
    return [{"name": n, "ts": NOW - age * DAY} for n, age in pairs]


def pick(ts, holds=(), ancestors=None, min_h=24):
    return hu.pick_tag(ts, NOW, min_h * 3600, list(holds), lambda n: ancestors is None or n in ancestors)


def test_pick_newest_settled_stable_tag():
    t, why = pick(tags(("v1.0.0", 3), ("v0.9.0", 10)))
    assert t["name"] == "v1.0.0"


def test_calver_and_prerelease_names():
    t, _ = pick(tags(("v2026.9.24", 5), ("v1.0.0-rc1", 1), ("nightly", 0.1)))
    assert t["name"] == "v2026.9.24"


def test_fresh_newest_tag_waits_instead_of_falling_back_to_an_older_one():
    # v1.0.0 is 6h old: the settling window. Taking v0.9.0 would walk backwards, so the week is a no-op.
    t, why = pick(tags(("v1.0.0", 0.25), ("v0.9.0", 10)))
    assert t is None and "settling window" in why


def test_newer_tag_inside_window_defers_everything():
    # v1.0.1 is 2h old: a patch release is landing, so even the settled v1.0.0 waits
    t, why = pick(tags(("v1.0.1", 0.08), ("v1.0.0", 3)))
    assert t is None and "settling window" in why


def test_held_tag_is_skipped_and_does_not_block_older():
    t, _ = pick(tags(("v1.0.0", 3), ("v0.9.0", 10)), holds=[{"tag": "v1.0.0"}])
    assert t["name"] == "v0.9.0"


def test_held_fresh_tag_does_not_trigger_the_window():
    t, _ = pick(tags(("v1.0.1", 0.05), ("v1.0.0", 3)), holds=[{"tag": "v1.0.1"}])
    assert t["name"] == "v1.0.0"


def test_tag_not_on_upstream_main_is_skipped():
    t, _ = pick(tags(("v1.1.0", 5), ("v1.0.0", 9)), ancestors={"v1.0.0"})
    assert t["name"] == "v1.0.0"


def test_nothing_eligible():
    t, why = pick(tags(("v1.0.0", 0.1)))
    assert t is None and why


def test_map_conflicts_by_path_dir_and_glob():
    rows = [
        {"id": "F1", "status": "retained", "paths": ["gateway/run.py", "gateway/platforms/"]},
        {"id": "F2", "status": "upstream-pr", "paths": ["tools/*.py"]},
        {"id": "F3", "status": "adopted-upstream", "paths": ["cli.py"]},
    ]
    m = hu.map_conflicts(["gateway/run.py", "gateway/platforms/slack.py", "tools/calls.py", "cli.py", "x.py"], rows)
    assert m == {"gateway/run.py": ["F1"], "gateway/platforms/slack.py": ["F1"],
                 "tools/calls.py": ["F2"], "cli.py": [], "x.py": []}


def test_holds_need_reason_and_ticket(tmp_path, monkeypatch):
    monkeypatch.setattr(hu, "UPGRADE_DIR", tmp_path)
    (tmp_path / "hold.toml").write_text('[[hold]]\ntag = "v1.0.0"\nreason = "x"\n')
    with pytest.raises(SystemExit):
        hu.load_holds()
    (tmp_path / "hold.toml").write_text('[[hold]]\ntag = "v1.0.0"\nreason = "x"\nticket = "HERMES-1"\n')
    assert hu.load_holds()[0]["tag"] == "v1.0.0"


def test_shipped_hold_file_is_valid():
    hu.load_holds()  # the committed template must parse


def test_dotted_helpers_round_trip():
    d: dict = {}
    hu.dotted_set(d, "delegation.max_iterations", 250)
    hu.dotted_set(d, "delegation.x.y", 1)
    assert hu.dotted_get(d, "delegation.max_iterations") == 250
    assert hu.dotted_get(d, "delegation.nope", "dflt") == "dflt"
    assert hu.flatten(d) == {"delegation.max_iterations": 250, "delegation.x.y": 1}


def test_soak_drift_classifier_splits_deploy_related_from_standing_drift():
    lines = [
        "INFO fine",
        "DRIFT 53 desk(s) lack first-turn memory (a, b): run memory-recall",
        "DRIFT the running gateway booted from a4a2182820 but the install is at 382e937c49 (restart)",
        "DRIFT fleet-sync: 181 drift items on 51 desks (2 MANUAL)",
        "DRIFT install is DETACHED at abc",
    ]
    related, other = hu.classify_drift(lines)
    assert len(related) == 2 and "booted from" in related[0] and "DETACHED" in related[1]
    assert len(other) == 2


def test_failed_files_ignores_the_progress_counters():
    text = (
        "[  0.0% |     0/~3 | ✓0 | ✗0] ✓ tests/conftest.py (19.4s)\n"
        "[ 18.9% |   191/~1013 | ✓207 | ✗  0] ✗ tests/hermes_cli/test_x.py (1e, 59.5s)\n"
        "[ 20.0% |   200/~1013 | ✓207 | ✗  1] ✓ tests/agent/test_ok.py (3✓, 4.0s)\n"
        "[ 22.5% |   228/~1013 | ✓207 | ✗  1] ✗ tests/agent/test_y.py (1✓ 2✗, 61.5s)\n"
    )
    assert hu.failed_files(text) == ["tests/agent/test_y.py", "tests/hermes_cli/test_x.py"]


def test_failed_ids_see_a_test_failure_behind_a_collection_error():
    cand = "  FAILED tests/agent/test_a.py::test_one - boom\n  ERROR tests/x/test_b.py\n"
    base = "  ERROR tests/agent/test_a.py\n  ERROR tests/x/test_b.py\n"
    new = set(hu.failed_ids(cand)) - set(hu.failed_ids(base))
    assert new == {"tests/agent/test_a.py::test_one"}


def git(path, *args):
    r = subprocess.run(["git", "-C", str(path), *args], text=True, capture_output=True, check=True)
    return r.stdout.strip()


def commit(path, name):
    (path / name).write_text(name)
    git(path, "add", name)
    git(path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", name)
    return git(path, "rev-parse", "HEAD")


def test_candidate_is_current_accepts_linear_followups_and_rejects_stale(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    base = commit(tmp_path, "base")
    git(tmp_path, "checkout", "-q", "-b", "up")
    tag = commit(tmp_path, "up1")
    git(tmp_path, "checkout", "-q", "main")
    fork = commit(tmp_path, "fork1")
    git(tmp_path, "checkout", "-q", "-b", "cand")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "--no-ff", "-m", "m", tag)
    g = hu.Git(tmp_path)
    assert hu.candidate_is_current(g, "cand", fork, tag)
    commit(tmp_path, "inventory-fix")  # a resolver's follow-up commit keeps it current
    assert hu.candidate_is_current(g, "cand", fork, tag)
    fork2 = commit_on(tmp_path, "main", "fork2")  # fork main moved: the candidate is stale
    assert not hu.candidate_is_current(g, "cand", fork2, tag)
    assert base


def commit_on(path, branch, name):
    git(path, "checkout", "-q", branch)
    return commit(path, name)


def test_carry_candidate_moves_a_superseded_resolution_onto_the_new_fork_main(tmp_path, monkeypatch):
    """HERMES-17: a fork commit landing after a resolution must not throw the resolution away."""
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(k, v)
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "shared.txt").write_text("base\n")
    git(repo, "add", "shared.txt")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "up")
    (repo / "shared.txt").write_text("upstream\n")
    git(repo, "commit", "-qam", "up")
    tag = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    (repo / "shared.txt").write_text("fork\n")
    git(repo, "commit", "-qam", "fork")
    old_main = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "-b", "cand")
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "--no-ff", "-m", "m", tag], capture_output=True)
    (repo / "shared.txt").write_text("fork on upstream\n")  # the resolver's conflict resolution
    git(repo, "commit", "-qam", "resolved merge")
    commit(repo, "followup")
    new_main = commit_on(repo, "main", "landed-later")
    g = hu.Git(repo)
    assert not hu.candidate_is_current(g, "cand", new_main, tag)

    monkeypatch.setattr(hu, "STATE", tmp_path / "state")
    run = type("R", (), {"id": "t", "log": staticmethod(lambda m: None)})()
    ref = hu.carry_candidate(g, run, "cand", new_main, tag, tag, push=False)
    assert ref == hu.CARRY_BRANCH
    assert hu.candidate_is_current(g, ref, new_main, tag)
    assert git(repo, "show", f"{ref}:shared.txt") == "fork on upstream"  # resolution kept
    assert git(repo, "show", f"{ref}:landed-later") == "landed-later"  # new fork commit carried
    assert git(repo, "show", f"{ref}:followup") == "followup"  # follow-up replayed
    assert old_main


def test_carry_candidate_gives_up_when_new_fork_commits_conflict(tmp_path, monkeypatch):
    for k, v in {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                 "GIT_COMMITTER_EMAIL": "t@t"}.items():
        monkeypatch.setenv(k, v)
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "shared.txt").write_text("base\n")
    git(repo, "add", "shared.txt")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "up")
    (repo / "shared.txt").write_text("upstream\n")
    git(repo, "commit", "-qam", "up")
    tag = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    git(repo, "checkout", "-q", "-b", "cand")
    git(repo, "merge", "-q", "--no-ff", "-m", "m", tag)
    git(repo, "checkout", "-q", "main")
    (repo / "shared.txt").write_text("fork rewrote it\n")
    git(repo, "commit", "-qam", "fork")
    new_main = git(repo, "rev-parse", "HEAD")
    monkeypatch.setattr(hu, "STATE", tmp_path / "state")
    run = type("R", (), {"id": "t", "log": staticmethod(lambda m: None)})()
    assert hu.carry_candidate(hu.Git(repo), run, "cand", new_main, tag, tag, push=False) is None


def test_resolvable_plugins_reads_catalog_and_bundled_names(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    (tmp_path / "plugin-catalog").mkdir()
    (tmp_path / "plugin-catalog" / "google.yaml").write_text("name: google\n")
    (tmp_path / "plugins" / "model-providers" / "fal").mkdir(parents=True)
    (tmp_path / "plugins" / "model-providers" / "fal" / "plugin.yaml").write_text('name: "fal"\n')
    git(tmp_path, "add", "-A")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
    assert hu.resolvable_plugins(hu.Git(tmp_path), "HEAD") == {"google", "fal"}


def test_catalog_convergence_snapshots_and_restores(tmp_path, monkeypatch):
    home = tmp_path / "home"
    plugin = home / "profiles/a/plugins/example"
    plugin.mkdir(parents=True)
    (plugin / "plugin.yaml").write_text("version: old\n")
    metadata = plugin.parent / ".install-metadata.json"
    records = {"example": {"pinned": True, "revision": "old", "catalog": {"name": "example"}},
               "custom": {"pinned": False, "revision": "old", "catalog": {"name": "custom"}}}
    metadata.write_text(json.dumps(records))
    (plugin.parent / "custom").mkdir()
    monkeypatch.setattr(hu, "HERMES_HOME", home)
    monkeypatch.setattr(hu, "INSTALL", tmp_path / "install")
    monkeypatch.setattr(hu, "live_python", lambda: Path("/fake/python"))
    class FakeGit:
        def __call__(self, *args, **kwargs):
            return "sha: new\nrepo: https://example.com/repo.git\nsubdir: example\n"
    monkeypatch.setattr(hu, "Git", lambda path: FakeGit())
    monkeypatch.setattr(hu, "preflight_plugin", lambda row: None)
    rows = hu.catalog_skew(FakeGit(), "HEAD")
    assert len(rows) == 1 and rows[0]["installed"] == "old"
    calls = []
    def fake_sh(args, **kw):
        calls.append((args, kw))
        (plugin / "plugin.yaml").write_text("version: new\n")
        records["example"].update(revision="new", source="https://example.com/repo.git#example",
                                  catalog={"name": "example", "repo": "https://example.com/repo.git", "sha": "new"})
        metadata.write_text(json.dumps(records))
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(hu, "sh", fake_sh)
    snap = tmp_path / "snap"
    hu.converge_plugins(rows, snap)
    assert "https://example.com/repo.git#example" in calls[0][0][-1]
    assert calls[0][1]["env"]["HERMES_HOME"] == str(home / "profiles/a")
    hu.restore_plugins(snap)
    assert (plugin / "plugin.yaml").read_text() == "version: old\n"
    assert json.loads(metadata.read_text())["example"]["revision"] == "old"


def test_partial_plugin_snapshot_is_never_restored(tmp_path, monkeypatch):
    home = tmp_path / "home"
    plugin = home / "plugins/example"
    plugin.mkdir(parents=True)
    (plugin / "original").write_text("safe")
    monkeypatch.setattr(hu, "HERMES_HOME", home)
    def broken_copy(source, target, **kwargs):
        target.mkdir()
        (target / "partial").write_text("incomplete")
        raise OSError("copy failed")
    monkeypatch.setattr(hu.shutil, "copytree", broken_copy)
    snap = tmp_path / "snap"
    with pytest.raises(OSError):
        hu.snapshot_plugins(snap, [{"path": plugin, "home": home}])
    hu.restore_plugins(snap)
    assert (plugin / "original").read_text() == "safe"
    assert not (plugin / "partial").exists()


def test_preflight_rejects_rename_without_install(tmp_path, monkeypatch):
    row = {"name": "example", "path": tmp_path / "old", "repo": "https://example.com/repo.git",
           "subdir": "plugin", "wanted": "a" * 40}
    def fake_sh(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, "name: new\n" if "show" in args else "", "")
    monkeypatch.setattr(hu, "sh", fake_sh)
    with pytest.raises(RuntimeError, match="refusing rename"):
        hu.preflight_plugin(row)


def test_plugins_dry_run_never_locks(monkeypatch):
    from argparse import Namespace
    monkeypatch.setattr(hu, "lock_or_exit", lambda: pytest.fail("dry run took lock"))
    monkeypatch.setattr(hu, "catalog_skew", lambda *args: [])
    assert hu.cmd_plugins(Namespace(ref=None, apply=False)) == 0


def test_g6_rejects_uninstalled_pin_and_excludes_tests(tmp_path, monkeypatch):
    monkeypatch.setattr(hu, "HERMES_HOME", tmp_path)
    monkeypatch.setattr(hu, "load_policy", lambda: {})
    monkeypatch.setattr(hu, "resolvable_plugins", lambda *a: set())
    root = tmp_path / "profiles/a/plugins/hindsight"
    root.mkdir(parents=True)
    (root / "plugin.yaml").write_text("version: 2\n")
    (root / ".hermes-catalog.json").write_text(json.dumps({"sha": "old"}))
    (root / "test_vocab.py").write_text("desired_key = 1\n")
    config = tmp_path / "profiles/a/hindsight/config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"desired_key": True}))
    class FakeGit:
        def __call__(self, *args, **kwargs):
            return "version: 2\nsha: new\n"
    ctx = {"g": FakeGit(), "tag": "v1", "candidate": "candidate"}
    ok, msg = hu.gate_g6(ctx)
    assert not ok and "not installed" in msg
    (root / ".hermes-catalog.json").write_text(json.dumps({"sha": "new"}))
    ok, msg = hu.gate_g6(ctx)
    assert not ok and "desired_key" in msg


def test_file_ticket_comments_when_the_key_was_filed_with_another_payload(monkeypatch):
    calls = []

    def fake_sh(cmd, **kw):
        calls.append(cmd)
        if cmd[1] == "task":
            return subprocess.CompletedProcess(cmd, 1, "", "pilot: the idempotency key is already used by HERMES-15 "
                                               "with a different payload (stored a, this request b)")
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(hu, "sh", fake_sh)
    run = type("R", (), {"log": staticmethod(lambda m: None)})()
    assert hu.file_ticket(run, "k", "title", "new evidence") == "HERMES-15"
    assert calls[-1][:3] == ["px", "comment", "HERMES-15"] and "new evidence" in calls[-1][-1]


def test_a_file_that_passes_on_retry_is_a_flake_not_a_failure():
    """Run 20261210T234358Z: two thread-timing tests failed attempt 1, passed the retry, and G2 still went red."""
    text = """  [ 50% | 1/2 | ✓1 | ✗ 0] ✓ tests/gateway/test_approval_reroute.py (11p, 40s)
  tests/gateway/test_approval_reroute.py
⚠ FLAKY: failed on attempt 1, passed on retry (attempt 2). Fix the flake — do not ignore this.
--- first-attempt output ---
FAILED tests/gateway/test_approval_reroute.py::test_denying_in_the_home_channel_still_denies
  [100% | 2/2 | ✓1 | ✗ 1] ✗ tests/pm/test_install_states_gc.py (7f, 18s)
FAILED tests/pm/test_install_states_gc.py::test_held_orphan_is_kept
"""
    failed = hu.failed_files(text)
    assert failed == ["tests/pm/test_install_states_gc.py"]
    ids, flaky = hu.split_flaky(hu.failed_ids(text), failed)
    assert ids == ["tests/pm/test_install_states_gc.py::test_held_orphan_is_kept"]
    assert flaky == ["tests/gateway/test_approval_reroute.py"]


def test_sh_kills_the_whole_process_group_on_timeout_and_keeps_the_log(tmp_path):
    """HERMES-19: a timed-out deploy step left no output, and its grandchildren could outlive it."""
    marker = tmp_path / "grandchild-alive"
    log = tmp_path / "step.log"
    script = f"echo started; (sleep 3; touch {marker}) & sleep 30"
    r = hu.sh(["bash", "-c", script], timeout=1, log=log)
    assert r.returncode == 124
    assert "started" in r.stdout and "started" in r.stderr  # the timeout names the last output
    time.sleep(4)
    assert not marker.exists(), "the backgrounded grandchild survived the timeout"


def test_sh_gives_commands_no_stdin():
    r = hu.sh(["bash", "-c", "read x && echo got-input || echo no-input"], timeout=10)
    assert r.stdout.strip() == "no-input"


def test_wait_checkout_free_waits_for_a_held_lock(tmp_path, monkeypatch):
    import fcntl
    import threading
    (tmp_path / ".git").mkdir()
    lock = tmp_path / ".git" / "hermes-update.lock"
    lock.write_text("4242\n")
    monkeypatch.setattr(hu, "INSTALL", tmp_path)
    run = type("R", (), {"log": staticmethod(lambda m: None)})()
    fh = open(lock)
    fcntl.flock(fh, fcntl.LOCK_EX)
    assert hu.wait_checkout_free(run, timeout=1) is False
    threading.Timer(1.0, fh.close).start()
    assert hu.wait_checkout_free(run, timeout=20) is True


def test_restart_gateway_judges_a_slow_boot_by_gateway_state(monkeypatch):
    """HERMES-19: the restart helper's clock ran out 74 s into the new gateway's boot."""
    monkeypatch.setattr(hu, "sh", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "restart did NOT complete"))
    states = iter([{"state": "starting", "code_sha": "new"}, {"state": "running", "code_sha": "new"}])
    monkeypatch.setattr(hu, "install_state", lambda: {"gateway": next(states)})
    monkeypatch.setattr(hu.time, "sleep", lambda s: None)
    run = type("R", (), {"log": staticmethod(lambda m: None)})()
    assert hu.restart_gateway(run, "r", expect_sha="new", boot_wait=60) is True


def test_soak_files_ticket_for_unmapped_fork_commit(monkeypatch, tmp_path):
    monkeypatch.setattr(hu, "STATE", tmp_path)
    monkeypatch.setattr(hu, "sh", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(hu, "classify_drift", lambda lines: ([], []))
    monkeypatch.setattr(hu, "Git", lambda p: p)
    monkeypatch.setattr(hu, "Run", lambda label: label)
    out = "FAIL unmapped fork commit f9eef185ee 'fix(telegram): voice'\nFAILED: 74 fork commits, 73 mapped"
    monkeypatch.setattr(hu, "run_inventory", lambda g, ref, up: (False, out))
    filed = []
    monkeypatch.setattr(hu, "file_ticket", lambda run, key, title, body: filed.append((key, body)) or "HERMES-1")
    assert hu.cmd_soak(None) == 1
    assert filed and filed[0][0] == "hermes-upgrade:inventory:f9eef185ee"
    assert "f9eef185ee" in filed[0][1]


def test_soak_clean_inventory_files_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(hu, "STATE", tmp_path)
    monkeypatch.setattr(hu, "sh", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(hu, "classify_drift", lambda lines: ([], []))
    monkeypatch.setattr(hu, "Git", lambda p: p)
    monkeypatch.setattr(hu, "run_inventory", lambda g, ref, up: (True, "OK: 75 fork commits, 75 mapped"))
    monkeypatch.setattr(hu, "file_ticket", lambda *a, **k: pytest.fail("no ticket expected"))
    assert hu.cmd_soak(None) == 0
