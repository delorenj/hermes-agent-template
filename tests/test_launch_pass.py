"""launch-pass.py: the repo-agnostic launch-mode driver every PM role ships.

px is mocked with a PATH shim: a tiny python script that serves `task list` / `task get` from a JSON
board file and appends every write verb to a log, so the tests prove what the driver sends to px
without a Plane board.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "template" / ".scripts"
DRIVER = SCRIPTS / "launch-pass.py"

DECL = """\
mode: launch
declared: 2026-11-17
source: "docs/launch.md, owner decision 2026-11-17"
finish_line: "Earshot is in the Play Store and a stranger can pay for it."   # comment
target_date: 2026-12-01
contract: [SPEC.md, docs/launch.md]
epic: EARS-1
cut_line:
  launch_critical: [EARS-2, EARS-3]
  after_launch:
    - EARS-4
"""

POLISH_DECL = """\
mode: polish
declared: 2026-11-27
source: "owner decision 2026-11-27"
epic: EARS-1
polish:
  focus: [ux, physics]
  qa: ["mise run qa:explore"]
  wip: 4
  cadence: "*/15 * * * *"
"""

SHIM = r'''#!__PY__
import json, os, sys
state = os.environ["PX_SHIM_STATE"]
args = sys.argv[1:]
_own = state + "/board-" + os.path.basename(os.getcwd()) + ".json"
with open(_own if os.path.exists(_own) else state + "/board.json") as f:
    board = json.load(f)
if args[:2] == ["task", "list"]:
    issues = [{"sequence_id": t["seq"], "state_name": t["state_name"], "state_group": t["state_group"], "name": t["name"]}
              for t in board["tickets"] if not t.get("unlisted")]  # unlisted: real, but outside the listing (off the epic)
    print(json.dumps({"ok": True, "board": board["board"], "issues": issues}))
elif args[:2] == ["task", "get"]:
    ref = args[2]
    if ref in os.environ.get("PX_SHIM_DEAD", "").split(","):  # always refused: a Plane that keeps answering 500
        print(json.dumps({"ok": False}))
        sys.exit(1)
    if os.environ.get("PX_SHIM_FLAKY") and not os.path.exists(state + "/seen-" + ref):
        open(state + "/seen-" + ref, "w").close()  # the first read of every ticket is refused, like a throttled Plane
        print(json.dumps({"ok": False}))
        sys.exit(1)
    import glob  # a read works from any scope: search every board file
    for t in [t for fn in sorted(glob.glob(state + "/board*.json")) for t in json.load(open(fn))["tickets"]]:
        if f"{board['board']}-{t['seq']}" == ref:
            print(json.dumps({"ticket": t}))
            break
    else:
        print(json.dumps({"ok": False}))
        sys.exit(1)
else:
    with open(state + "/writes.log", "a") as f:
        f.write(json.dumps(args) + "\n")
    with open(state + "/cwd.log", "a") as f:
        f.write(os.path.basename(os.getcwd()) + "\n")
    if os.environ.get("PX_SHIM_FAIL") == args[0]:
        print("px: boom", file=sys.stderr)
        sys.exit(1)
    if args[:2] == ["task", "create"]:
        cfile = state + "/create-count"
        n = (int(open(cfile).read()) if os.path.exists(cfile) else 98) + 1  # first create is EARS-99, then 100, ...
        open(cfile, "w").write(str(n))
        print(f"created EARS-{n} [" + args[args.index("--state") + 1] + "] " + args[2])
    else:
        print("ok " + " ".join(args[:3]))
'''


PUBLISH_STUB = r'''#!__PY__
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
site = Path(args[0])
with open(os.environ["PUBLISH_STUB_LOG"], "a") as f:
    f.write(json.dumps({"args": args, "files": sorted(p.name for p in site.iterdir())}) + "\n")
if os.environ.get("PUBLISH_STUB_FAIL"):
    print("publisher: boom", file=sys.stderr)
    sys.exit(1)
get = lambda k: args[args.index(k) + 1]
print("verified 2 objects")
print(f"https://s3.delo.sh/projects/{get('--project')}/{get('--date')}/{get('--name')}/index.html")
'''


def ticket(seq, lane="Backlog", group=None, pri="none", labels=(), comments=(), external=None, updated="2026-11-17T12:00:00+00:00",
           name=None, description=None, url=None):
    group = group or {"Backlog": "backlog", "Todo": "unstarted", "In Progress": "started", "Done": "completed", "Cancelled": "cancelled"}[lane]
    return {
        "seq": seq, "name": name or f"ticket {seq}", "state_name": lane, "state_group": group, "priority": pri,
        "label_names": list(labels), "comments": list(comments), "external_id": external,
        "created_at": "2026-11-10T12:00:00+00:00", "updated_at": updated,
        **({"description_text": description} if description else {}), **({"url": url} if url else {}),
    }


def comment(text, at):
    return {"id": at, "created_at": at, "text": text, "comment_html": f"<p>{text}</p>"}


class Repo:
    """A throwaway repo with one role dir that carries a copy of the shipped scripts."""

    def __init__(self, tmp_path, monkeypatch, declaration=DECL, tickets=None, project=None):
        self.root = tmp_path / "repo"
        self.role = self.root / "agents" / "hermes" / "pm"
        scripts = self.role / ".scripts"
        scripts.mkdir(parents=True)
        for name in ("launch-pass.py", "board-lease.py", "launch-pass.prompt.md", "polish-pass.prompt.md", "launch-dashboard.py"):
            (scripts / name).write_text((SCRIPTS / name).read_text())
        (scripts / "lib").mkdir()
        (scripts / "lib" / "launch-marketplaces.json").write_text((SCRIPTS / "lib" / "launch-marketplaces.json").read_text())
        (self.role / "role.yaml").write_text('agent_id: "demo-pm"\n')
        (self.role / "SOUL.md").write_text("# soul\n")
        (self.root / ".project.json").write_text(json.dumps(project or {"ticket_provider": {"identifier": "EARS"}}))
        if declaration is not None:
            (self.root / ".launch.yaml").write_text(declaration)
        self.state = tmp_path / "px-state"
        self.state.mkdir()
        self.set_board(tickets if tickets is not None else [])
        shim_dir = tmp_path / "bin"
        shim_dir.mkdir()
        px = shim_dir / "px"
        px.write_text(SHIM.replace("__PY__", sys.executable))
        px.chmod(0o755)
        self.publisher = tmp_path / "publish-stub.py"
        self.publisher.write_text(PUBLISH_STUB.replace("__PY__", sys.executable))
        self.publisher.chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{shim_dir}{os.pathsep}{os.environ['PATH']}",
            "PX_SHIM_STATE": str(self.state),
            "LAUNCH_DASHBOARD_PUBLISHER": str(self.publisher),
            "PUBLISH_STUB_LOG": str(self.state / "publish.log"),
            "LAUNCH_PASS_DATE": "2026-11-17",
            "LAUNCH_LEASE_WAIT": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.env.pop("HERMES_BOARD_LEASE_OWNER", None)
        self.env.pop("LAUNCH_REPO", None)
        self.env.pop("LAUNCH_PASS_MAX", None)
        self.env.pop("LAUNCH_PASS_NOW", None)
        self.env.pop("POLISH_SLOT_MINUTES", None)
        self.env.pop("HERMES_HOME", None)
        self.env.pop("HERMES_REAL_HOME", None)

    def set_board(self, tickets):
        (self.state / "board.json").write_text(json.dumps({"board": "EARS", "tickets": tickets}))

    def run(self, *args, **env):
        return subprocess.run(
            [sys.executable, str(self.role / ".scripts" / "launch-pass.py"), *args],
            capture_output=True, text=True, env={**self.env, **env}, cwd=str(self.root), timeout=60,
        )

    def plan(self, plan):
        path = self.role / "runtime" / "launch-pass.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(plan))
        return path

    def writes(self):
        log = self.state / "writes.log"
        return [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []


@pytest.fixture
def repo(tmp_path, monkeypatch):
    return Repo(tmp_path, monkeypatch, tickets=[
        ticket(2, "Todo", pri="high", labels=["lifecycle:triaged"]),
        ticket(3, "Backlog", pri="medium"),
        ticket(4, "Todo", pri="low"),
        ticket(5, "Backlog", pri="urgent", labels=["bug"]),
        ticket(6, "In Progress", labels=["agent:working"]),
    ])


# ---------------------------------------------------------------------------------- monitor

def test_monitor_without_a_declaration_is_exactly_develop(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration=None)
    out = r.run("--monitor")
    assert out.returncode == 0
    assert out.stdout == "launch-mode: develop\n"
    assert r.writes() == []


@pytest.mark.parametrize("declaration", ["mode: develop\ndeclared: 2026-11-17\n", "mode: steady\ndeclared: 2026-11-17\n",
                                         "mode: launch\n  broken: [\n", "::: not yaml", "finish_line: x\n"])
def test_monitor_develop_steady_or_unreadable_declaration_is_exactly_develop(tmp_path, monkeypatch, declaration):
    r = Repo(tmp_path, monkeypatch, declaration=declaration)
    assert r.run("--monitor").stdout == "launch-mode: develop\n"


def test_monitor_develop_never_calls_px(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration=None)
    (r.state / "board.json").unlink()  # a px call would crash the shim
    out = r.run("--monitor")
    assert out.stdout == "launch-mode: develop\n" and out.stderr == ""


def test_steady_is_a_legacy_alias_of_develop(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration="mode: steady\ndeclared: 2026-11-01\n")
    assert r.run("--monitor").stdout == "launch-mode: develop\n"
    d = json.loads(r.run("--check").stdout)
    assert d["mode"] == "develop" and d["active"] is False


def test_unknown_mode_reads_as_develop_and_is_reported(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration="mode: cruise\ndeclared: 2026-11-01\n")
    assert r.run("--monitor").stdout == "launch-mode: develop\n"
    assert r.run("--check").returncode == 1
    out = r.run("--brief").stdout
    assert "unknown mode 'cruise'" in out and "quiet: develop" in out


def test_monitor_is_deterministic_and_sorted(repo):
    first, second = repo.run("--monitor").stdout, repo.run("--monitor").stdout
    assert first == second
    lines = first.splitlines()
    assert lines[0] == "launch-mode: launch"
    assert lines[1] == "date 2026-11-17"
    assert lines[3:5] == ["epic EARS-1", "target 2026-12-01 (14d)"]
    refs = [l.split("|")[0] for l in lines if l.startswith("EARS-")]
    assert refs == sorted(refs, key=lambda r: int(r.split("-")[1])) == ["EARS-2", "EARS-3", "EARS-4", "EARS-5", "EARS-6"]
    assert "EARS-2|Todo|high|-|-|owner|cut:lc|-|owner-waiting:0|-" in lines
    assert "EARS-4|Todo|low|-|-|owner|cut:al|-|owner-waiting:0|-" in lines
    assert "EARS-5|Backlog|urgent|bug|-|owner|cut:-|launch-blocker|owner-waiting:0|-" in lines
    assert "off-cut-todo|EARS-4" in lines
    assert "cut-in-backlog|EARS-3" in lines


def test_monitor_changes_when_the_board_or_declaration_changes(repo):
    base = repo.run("--monitor").stdout
    repo.set_board([ticket(2, "Backlog", pri="high"), ticket(3, "Backlog")])
    assert repo.run("--monitor").stdout != base
    repo.set_board([ticket(2, "Todo", pri="high", labels=["lifecycle:triaged"])])
    before = repo.run("--monitor").stdout
    (repo.root / ".launch.yaml").write_text(DECL.replace("2026-12-01", "2026-12-08"))
    assert repo.run("--monitor").stdout != before


def _repo_monitor(repo, body):
    path = repo.role / ".scripts" / "launch-pass.repo-monitor"
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return path


def test_monitor_appends_the_repo_monitor_and_wakes_on_its_change(repo):
    base = repo.run("--monitor").stdout
    assert "repo|" not in base, "no repo monitor, no repo lines"
    _repo_monitor(repo, "echo 'gate cohort UNMET'; echo; echo 'review APPROVED'")
    lines = repo.run("--monitor").stdout.splitlines()
    assert lines[-2:] == ["repo|gate cohort UNMET", "repo|review APPROVED"], "blank lines dropped, each prefixed"
    first = repo.run("--monitor").stdout
    _repo_monitor(repo, "echo 'gate cohort PASS'; echo 'review APPROVED'")
    assert repo.run("--monitor").stdout != first, "an off-board change wakes the pass"
    assert "repo|gate cohort PASS" in repo.run("--brief").stdout, "the brief carries the same lines"


def test_a_failing_or_noisy_repo_monitor_is_one_fixed_line(repo):
    _repo_monitor(repo, "echo partial; exit 3")
    out = repo.run("--monitor")
    assert out.returncode == 0 and out.stdout.splitlines()[-1] == "repo|UNAVAILABLE" and "partial" not in out.stdout
    _repo_monitor(repo, "i=0; while [ $i -lt 45 ]; do echo line$i; i=$((i+1)); done")
    lines = [l for l in repo.run("--monitor").stdout.splitlines() if l.startswith("repo|")]
    assert len(lines) == 41 and lines[-1] == "repo|5 more line(s) dropped"


def test_monitor_flags_owner_comments_waiting_and_stale_claims(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[
        ticket(2, "Todo", comments=[comment("[pm] launch rank 1: x", "2026-11-16T10:00:00+00:00"), comment("please look", "2026-11-16T11:00:00+00:00")]),
        ticket(3, "In Progress", labels=["agent:working"], updated="2026-11-10T10:00:00+00:00"),
        ticket(4, "Todo", comments=[comment("[em] handled", "2026-11-16T11:00:00+00:00")]),
    ])
    lines = r.run("--monitor").stdout.splitlines()
    assert any(l.startswith("EARS-2|") and "owner-waiting:1" in l for l in lines)
    assert any(l.startswith("EARS-3|") and l.endswith("stale-claim") for l in lines)
    assert any(l.startswith("EARS-4|") and "owner-waiting:0" in l for l in lines)


def test_monitor_board_unavailable_is_one_fixed_line(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch)
    (r.state / "board.json").unlink()
    lines = r.run("--monitor").stdout.splitlines()
    assert lines[0] == "launch-mode: launch" and lines[-1] == "board UNAVAILABLE"


LIVE_DECL = """\
# a live app: launch history stays, the live block is the Holocene Live hub's data
mode: live
declared: 2026-11-17
live_since: 2026-11-20
finish_line: "A signed APK is downloadable."
epic: EARS-1
live:
  name: Earshot
  tagline: "Let your agents speak, without pressing play."
  store_url: https://store.automaticai.io/earshot/
  checkout:
    provider: stripe
    payment_link: plink_1UcrsBFb6MyEY1wppwmX0Gzz
    key_ref: "op://DeLoSecrets/a66hlehbsvi4xmf7nm2izkmhuy/API Secret"
  fulfilment:
    kind: manual-license-key
    promise_hours: 24
    outstanding_argv: ["uv", "run", "issuer.py", "--stripe-key-ref", "op://DeLoSecrets/x/API Secret", "outstanding"]
    reminder_candybar: earshot-paid-key-reminder
"""


def test_monitor_live_is_exactly_live_and_never_calls_px(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration=LIVE_DECL)
    (r.state / "board.json").unlink()  # a px call would crash the shim
    out = r.run("--monitor")
    assert out.returncode == 0 and out.stdout == "launch-mode: live\n" and out.stderr == ""
    assert r.run("--monitor").stdout == out.stdout  # unchanged snapshot: 0 tokens


def test_brief_live_has_no_finish_line_to_drive(tmp_path, monkeypatch):
    out = Repo(tmp_path, monkeypatch, declaration=LIVE_DECL).run("--brief")
    assert out.returncode == 0 and out.stdout.startswith("launch-mode: live\n") and "quiet: live" in out.stdout
    assert "# Snapshot" not in out.stdout


def test_apply_live_refuses_and_writes_nothing(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration=LIVE_DECL)
    r.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": "x"}]})
    out = r.run("--apply")
    assert out.returncode == 0 and "launch-mode: live: apply refused" in out.stdout
    assert r.writes() == []


def test_check_parses_the_live_block_three_levels_deep(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration=LIVE_DECL)
    spec = importlib.util.spec_from_file_location("launch_pass", DRIVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    data = mod.parse_yaml((r.root / ".launch.yaml").read_text())
    live = data["live"]
    assert live["name"] == "Earshot" and live["checkout"]["provider"] == "stripe"
    assert live["checkout"]["key_ref"] == "op://DeLoSecrets/a66hlehbsvi4xmf7nm2izkmhuy/API Secret"
    assert live["fulfilment"]["outstanding_argv"][-1] == "outstanding" and live["fulfilment"]["promise_hours"] == "24"
    decl = mod.load_declaration(r.root)
    assert decl["mode"] == "live" and decl["active"] is False and decl["live_since"] == "2026-11-20"
    assert mod.load_declaration(tmp_path / "nowhere")["mode"] == "develop"


# ---------------------------------------------------------------------------------- brief

def test_brief_develop_has_nothing_to_do(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration=None)
    out = r.run("--brief")
    assert out.returncode == 0 and out.stdout.startswith("launch-mode: develop\n") and "quiet: develop" in out.stdout


def test_brief_carries_declaration_snapshot_roadmap_and_schema(repo):
    out = repo.run("--brief").stdout
    for needle in ("# Launch pass: the pass contract", "finish_line:", "## Launch mode".replace("## ", ""), "# Snapshot",
                   "EARS-2|Todo|high", "NO ROADMAP YET", "launch-pass.json", '"op": "rank"', "--apply"):
        assert needle in out, needle
    (repo.role / "runtime").mkdir(exist_ok=True)
    (repo.role / "runtime" / "launch-roadmap.md").write_text("# roadmap\n- ship it\n")
    assert "- ship it" in repo.run("--brief").stdout


# ---------------------------------------------------------------------------------- apply

def test_apply_develop_refuses_and_writes_nothing(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration=None)
    r.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": "x"}]})
    out = r.run("--apply")
    assert out.returncode == 0 and "apply refused" in out.stdout
    assert r.writes() == []


def test_apply_refuses_disallowed_ops_and_bad_refs(repo):
    repo.plan({"writes": [
        {"op": "delete", "ref": "EARS-2"},
        {"op": "release", "ref": "EARS-2", "text": "x"},
        {"op": "claim", "ref": "EARS-2"},
        {"op": "comment", "ref": "../etc", "text": "x"},
        {"op": "comment", "ref": "OTHER-9", "text": "x"},
        {"op": "move", "ref": "EARS-3", "lane": "In Progress", "text": "x"},
        {"op": "move", "ref": "EARS-3", "lane": "Done", "text": "x"},
    ]})
    out = repo.run("--apply")
    assert out.returncode == 0
    assert repo.writes() == []
    assert out.stdout.count(": skip:") == 7
    assert "op not allowed" in out.stdout and "not on this board" in out.stdout


def test_apply_runs_every_allowed_op_through_px_with_tag(repo):
    repo.plan({"writes": [
        {"op": "comment", "ref": "EARS-2", "text": "launch-critical, keep on top"},
        {"op": "move", "ref": "EARS-3", "lane": "Todo", "text": "cut line item"},
        {"op": "close", "ref": "EARS-4", "text": "accepted: shipped in build 1.2.3"},
        {"op": "cancel", "ref": "EARS-5", "text": "not launch work"},
        {"op": "rank", "ref": "EARS-2", "rank": 1, "text": "gates the Play listing"},
        {"op": "link", "ref": "EARS-3", "other": "EARS-2", "blocks": True},
        {"op": "create", "title": "Write store listing", "description": "d", "labels": ["docs", "lifecycle:triaged"], "priority": "high", "state": "Todo", "key": "launch:listing"},
    ], "roadmap": "# r\n- one", "note": "n"})
    out = repo.run("--apply")
    assert out.returncode == 0, out.stdout + out.stderr
    w = repo.writes()
    assert w[0] == ["comment", "EARS-2", "-m", "[pm] launch-critical, keep on top"]
    assert w[1] == ["move", "EARS-3", "Todo", "-m", "[pm] cut line item"]
    assert w[2] == ["close", "EARS-4", "-m", "[pm] accepted: shipped in build 1.2.3"]
    assert w[3] == ["cancel", "EARS-5", "-m", "[pm] not launch work"]
    assert w[4] == ["comment", "EARS-2", "-m", "[pm] launch rank 1: gates the Play listing"]
    assert w[5] == ["link", "add", "EARS-3", "EARS-2", "--blocks"]
    assert w[6][:3] == ["task", "create", "Write store listing"]
    assert "-l" in w[6] and w[6][w[6].index("-l") + 1] == "docs"  # lifecycle: labels are dropped
    assert w[6][w[6].index("--idempotency-key") + 1] == "launch:listing"
    assert w[6][w[6].index("--idempotency-source") + 1] == "launch-pass"
    assert w[6][w[6].index("--state") + 1] == "Todo"
    assert "degraded: px has no rank verb" in out.stdout
    assert (repo.role / "runtime" / "launch-roadmap.md").read_text() == "# r\n- one\n"


def test_apply_turns_links_and_parents_on_the_launch_epic_into_memberships(repo):
    repo.plan({"writes": [
        {"op": "link", "ref": "EARS-1", "other": "EARS-3"},
        {"op": "link", "ref": "EARS-4", "other": "EARS-1"},
        {"op": "link", "ref": "EARS-1", "other": "EARS-2", "blocks": True},
        {"op": "create", "title": "Store listing", "state": "Todo", "parent": "EARS-1"},
        {"op": "create", "title": "Sub task", "parent": "EARS-2"},
    ]})
    out = repo.run("--apply")
    assert out.returncode == 0, out.stdout + out.stderr
    w = repo.writes()
    assert w[0] == ["epic", "add", "EARS-1", "EARS-3"]
    assert w[1] == ["epic", "add", "EARS-1", "EARS-4"]
    assert w[2][:3] == ["task", "create", "Store listing"] and "--parent" not in w[2]
    assert w[3] == ["epic", "add", "EARS-1", "EARS-99"]
    assert w[4][:3] == ["task", "create", "Sub task"] and w[4][w[4].index("--parent") + 1] == "EARS-2"
    assert len(w) == 5
    assert "launch epic: it joins members, it never blocks" in out.stdout


def test_subcommand_may_follow_repo_flag(repo):
    out = repo.run("--repo", str(repo.root), "--monitor")
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.startswith("launch-mode: launch")


def test_brief_names_the_launch_epic_for_memberships(repo):
    out = repo.run("--brief")
    assert "The launch epic is EARS-1" in out.stdout


def test_apply_write_cap(repo):
    repo.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": f"note {i}"} for i in range(10)]})
    out = repo.run("--apply", LAUNCH_PASS_MAX="3")
    assert len(repo.writes()) == 3
    assert "applying the first 3" in out.stdout


def test_apply_default_cap_is_twelve(repo):
    repo.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": f"note {i}"} for i in range(20)]})
    repo.run("--apply")
    assert len(repo.writes()) == 12


def test_apply_create_cap(repo):
    repo.plan({"writes": [{"op": "create", "title": f"t{i}"} for i in range(6)]})
    out = repo.run("--apply")
    assert len([w for w in repo.writes() if w[:2] == ["task", "create"]]) == 3
    assert "at most 3 creates" in out.stdout


def test_apply_guards_in_progress_and_live_workers_and_duplicates(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[
        ticket(2, "In Progress", labels=["lifecycle:review"]),
        ticket(3, "Todo", labels=["agent:working"]),
        ticket(4, "Done"),
        ticket(5, "Todo", comments=[comment("[pm] already said", "2026-11-16T10:00:00+00:00")]),
    ])
    r.plan({"writes": [
        {"op": "move", "ref": "EARS-2", "lane": "Todo", "text": "x"},
        {"op": "cancel", "ref": "EARS-3", "text": "x"},
        {"op": "close", "ref": "EARS-4", "text": "x"},
        {"op": "comment", "ref": "EARS-5", "text": "already said"},
        {"op": "close", "ref": "EARS-2", "text": "accepted"},
    ]})
    out = r.run("--apply")
    assert r.writes() == [["close", "EARS-2", "-m", "[pm] accepted"]]
    for needle in ("Krebs' lane", "live worker", "already Done", "already posted"):
        assert needle in out.stdout


def test_apply_never_writes_on_a_lifecycle_human_ticket(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[
        ticket(2, "Todo", labels=["lifecycle:human"]),
        ticket(3, "Todo"),
        ticket(4, "Backlog", labels=["lifecycle:human", "lifecycle:triaged"]),
    ])
    r.plan({"writes": [
        {"op": "comment", "ref": "EARS-2", "text": "nudge"},
        {"op": "rank", "ref": "EARS-2", "rank": 1, "text": "x"},
        {"op": "move", "ref": "EARS-4", "lane": "Todo", "text": "x"},
        {"op": "cancel", "ref": "EARS-2", "text": "x"},
        {"op": "close", "ref": "EARS-2", "text": "x"},
        {"op": "link", "ref": "EARS-3", "other": "EARS-2", "blocks": True},
        {"op": "link", "ref": "EARS-2", "other": "EARS-3"},
        {"op": "comment", "ref": "EARS-3", "text": "fine"},
    ]})
    out = r.run("--apply")
    assert r.writes() == [["comment", "EARS-3", "-m", "[pm] fine"]]
    assert out.stdout.count("lifecycle:human") >= 7


@pytest.mark.parametrize('op', ['comment', 'rank', 'move', 'close', 'cancel'])
def test_normal_apply_honors_human_on_its_final_read(repo, op):
    (repo.role / '.scripts' / 'launch-dashboard.py').write_text('def run_apply(*args):\n    return []\n')
    shim = Path(repo.env['PATH'].split(os.pathsep)[0]) / 'px'
    shim.write_text(shim.read_text().replace(
        'print(json.dumps({"ticket": t}))',
        "count_path = state + '/final-read-count'\n"
        "            count = int(open(count_path).read()) + 1 if os.path.exists(count_path) else 1\n"
        "            with open(count_path, 'w') as f: f.write(str(count))\n"
        "            if count == 2: t['label_names'].append('lifecycle:human')\n"
        '            print(json.dumps({"ticket": t}))'))
    repo.plan({'writes': [{'op': op, 'ref': 'EARS-2', 'text': 'never sent', 'rank': 1, 'lane': 'Backlog'}]})
    out = repo.run('--apply')
    assert out.returncode == 0 and 'lifecycle:human' in out.stdout
    assert repo.writes() == []
    assert (repo.state / 'final-read-count').read_text() == '2'


def test_brief_marks_a_lifecycle_human_ticket_held(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(2, "In Progress", labels=["lifecycle:human"])])
    out = r.run("--monitor")
    assert "held,human" in out.stdout
    assert "stale-claim" not in out.stdout  # a held ticket holds no slot


def test_apply_one_readout_per_day_on_the_epic(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[
        ticket(1, "Todo", comments=[comment("[pm] readout: 3 of 9 launch-critical done", "2026-11-17T15:00:00+00:00")]),
    ])
    r.plan({"writes": [{"op": "comment", "ref": "EARS-1", "text": "readout: 4 of 9 launch-critical done"}]})
    out = r.run("--apply")
    assert r.writes() == [] and "one readout per day" in out.stdout


def test_apply_holds_the_lease_and_releases_it(repo):
    lock = repo.role / "runtime" / "wip-driver.lock"
    repo.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": "x"}]})
    assert repo.run("--apply").returncode == 0
    # A second driver can take it right away: the first one released.
    got = subprocess.run([sys.executable, str(repo.role / ".scripts" / "board-lease.py"), "acquire", str(lock), "someone-else"], capture_output=True, text=True)
    assert got.returncode == 0


def test_apply_backs_off_when_another_driver_holds_the_lease(repo):
    lock = repo.role / "runtime" / "wip-driver.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    held = subprocess.run([sys.executable, str(repo.role / ".scripts" / "board-lease.py"), "acquire", str(lock), "interactive"], capture_output=True, text=True)
    assert held.returncode == 0
    plan = repo.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": "x"}]})
    out = repo.run("--apply")
    assert out.returncode == 3 and "LEASE HELD" in out.stdout
    assert repo.writes() == []
    assert plan.exists()  # kept so the pass can re-run it


def test_apply_archives_plan_and_writes_receipt(repo):
    plan = repo.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": "x"}], "note": "hello"})
    out = repo.run("--apply")
    assert plan.exists()  # retained: no portable atomic compare-and-unlink
    archive = next((repo.role / 'runtime').glob('launch-pass.*.applied.json'))
    assert archive.read_bytes() == plan.read_bytes()
    assert archive.stat().st_ino != plan.stat().st_ino
    assert len(list((repo.role / "runtime").glob("launch-pass.*.applied.json"))) == 1
    receipts = list((repo.role / "runtime" / "launch-receipts").glob("*.json"))
    assert len(receipts) == 1
    body = json.loads(receipts[0].read_text())
    assert body["note"] == "hello" and body["results"][0]["status"] == "ok"
    assert "receipt:" in out.stdout


def test_apply_reports_px_failures(repo):
    repo.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": "x"}]})
    out = repo.run("--apply", PX_SHIM_FAIL="comment")
    assert ": error: px: boom" in out.stdout


def test_apply_unreadable_plan_writes_nothing(repo):
    path = repo.role / "runtime" / "launch-pass.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json")
    out = repo.run("--apply")
    assert out.returncode == 1 and "PLAN UNREADABLE" in out.stdout and repo.writes() == []


def test_apply_roadmap_is_capped_at_forty_lines(repo):
    repo.plan({"writes": [], "roadmap": "\n".join(f"line {i}" for i in range(100))})
    repo.run("--apply")
    lines = (repo.role / "runtime" / "launch-roadmap.md").read_text().splitlines()
    assert len(lines) == 40 and "truncated" in lines[-1]


def test_apply_malformed_write_is_skipped_and_the_receipt_survives(repo):
    repo.plan({"writes": [
        {"op": "comment", "ref": "EARS-3", "text": "first"},
        {"op": "comment", "ref": "EARS-2", "text": {"not": "a string"}},
        {"op": "create", "title": "x", "labels": "launch"},
        {"op": "link", "ref": "EARS-3", "other": "EARS-2", "blocks": "false"},
        {"op": "comment", "ref": "EARS-2", "text": "   "},
        {"op": "close", "ref": "EARS-4"},
        {"op": "comment", "ref": "EARS-2", "text": "last"},
    ], "roadmap": ["not", "a", "string"]})
    out = repo.run("--apply")
    assert out.returncode == 0, out.stdout + out.stderr
    assert repo.writes() == [["comment", "EARS-3", "-m", "[pm] first"], ["comment", "EARS-2", "-m", "[pm] last"]]
    for needle in ("`text` must be a string", "`labels` must be a list of strings", "`blocks` must be true or false",
                   "`comment` needs a `text`", "`close` needs a `text`", "roadmap must be a string"):
        assert needle in out.stdout, needle
    assert len(list((repo.role / "runtime" / "launch-receipts").glob("*.json"))) == 1
    assert not (repo.role / "runtime" / "launch-roadmap.md").exists()


def test_apply_refuses_other_boards_in_other_parent_and_epic_members(repo):
    repo.plan({"writes": [
        {"op": "link", "ref": "EARS-3", "other": "HOLOC-9"},
        {"op": "link", "ref": "EARS-1", "other": "HOLOC-4"},
        {"op": "create", "title": "y", "parent": "HOLOC-3"},
        {"op": "create", "title": "z", "parent": "not a ref"},
    ]})
    out = repo.run("--apply")
    assert repo.writes() == []
    assert out.stdout.count("not on this board") == 2 and out.stdout.count("is not a ticket on this board") == 2


def test_apply_never_closes_under_a_live_worker(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(6, "In Progress", labels=["agent:working", "lifecycle:review"])])
    r.plan({"writes": [{"op": "close", "ref": "EARS-6", "text": "accepted: build 1.0.0"}]})
    out = r.run("--apply")
    assert r.writes() == [] and "live worker" in out.stdout


def test_apply_create_survives_px_strict_argv_parsing(repo):
    repo.plan({"writes": [{"op": "create", "title": "--state Done", "description": "- first bullet\n- second",
                           "key": "-k", "labels": ["docs", "launch:step1", "risk:payments", "epic:x", "-l", "a,b"]}]})
    out = repo.run("--apply")
    assert out.returncode == 0, out.stdout + out.stderr
    w = repo.writes()[0]
    assert w[2] == "state Done"
    assert "--description=- first bullet\n- second" in w and "-d" not in w
    assert w[w.index("--idempotency-key") + 1] == "k"
    assert w[w.index("-l") + 1] == "docs,risk:payments"
    assert "labels dropped" in out.stdout and "launch:step1" in out.stdout


def test_apply_stops_when_the_lease_is_lost_mid_pass(repo):
    lock = repo.role / "runtime" / "wip-driver.lock"
    lease = str(repo.role / ".scripts" / "board-lease.py")
    # The px shim steals the lease on its first write, the way a driver that took over a stale lease would.
    shim = Path(repo.env["PATH"].split(os.pathsep)[0]) / "px"
    shim.write_text(shim.read_text().replace(
        'with open(state + "/writes.log", "a") as f:',
        f'import subprocess; subprocess.run([sys.executable, {lease!r}, "acquire", {str(lock)!r}, "thief", "--steal"], capture_output=True)\n'
        '    with open(state + "/writes.log", "a") as f:'))
    lock.parent.mkdir(parents=True, exist_ok=True)
    repo.plan({"writes": [{"op": "comment", "ref": "EARS-2", "text": f"n{i}"} for i in range(4)]})
    out = repo.run("--apply")
    assert len(repo.writes()) == 1
    assert "lease lost before write 2" in out.stdout

def test_normal_apply_partial_failure_receipt_is_not_verified(repo):
    repo.plan({'writes': [{'op': 'comment', 'ref': 'EARS-2', 'text': 'logged first'},
                          {'op': 'move', 'ref': 'EARS-3', 'lane': 'Todo', 'text': 'cannot move'}]})
    out = repo.run('--apply', PX_SHIM_FAIL='move')
    assert out.returncode == 0
    receipt = json.loads(next((repo.role / 'runtime' / 'launch-receipts').glob('*.json')).read_text())
    assert receipt['outcome'] == 'partial'
    assert 'not provider CAS' in receipt['atomicity']
    assert [e['status'] for e in receipt['results'][:2]] == ['ok', 'error']


def test_normal_apply_archive_failure_releases_without_publication(repo):
    p = repo.plan({'writes': [{'op': 'comment', 'ref': 'EARS-2', 'text': 'once'}]})
    assert repo.run('--apply').returncode == 0
    publish_before = (repo.state / 'publish.log').read_bytes()
    old_writes = repo.writes()
    repo.plan({'writes': [{'op': 'comment', 'ref': 'EARS-2', 'text': 'once'}]})
    out = repo.run('--apply')
    assert out.returncode == 1 and 'FileExistsError' in out.stdout
    assert p.exists() and not (p.parent / 'wip-driver.lock').exists()
    assert repo.writes() == old_writes
    assert (repo.state / 'publish.log').read_bytes() == publish_before


def test_normal_apply_does_not_overwrite_a_prior_different_archive(repo):
    repo.plan({'writes': [] , 'note': 'first'})
    assert repo.run('--apply').returncode == 0
    first = next((repo.role / 'runtime').glob('launch-pass.*.applied.json'))
    original = first.read_bytes()
    repo.plan({'writes': [], 'note': 'second'})
    assert repo.run('--apply').returncode == 0
    assert len(list(first.parent.glob('launch-pass.*.applied.json'))) == 2
    assert first.read_bytes() == original


# ---------------------------------------------------------------------------------- declaration

def test_check_parses_the_declaration(repo):
    out = repo.run("--check")
    d = json.loads(out.stdout)
    assert d["mode"] == "launch" and d["active"] is True
    assert d["finish_line"] == "Earshot is in the Play Store and a stranger can pay for it."
    assert d["contract"] == ["SPEC.md", "docs/launch.md"]
    assert d["launch_critical"] == ["EARS-2", "EARS-3"] and d["after_launch"] == ["EARS-4"]
    assert d["epic"] == "EARS-1" and d["target_date"] == "2026-12-01"


def test_script_is_executable_and_stdlib_only():
    assert os.access(DRIVER, os.X_OK)
    src = DRIVER.read_text()
    assert src.startswith("#!/usr/bin/env python3")
    for banned in ("import yaml", "import requests", "import httpx"):
        assert banned not in src


# ------------------------------------------------------------------------- monorepo child scopes

def test_scopes_drive_child_scope_tickets_from_the_childs_directory(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, declaration=DECL.replace("epic: EARS-1\n", "epic: EARS-1\nscopes: [kid]\n"), tickets=[ticket(2, "Todo")])
    kid = r.root / "kid"
    kid.mkdir()
    (kid / ".project.json").write_text("{}")
    (r.state / "board-kid.json").write_text(json.dumps({"board": "EARS", "tickets": [ticket(3, "Backlog"), ticket(4, "Todo")]}))
    mon = r.run("--monitor").stdout
    assert "EARS-2|" in mon and "EARS-3|" in mon and "EARS-4|" in mon  # the child's tickets are in the snapshot
    r.plan({"writes": [
        {"op": "comment", "ref": "EARS-3", "text": "child scope"},
        {"op": "comment", "ref": "EARS-2", "text": "own scope"},
        {"op": "create", "title": "child work", "scope": "kid", "parent": "EARS-1"},
        {"op": "create", "title": "bad scope", "scope": "../etc"},
    ]})
    r.run("--apply")
    cwd = (r.state / "cwd.log").read_text().split()
    writes = r.writes()
    assert writes[0][:2] == ["comment", "EARS-3"] and cwd[0] == "kid"
    assert writes[1][:2] == ["comment", "EARS-2"] and cwd[1] == "repo"
    assert writes[2][:2] == ["task", "create"] and cwd[2] == "kid"
    assert writes[3][:3] == ["epic", "add", "EARS-1"] and cwd[3] == "repo"
    assert len(writes) == 4  # the undeclared scope was skipped, nothing written for it


def test_without_scopes_a_child_directory_is_never_listed(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(2, "Todo")])
    kid = r.root / "kid"
    kid.mkdir()
    (kid / ".project.json").write_text("{}")
    (r.state / "board-kid.json").write_text(json.dumps({"board": "EARS", "tickets": [ticket(9, "Todo")]}))
    assert "EARS-9|" not in r.run("--monitor").stdout


def test_inbox_for_a_ticket_the_pm_never_spoke_on_starts_at_the_declared_day(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[
        ticket(2, "Todo", comments=[comment("old worker note", "2026-11-10T10:00:00+00:00"), comment("owner after", "2026-11-17T20:00:00+00:00")]),
    ])
    assert any(l.startswith("EARS-2|") and "owner-waiting:1" in l for l in r.run("--monitor").stdout.splitlines())


def test_brief_shows_only_the_newest_untagged_comments(tmp_path, monkeypatch):
    comments = [comment(f"note {n}", f"2026-11-18T{n % 24:02d}:{n // 24:02d}:00+00:00") for n in range(60)]
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(2, "Todo", comments=comments)])
    out = r.run("--brief").stdout
    assert "+20 older untagged comments not shown" in out
    assert out.count("- EARS-2 2026-11-18T") == 40


def test_a_throttled_ticket_read_is_retried_not_reported_as_board_unavailable(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(2, "Todo")])
    out = r.run("--monitor", PX_SHIM_FLAKY="1").stdout
    assert "UNAVAILABLE" not in out and "EARS-2|" in out


# ------------------------------------------------------------------------------------- polish

def polish_repo(tmp_path, monkeypatch, tickets=None, declaration=POLISH_DECL):
    return Repo(tmp_path, monkeypatch, declaration=declaration,
                tickets=tickets if tickets is not None else [ticket(2, "Todo", labels=["polish"]), ticket(3, "Backlog")])


def write_ledger(r, **over):
    ledger = {"declared": "2026-11-27", "cycles": 0, "proposed": [], "implemented": [], "updated_at": "2026-11-27T00:00:00+00:00"}
    ledger.update(over)
    path = r.role / "runtime" / "polish-metrics.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ledger))
    return path


def test_polish_declaration_parses_the_polish_block(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    d = json.loads(r.run("--check").stdout)
    assert d["mode"] == "polish" and d["active"] is True
    assert d["focus"] == ["ux", "physics"] and d["qa"] == ["mise run qa:explore"]
    assert d["wip"] == 4 and d["cadence"] == "*/15 * * * *" and d["todo_depth"] == 8  # 2 x wip by default


def test_polish_monitor_snapshot_head_slot_and_metrics(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    out = r.run("--monitor", LAUNCH_PASS_NOW="2026-11-27T10:07:30+00:00")
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert lines[0] == "launch-mode: polish"
    assert lines[1] == "date 2026-11-17"  # LAUNCH_PASS_DATE still pins the date line
    assert lines[2].startswith("declaration ")
    assert lines[3] == "epic EARS-1"
    assert lines[4] == "qa-slot 2026-11-27T10:00Z"  # floored to the 15 minute slot
    assert lines[5] == "polish-metrics proposed=0 implemented=0 cycles=0"
    assert any(l.startswith("EARS-2|") and "polish" in l.split("|")[4] for l in lines), "polish-labelled rows are flagged"
    assert any(l.startswith("EARS-3|") for l in lines)


def test_polish_qa_slot_changes_across_slots_so_every_fire_wakes(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    base = r.run("--monitor", LAUNCH_PASS_NOW="2026-11-27T10:07:30+00:00").stdout
    assert r.run("--monitor", LAUNCH_PASS_NOW="2026-11-27T10:14:59+00:00").stdout == base, "one slot, one snapshot"
    nxt = r.run("--monitor", LAUNCH_PASS_NOW="2026-11-27T10:15:00+00:00").stdout
    assert nxt != base and "qa-slot 2026-11-27T10:15Z" in nxt
    five = r.run("--monitor", LAUNCH_PASS_NOW="2026-11-27T10:07:30+00:00", POLISH_SLOT_MINUTES="5").stdout
    assert "qa-slot 2026-11-27T10:05Z" in five, "POLISH_SLOT_MINUTES overrides the slot width"


def hermes_home(tmp_path, r, *, cap=10_000_000, runs=(), job=None, config=None, wrapper_points_here=True,
                ts="2026-11-27T09:30:00+00:00"):
    """A Hermes profile home whose launch-monitor.sh wrapper runs the repo's driver (as flume writes it)."""
    home = tmp_path / "hermes-home"
    (home / "cron").mkdir(parents=True, exist_ok=True)
    (home / "scripts").mkdir(exist_ok=True)
    target = (r.role / ".scripts" / "launch-pass.py").resolve() if wrapper_points_here else "/elsewhere/launch-pass.py"
    (home / "scripts" / "launch-monitor.sh").write_text(f"#!/usr/bin/env bash\nexec python3 {target} --monitor\n")
    (home / "scripts" / "other.sh").write_text("#!/usr/bin/env bash\necho other\n")
    job = {"id": "pass1", "monitor_script": "launch-monitor.sh", "economics": {"max_iterations": 20}, **(job or {})}
    (home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [{"id": "other", "monitor_script": "other.sh"}, job]}))
    (home / "config.yaml").write_text(config if config is not None else (
        "plugins:\n  x:\n    max_daily_tokens: 1000\n"  # an unrelated section never sets the cron cap
        f"cron:\n  wrap_response: true\n  economics:\n    max_daily_runs: 96\n    max_daily_tokens: {cap}\n"
        "kanban:\n  failure_limit: 2\n"))
    audit = [{"job_id": "other", "status": "completed", "total_tokens": 9_000_000, "ts": ts}]
    audit += [{"job_id": "pass1", "status": "completed", "total_tokens": t, "ts": ts} for t in runs]
    audit += [{"job_id": "pass1", "status": "skipped", "total_tokens": 0, "ts": ts}, "not json"]
    (home / "cron" / "usage_audit.jsonl").write_text(
        "\n".join(a if isinstance(a, str) else json.dumps(a) for a in audit) + "\n")
    return home


def add_run(home, tokens, ts):
    with (home / "cron" / "usage_audit.jsonl").open("a") as f:
        f.write(json.dumps({"job_id": "pass1", "status": "completed", "total_tokens": tokens, "ts": ts}) + "\n")


def test_polish_paced_slot_is_a_gate_board_ledger_and_cost_churn_cannot_reopen(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    # ~500k a cycle against a 10M cap at 80%: 16 cycles fit, 1440/(16*15) = 6 base slots = 90 minutes.
    home = hermes_home(tmp_path, r, runs=[400_000, 600_000, 500_000])
    fire = lambda t: r.run("--monitor", LAUNCH_PASS_NOW=t, HERMES_HOME=str(home))
    first = fire("2026-11-27T10:07:30+00:00")
    assert first.returncode == 0, first.stderr
    assert first.stdout.splitlines() == ["launch-mode: polish", first.stdout.splitlines()[1], "qa-slot 2026-11-27T10:00Z paced"]
    # A pass applied in the slot: the ledger moves, the board moves, and a cheap run lands (average drops).
    write_ledger(r, cycles=7, proposed=[])
    r.set_board([ticket(2, "Todo", labels=["polish"]), ticket(9, "Backlog")])
    add_run(home, 30_000, "2026-11-27T10:12:00+00:00")
    assert fire("2026-11-27T10:22:30+00:00").stdout == first.stdout, "nothing inside a paced slot wakes the agent"
    assert fire("2026-11-27T11:28:59+00:00").stdout == first.stdout
    nxt = fire("2026-11-27T11:29:30+00:00").stdout  # a fire just early still opens the 11:30 slot
    assert "qa-slot 2026-11-27T11:30Z paced" in nxt.splitlines()
    brief = r.run("--brief", LAUNCH_PASS_NOW="2026-11-27T11:31:00+00:00", HERMES_HOME=str(home)).stdout
    assert "polish-metrics proposed=0 implemented=0 cycles=7" in brief and "EARS-9|" in brief, "the brief keeps the full snapshot"


def test_polish_unpaced_when_the_base_cadence_fits_or_nothing_is_readable(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    at = "2026-11-27T10:07:30+00:00"
    cases = {
        "cheap": dict(runs=[50_000] * 4, job={"economics": {"max_daily_runs": 0}}),
        "no-history": dict(runs=[], job={"economics": {"max_daily_runs": 0}}),
        "other-repo": dict(runs=[900_000] * 3, wrapper_points_here=False),
        "disabled": dict(runs=[900_000] * 3, job={"economics": {"enabled": False}}),
        "token-cap-off": dict(runs=[900_000] * 3, job={"economics": {"max_daily_tokens": 0, "max_daily_runs": 0}}),
        "huge": dict(runs=[10 ** 400], config="cron:\n  economics:\n    max_daily_runs: 0\n    max_daily_tokens: " + "9" * 400 + "\n"),
        "bad-jobs": dict(runs=[900_000] * 3),
    }
    for name, kw in cases.items():
        home = hermes_home(tmp_path / name, r, **kw)
        if name == "bad-jobs":
            (home / "cron" / "jobs.json").write_text('["not", "a", "job"]')
        out = r.run("--monitor", LAUNCH_PASS_NOW=at, HERMES_HOME=str(home))
        assert out.returncode == 0, (name, out.stderr)
        assert "qa-slot 2026-11-27T10:00Z" in out.stdout.splitlines() and "paced" not in out.stdout, name
        assert not (r.role / "runtime" / "qa-pace.json").exists(), name
    missing = r.run("--monitor", LAUNCH_PASS_NOW=at, HERMES_HOME=str(tmp_path / "absent"))
    assert missing.returncode == 0 and "qa-slot 2026-11-27T10:00Z" in missing.stdout.splitlines()


def test_polish_pace_state_failures_fall_back_without_waking_every_fire(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    home = hermes_home(tmp_path, r, runs=[500_000] * 3)  # 90m
    state = r.role / "runtime" / "qa-pace.json"
    fire = lambda t: r.run("--monitor", LAUNCH_PASS_NOW=t, HERMES_HOME=str(home)).stdout
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("{corrupt")
    assert "qa-slot 2026-11-27T10:00Z paced" in fire("2026-11-27T10:07:30+00:00"), "corrupt state reopens cleanly"
    state.write_text(json.dumps({"start": "2026-11-27T10:00:00+00:00", "until": "9999-01-01T00:00:00+00:00", "width": 90, "base": 15}))
    assert "qa-slot 2026-11-27T11:30Z paced" in fire("2026-11-27T11:31:00+00:00"), "an insane hold is ignored"
    state.unlink()
    state.mkdir()  # unwritable: a stateless 90m epoch grid, not a new slot every fire
    a, b = fire("2026-11-27T09:01:00+00:00"), fire("2026-11-27T10:29:00+00:00")
    assert a == b and "qa-slot 2026-11-27T09:00Z paced" in a
    assert "qa-slot 2026-11-27T10:30Z paced" in fire("2026-11-27T10:30:00+00:00")


def test_polish_pace_mirrors_hermes_policy_precedence(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    at = "2026-11-27T10:07:30+00:00"
    def width(name, **kw):
        home = hermes_home(tmp_path / name, r, **kw)
        r.run("--monitor", LAUNCH_PASS_NOW=at, HERMES_HOME=str(home))
        held = json.loads((r.role / "runtime" / "qa-pace.json").read_text())
        (r.role / "runtime" / "qa-pace.json").unlink()
        return held["width"]
    # Job cap 2M (float, as YAML/JSON may carry it) at 500k: 3 cycles -> 480m.
    assert width("job-float", runs=[500_000] * 3, job={"economics": {"max_daily_tokens": 2_000_000.0}}) == 480
    # `economics` empty -> Hermes falls to `budget`.
    assert width("budget", runs=[500_000] * 3, job={"economics": {}, "budget": {"max_daily_tokens": 2_000_000}}) == 480
    # No cron.economics in config: DEFAULT_POLICY (1M tokens, 24 runs) still binds; 1M*0.8/500k = 1 cycle a day.
    assert width("default", runs=[500_000] * 3, config="cron:\n  wrap_response: true\n") == 1440
    # YAML 1.1 underscores parse as the number, not its first digits.
    assert width("underscore", runs=[500_000] * 3, config="cron:\n  economics:\n    max_daily_tokens: 10_000_000\n    max_daily_runs: 96\n") == 90
    # The run cap binds when tokens do not: 24 runs a day at 80% -> 19 -> 1440/(19*15) -> 6 slots = 90m.
    assert width("runs", runs=[1_000] * 3, job={"economics": {"max_daily_runs": 24}}) == 90


def test_polish_pace_prices_the_rolling_day_with_a_sample_fallback(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    at = "2026-11-27T10:07:30+00:00"
    home = hermes_home(tmp_path, r, runs=[2_000_000] * 10, ts="2026-11-20T00:00:00+00:00")  # a week old
    for t in ("2026-11-27T08:00:00+00:00", "2026-11-27T08:15:00+00:00", "2026-11-27T08:30:00+00:00"):
        add_run(home, 500_000, t)
    r.run("--monitor", LAUNCH_PASS_NOW=at, HERMES_HOME=str(home))
    assert json.loads((r.role / "runtime" / "qa-pace.json").read_text())["width"] == 90, "today's runs price the cycle"
    (r.role / "runtime" / "qa-pace.json").unlink()
    stale = hermes_home(tmp_path / "stale", r, runs=[500_000] * 12, ts="2026-11-20T00:00:00+00:00")
    r.run("--monitor", LAUNCH_PASS_NOW=at, HERMES_HOME=str(stale))
    assert json.loads((r.role / "runtime" / "qa-pace.json").read_text())["width"] == 90, "an empty day falls back to the last runs"


def test_polish_monitor_refreshes_implemented_from_the_board(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch, tickets=[ticket(2, "Done", labels=["polish"]), ticket(3, "Backlog")])
    write_ledger(r, cycles=3, proposed=[{"ref": "EARS-2", "title": "[ux:improvement] x", "at": "2026-11-27T00:00:00+00:00"}])
    lines = r.run("--monitor").stdout.splitlines()
    assert "polish-metrics proposed=1 implemented=1 cycles=3" in lines
    m = json.loads((r.role / "runtime" / "polish-metrics.json").read_text())
    assert m["implemented"] == ["EARS-2"], "the ledger itself is refreshed, not only the line"


def test_polish_apply_labels_source_key_caps_and_ledger(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    r.plan({"writes": [
        {"op": "create", "title": "[ux:improvement] The location of the X element sometimes blocks Y", "labels": ["ux"]},
        {"op": "create", "title": "[physics:tweak] Unrealistically high force on the cue ball", "labels": ["polish", "physics"], "key": "polish:cue-ball"},
    ]})
    out = r.run("--apply", LAUNCH_PASS_NOW="2026-11-27T10:07:30+00:00")
    assert out.returncode == 0, out.stdout + out.stderr
    w = r.writes()
    assert w[0][:3] == ["task", "create", "[ux:improvement] The location of the X element sometimes blocks Y"]
    assert w[0][w[0].index("-l") + 1] == "ux,polish", "the driver adds the bare-word polish label"
    assert w[0][w[0].index("--idempotency-source") + 1] == "polish-pass"
    assert w[0][w[0].index("--idempotency-key") + 1].startswith("polish:")
    assert w[1][w[1].index("-l") + 1] == "polish,physics", "an explicit polish label is not doubled"
    assert w[1][w[1].index("--idempotency-key") + 1] == "polish:cue-ball", "an explicit key still wins"
    m = json.loads((r.role / "runtime" / "polish-metrics.json").read_text())
    assert m["cycles"] == 1
    assert [p["ref"] for p in m["proposed"]] == ["EARS-99", "EARS-100"]
    assert m["proposed"][0]["title"].startswith("[ux:improvement]") and m["proposed"][0]["at"]
    assert m["implemented"] == []
    assert "metrics polish: ok: QA cycle 1" in out.stdout


def test_polish_apply_with_zero_writes_is_still_one_cycle(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    r.plan({"writes": []})
    out = r.run("--apply")
    assert out.returncode == 0 and r.writes() == []
    assert json.loads((r.role / "runtime" / "polish-metrics.json").read_text())["cycles"] == 1


def test_polish_caps_are_eight_creates_and_twenty_writes(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    r.plan({"writes": [{"op": "create", "title": f"[ux:improvement] idea {i}"} for i in range(10)]})
    out = r.run("--apply")
    assert len([w for w in r.writes() if w[:2] == ["task", "create"]]) == 8
    assert "at most 8 creates" in out.stdout
    before = len(r.writes())
    r.plan({"writes": [{"op": "comment", "ref": "EARS-3", "text": f"note {i}"} for i in range(25)]})
    r.run("--apply")
    assert len(r.writes()) - before == 20, "the polish write cap is 20"
    before = len(r.writes())
    r.plan({"writes": [{"op": "comment", "ref": "EARS-3", "text": f"env {i}"} for i in range(9)]})
    r.run("--apply", LAUNCH_PASS_MAX="3")
    assert len(r.writes()) - before == 3, "LAUNCH_PASS_MAX still overrides the polish cap"


def test_polish_ledger_is_archived_when_declared_changes(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    write_ledger(r, declared="2026-11-20", cycles=9,
                 proposed=[{"ref": "EARS-2", "title": "x", "at": "2026-11-20T00:00:00+00:00"}], implemented=["EARS-2"])
    body = json.loads(r.run("--metrics").stdout)
    assert body["declared"] == "2026-11-27"
    assert body["counts"] == {"proposed": 0, "implemented": 0, "cycles": 0}
    archived = json.loads((r.role / "runtime" / "polish-metrics.2026-11-20.json").read_text())
    assert archived["cycles"] == 9 and archived["implemented"] == ["EARS-2"]


def test_metrics_command_prints_the_ledger_with_counts(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    write_ledger(r, cycles=4, proposed=[{"ref": "EARS-2", "title": "x", "at": "t"}, {"ref": "EARS-3", "title": "y", "at": "t"}],
                 implemented=["EARS-2"])
    body = json.loads(r.run("--metrics").stdout)
    assert body["counts"] == {"proposed": 2, "implemented": 1, "cycles": 4}
    assert body["implemented"] == ["EARS-2"]


def test_metrics_command_with_no_ledger_is_zeroes_not_an_error(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    out = r.run("--metrics")
    assert out.returncode == 0
    assert json.loads(out.stdout)["counts"] == {"proposed": 0, "implemented": 0, "cycles": 0}


def test_polish_brief_picks_the_polish_prompt_and_lists_open_polish_titles(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch, tickets=[
        ticket(2, "Backlog", labels=["polish"], name="[ux:improvement] X blocks Y"),
        ticket(3, "Todo"),
    ])
    out = r.run("--brief").stdout
    assert "# Polish pass: the QA-cycle contract" in out
    assert "# Launch pass: the pass contract" not in out
    assert "## Polish mode" in out, "the rules pointer names the polish SOUL section"
    assert "# Polish metrics" in out and "QA cycles=0 improvements proposed=0 implemented=0" in out
    assert "Open polish tickets (1)" in out and "[ux:improvement] X blocks Y" in out
    assert "todo_depth 8" in out
    assert "mise run qa:explore" in out, "the declaration's qa commands reach the cycle"
    assert "# Launch dashboard" in out and "launch-only" in out
    assert "polish-pass" in out and "polish:<hash>" in out


def test_polish_apply_refuses_dashboard_ops_with_a_receipt_note(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    r.plan({"writes": [], "dashboard": [{"op": "check", "id": "play-create-app", "evidence": "x"}]})
    out = r.run("--apply")
    assert out.returncode == 0
    assert "launch-only" in out.stdout and "dashboard ops are refused" in out.stdout
    assert not (r.state / "publish.log").exists(), "nothing was rendered or published"


def test_polish_repo_monitor_lines_still_ride_the_snapshot(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch)
    _repo_monitor(r, "echo 'qa harness green'")
    lines = r.run("--monitor", LAUNCH_PASS_NOW="2026-11-27T10:07:30+00:00").stdout.splitlines()
    assert lines[0] == "launch-mode: polish" and lines[-1] == "repo|qa harness green"


def test_brief_lists_agent_tax_tickets_in_both_modes(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch, tickets=[
        ticket(2, "Backlog", labels=["agent-tax", "ci"], name="Native gate fails fast when a worktree lacks staged assets"),
        ticket(3, "Todo"),
    ])
    out = r.run("--brief").stdout
    assert "# Agent-tax tickets (1)" in out and "Todo top-up takes these first" in out
    assert "Native gate fails fast when a worktree lacks staged assets" in out


def test_brief_without_agent_tax_tickets_has_no_section(tmp_path, monkeypatch):
    r = polish_repo(tmp_path, monkeypatch, tickets=[ticket(3, "Todo")])
    assert "# Agent-tax tickets" not in r.run("--brief").stdout


def test_apply_unhold_answers_a_parked_question_and_clears_only_needs_input(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[
        ticket(2, "Todo", labels=["lifecycle:needs-input"], comments=[comment("[worker] which colour?", "2026-11-16T10:00:00+00:00")]),
        ticket(3, "Todo", labels=["lifecycle:needs-input"], comments=[comment("Jarad: pick the price", "2026-11-16T10:00:00+00:00")]),
        ticket(4, "Todo", labels=["lifecycle:needs-input"], comments=[
            comment("Jarad: pick the price", "2026-11-16T10:00:00+00:00"),
            comment("[pm] nothing needed from Jarad, agent-owned", "2026-11-16T11:00:00+00:00")]),
        ticket(5, "Todo", labels=["lifecycle:blocked"]),
        ticket(6, "Done", labels=["lifecycle:needs-input"]),
    ])
    r.plan({"writes": [
        {"op": "unhold", "ref": "EARS-2", "text": "teal, the icon colour"},
        {"op": "unhold", "ref": "EARS-3", "text": "4.99"},
        {"op": "unhold", "ref": "EARS-4", "text": "Decided: 4.99"},
        {"op": "unhold", "ref": "EARS-5", "text": "x"},
        {"op": "unhold", "ref": "EARS-6", "text": "x"},
    ]})
    out = r.run("--apply")
    assert r.writes() == [
        ["comment", "EARS-2", "-m", "[pm] Decided: teal, the icon colour"],
        ["label", "remove", "EARS-2", "lifecycle:needs-input"],
        ["comment", "EARS-4", "-m", "[pm] Decided: 4.99"],
        ["label", "remove", "EARS-4", "lifecycle:needs-input"],
    ]
    for needle in ("live `Jarad:` ask", "no lifecycle:needs-input hold", "already Done"):
        assert needle in out.stdout
