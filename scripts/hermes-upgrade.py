#!/usr/bin/env python3
"""hermes-upgrade: the weekly, gated upstream update of the Hermes fork. Candybar fires it.

The install at ~/.hermes/hermes-agent is the one checkout every gateway profile, PM, specialist,
Candybar hermes job and the CLI run from. This tool brings the newest STABLE upstream release tag
into the fork (`delorenj/main`) by MERGE, proves it, and deploys it with ONE gateway restart.
It never rebases and never force-pushes: a deploy is a fast-forward, a rollback is a reset to the
previous deployed commit, and registry `hermes.git_sha` rows stay ancestors.

  run [--dry-run] [--target TAG] [--gates fast|all|G1,G5,..] [--no-fetch] [--allow-hold]
        precheck -> select tag -> inventory check -> predict -> merge -> gates -> promote -> deploy
        -> verify (auto-rollback). Clean weeks cost 0 LLM tokens. A conflict files ONE idempotent
        HERMES ticket (Krebs dispatches a resolver, who pushes `upgrade/candidate` to the fork and
        re-runs this command: the pipeline resumes at the gates when that ref's parents are
        delorenj/main and the tag). --dry-run stops before promotion: nothing is pushed or deployed.
  select  print the tag this week would take (and why not, if none)
  status  print the last run
  swap --to SHA   the deploy swap (ff-only + dependency generation + finish-update + config + render)
  verify  health checks H1-H6 against the running gateway
  rollback [--to SHA]  reset the install to the previous deployed commit, restore the config snapshot,
                       restart once
  soak    Monday soak verifier: error deltas since the last deploy, then the fleet drift report

Exit: 0 green / no-op / dry-run green, 1 action needed (a ticket was filed), 2 unable to run (alerted).
Design: DeLoDocs/Projects/Hermes Agent/2026-12-08 (T8); runbook: ~/.config/zshyzsh/claude/commands/hermes-sync.md.
Fleet policy: upgrade/config-policy.yaml, upgrade/hold.toml (a hold needs a reason and an exit ticket).
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import fnmatch
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

try:
    import yaml
except ImportError:  # the weekly job runs under /usr/bin/python3, which has PyYAML
    yaml = None  # type: ignore[assignment]

HOME = Path.home()
HERE = Path(__file__).resolve().parent
UPGRADE_DIR = HERE.parent / "upgrade"
HERMES_HOME = Path(os.environ.get("HERMES_HOME", HOME / ".hermes"))
INSTALL = Path(os.environ.get("HERMES_FLEET_REPO", HERMES_HOME / "hermes-agent"))
STATE = Path(os.environ.get("HERMES_UPGRADE_STATE", HOME / ".local/state/hermes-upgrade"))
CLONE = STATE / "clone"
FORK, UP = "delorenj", "origin"
FORK_URL = "git@github.com:delorenj/hermes-agent.git"
UP_URL = "git@github.com:NousResearch/hermes-agent.git"
SEED = Path(os.environ.get("HERMES_UPGRADE_SEED", HOME / "code/hermes-work"))
TAG_RE = re.compile(r"^v\d+\.\d+\.\d+$")
MIN_AGE_H = float(os.environ.get("HERMES_UPGRADE_MIN_AGE_H", "24"))
CANDIDATE_BRANCH = "upgrade/candidate"
NTFY = HOME / ".local/bin/ntfy-alert"
FAST_GATES = ["G1", "G4", "G5", "G6", "G7"]
ALL_GATES = ["G1", "G2", "G3", "G4", "G5", "G6", "G7"]
GATE_NAMES = {"G1": "preservation", "G2": "fork regression", "G3": "fleet-critical upstream subset",
              "G4": "environment", "G5": "config migration", "G6": "plugin compatibility",
              "G7": "candidate smoke"}
FLEET_TESTS_G3 = ["tests/gateway", "tests/cron", "tests/plugins", "tests/agent/test_auxiliary*.py",
                  "tests/hermes_cli/test_config*.py", "tests/tools/test_tts*.py", "tests/run_agent"]
G3_EXCLUDE = {"tests/run_agent/test_codex_app_server_integration.py"}  # spawns the real codex and hangs


# ----------------------------------------------------------------------------- helpers
def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def sh(args: list[str], cwd: Path | str | None = None, timeout: int = 600, env: dict | None = None,
       check: bool = False, log: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run a command with no stdin, in its own process group. On a timeout the WHOLE group is killed: a
    timed-out deploy step must not leave pnpm/node grandchildren writing the checkout a rollback resets.
    ``log`` streams stdout+stderr to a file as it runs, so a timeout still shows where the step stood."""
    e = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    fh = open(log, "w") if log else None  # noqa: SIM115 - closed below
    p = subprocess.Popen(args, cwd=cwd, text=True, env=e, stdin=subprocess.DEVNULL, start_new_session=True,
                         stdout=fh or subprocess.PIPE, stderr=subprocess.STDOUT if fh else subprocess.PIPE)
    try:
        out, err = p.communicate(timeout=timeout)
        r = subprocess.CompletedProcess(args, p.returncode, out or "", err or "")
    except subprocess.TimeoutExpired:
        for sig, wait in ((signal.SIGTERM, 30), (signal.SIGKILL, 30)):
            try:
                os.killpg(p.pid, sig)
                p.communicate(timeout=wait)
                break
            except ProcessLookupError:
                break
            except subprocess.TimeoutExpired:
                continue
        r = subprocess.CompletedProcess(args, 124, "", f"timed out after {timeout}s")
    finally:
        if fh:
            fh.close()
    if log:
        text = log.read_text(errors="replace")
        r = subprocess.CompletedProcess(args, r.returncode, text,
                                        r.stderr if r.returncode == 124 else "")
        if r.returncode == 124:
            r.stderr = f"timed out after {timeout}s (log {log}); last output: " + text.strip()[-300:]
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:4])}...: rc={r.returncode} {(r.stderr or r.stdout).strip()[-400:]}")
    return r


def heavy(args: list[str]) -> list[str]:
    return ["heavy", *args] if shutil.which("heavy") else args


class Git:
    def __init__(self, path: Path):
        self.path = path

    def __call__(self, *args: str, timeout: int = 900, check: bool = True) -> str:
        r = sh(["git", "-C", str(self.path), *args], timeout=timeout)
        if check and r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[-400:]}")
        return r.stdout.strip()

    def rc(self, *args: str) -> int:
        return sh(["git", "-C", str(self.path), *args]).returncode


def load_yaml(path: Path) -> Any:
    if yaml is None:
        raise RuntimeError("PyYAML missing: run under /usr/bin/python3 or the hermes venv")
    return yaml.safe_load(path.read_text()) or {}


def flatten(d: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(flatten(v, f"{prefix}{k}."))
    else:
        out[prefix[:-1]] = d
    return out


def dotted_get(d: dict, key: str, default: Any = None) -> Any:
    cur: Any = d
    for part in key.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def dotted_set(d: dict, key: str, value: Any) -> None:
    parts = key.split(".")
    cur = d
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def notify(title: str, message: str, priority: str = "high", tags: str = "hermes,upgrade") -> None:
    if not NTFY.exists():
        return
    sh([str(NTFY), "--title", title, "--priority", priority, "--tags", tags, message], timeout=60)


# ----------------------------------------------------------------------------- policy files
def load_policy() -> dict:
    p = UPGRADE_DIR / "config-policy.yaml"
    return load_yaml(p) if p.exists() else {}


def load_holds() -> list[dict]:
    p = UPGRADE_DIR / "hold.toml"
    if not p.exists():
        return []
    holds = tomllib.loads(p.read_text()).get("hold", [])
    for h in holds:
        if not h.get("reason") or not h.get("ticket"):
            raise SystemExit(f"hold.toml: {h.get('tag')} needs a reason and an exit ticket (a hold is a bandage, not a pin)")
    return holds


# ----------------------------------------------------------------------------- tag selection
def pick_tag(tags: list[dict], now: float, min_age_s: float, holds: list[dict],
             is_ancestor: Callable[[str], bool]) -> tuple[dict | None, str]:
    """tags: [{name, ts}] stable tags. Newest eligible: ancestor of upstream main, at least min_age old,
    not held, and not followed by a newer tag still inside the settling window (a patch release is
    probably about to land)."""
    held = {h["tag"] for h in holds}
    stable = sorted((t for t in tags if TAG_RE.match(t["name"])), key=lambda t: t["ts"], reverse=True)
    if not stable:
        return None, "no stable release tags"
    for i, t in enumerate(stable):
        if t["name"] in held:
            continue
        if not is_ancestor(t["name"]):
            continue
        newer = stable[:i]
        if any(now - n["ts"] < min_age_s for n in newer if n["name"] not in held):
            return None, f"{t['name']} is eligible but a newer tag is inside the {min_age_s / 3600:g}h settling window"
        if now - t["ts"] < min_age_s:
            continue
        return t, f"newest stable tag at least {min_age_s / 3600:g}h old"
    return None, "every stable tag is held, too fresh or not on upstream main"


# ----------------------------------------------------------------------------- conflict mapping
def map_conflicts(files: list[str], rows: list[dict]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in files:
        owners = []
        for r in rows:
            if r.get("status") not in ("retained", "upstream-pr"):
                continue
            for p in r.get("paths", []):
                if f == p or f.startswith(p.rstrip("/") + "/") or fnmatch.fnmatch(f, p):
                    owners.append(r["id"])
                    break
        out[f] = owners
    return out


# ----------------------------------------------------------------------------- run record
class Run:
    def __init__(self, label: str):
        self.id = now_utc().strftime("%Y%m%dT%H%M%SZ")
        self.dir = STATE / "runs" / self.id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state: dict[str, Any] = {"id": self.id, "started": now_utc().isoformat(), "label": label,
                                      "steps": [], "gates": {}, "outcome": "running"}
        self.save()

    def log(self, msg: str) -> None:
        line = f"{now_utc().strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        with open(self.dir / "run.log", "a") as fh:
            fh.write(line + "\n")

    def step(self, name: str, **kw: Any) -> None:
        self.state["steps"].append({"step": name, "at": now_utc().isoformat(), **kw})
        self.state["current"] = name
        self.save()
        self.log(f"== {name} " + " ".join(f"{k}={v}" for k, v in kw.items()))

    def save(self) -> None:
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(json.dumps(self.state, indent=1, default=str))
        os.replace(tmp, self.dir / "state.json")

    def finish(self, outcome: str, exit_code: int, **kw: Any) -> int:
        self.state.update(outcome=outcome, exit=exit_code, finished=now_utc().isoformat(), **kw)
        self.save()
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / "last.json").write_text(json.dumps(self.state, indent=1, default=str))
        self.log(f"RESULT {outcome} (exit {exit_code})")
        return exit_code


# ----------------------------------------------------------------------------- clone
def ensure_clone(run: Run, fetch: bool = True) -> Git:
    STATE.mkdir(parents=True, exist_ok=True)
    g = Git(CLONE)
    if not (CLONE / ".git").exists():
        run.log(f"cloning the fork into {CLONE} (hardlinked from {SEED} when present)")
        if SEED.exists():
            sh(["git", "clone", "--local", "--no-checkout", "-o", FORK, str(SEED), str(CLONE)], check=True, timeout=1800)
            g("remote", "set-url", FORK, FORK_URL)
            if sh(["git", "-C", str(CLONE), "remote", "get-url", UP]).returncode != 0:
                g("remote", "add", UP, UP_URL)
            g("remote", "set-url", UP, UP_URL)
        else:
            sh(["git", "clone", "--no-checkout", "-o", FORK, FORK_URL, str(CLONE)], check=True, timeout=3600)
            g("remote", "add", UP, UP_URL)
        g("config", "rerere.enabled", "true")
        g("config", "rerere.autoupdate", "true")
        g("config", "user.name", "hermes-upgrade")
        g("config", "user.email", "hermes-upgrade@delo.sh")
        g("config", "advice.detachedHead", "false")
        g("config", "core.hooksPath", "/dev/null")  # the global guards are for humans; the tool pushes only gated merges
    if fetch:
        run.log("fetching fork + upstream (tags included)")
        g("fetch", "-q", FORK, "--tags", "--prune", "--force", timeout=1800)
        g("fetch", "-q", UP, "--tags", "--force", timeout=1800)
    return g


def stable_tags(g: Git) -> list[dict]:
    out = g("for-each-ref", "--sort=-creatordate", "--format=%(refname:short)\t%(creatordate:unix)", "refs/tags")
    tags = []
    for line in out.splitlines():
        name, _, ts = line.partition("\t")
        if TAG_RE.match(name):
            tags.append({"name": name, "ts": float(ts or 0)})
    return tags


def select_tag(g: Git, explicit: str | None, holds: list[dict]) -> tuple[str | None, str]:
    if explicit:
        if g.rc("rev-parse", "-q", "--verify", f"refs/tags/{explicit}^{{commit}}") != 0:
            return None, f"{explicit} is not a tag in the clone"
        return explicit, "explicit --target"
    tag, why = pick_tag(stable_tags(g), time.time(), MIN_AGE_H * 3600, holds,
                        lambda t: g.rc("merge-base", "--is-ancestor", t, f"{UP}/main") == 0)
    return (tag["name"] if tag else None), why


# ----------------------------------------------------------------------------- install precheck
def install_state() -> dict[str, Any]:
    g = Git(INSTALL)
    st: dict[str, Any] = {"install": str(INSTALL)}
    try:
        st["head"] = g("rev-parse", "HEAD")
        st["branch"] = g("symbolic-ref", "-q", "--short", "HEAD", check=False)
        st["tracks"] = g("rev-parse", "--abbrev-ref", "@{u}", check=False)
        st["dirty_tracked"] = g("status", "--porcelain", "--untracked-files=no").splitlines()
    except RuntimeError as exc:
        st["error"] = str(exc)
    gs = {}
    try:
        gs = json.loads((HERMES_HOME / "gateway_state.json").read_text())
    except (OSError, ValueError):
        pass
    st["gateway"] = {"state": gs.get("gateway_state"), "code_sha": gs.get("code_sha"),
                     "served": sorted(gs.get("served_profiles") or []),
                     "parked": sorted((gs.get("parked_profiles") or {}).keys()),
                     "platforms": {k: v.get("state") for k, v in (gs.get("platforms") or {}).items()},
                     "active_agents": gs.get("active_agents")}
    return st


def deploy_blockers(st: dict[str, Any], fork_main: str) -> list[str]:
    b = []
    if st.get("error"):
        b.append(f"install unreadable: {st['error']}")
        return b
    if st.get("branch") != "main":
        b.append(f"install is on {st.get('branch') or 'a detached HEAD'}, not main")
    if st.get("tracks") != f"{FORK}/main":
        b.append(f"install main tracks {st.get('tracks')!r}, not {FORK}/main")
    if st.get("head") != fork_main:
        b.append(f"install HEAD {str(st.get('head'))[:10]} != {FORK}/main {fork_main[:10]} (an unpushed or undeployed commit)")
    if st.get("dirty_tracked"):
        b.append(f"install has {len(st['dirty_tracked'])} uncommitted tracked change(s)")
    if st["gateway"].get("state") not in ("running", "degraded"):
        b.append(f"gateway is {st['gateway'].get('state')}")
    return b


# ----------------------------------------------------------------------------- inventory
def run_inventory(g: Git, ref: str, upstream: str, tag: str | None = None, preserve: bool = False) -> tuple[bool, str]:
    """Run the fork's own checker from a throwaway export of `ref` (so a candidate checks itself)."""
    with tempfile.TemporaryDirectory(prefix="hu-inv-") as td:
        try:
            script = g("show", f"{ref}:scripts/fork_inventory.py")
        except RuntimeError:
            return False, f"{ref} has no scripts/fork_inventory.py (the fork inventory is missing)"
        sp = Path(td) / "fork_inventory.py"
        sp.write_text(script)
        cmd = [sys.executable, str(sp), "preserve" if preserve else "check", "--repo", str(g.path), "--ref", ref,
               "--upstream", upstream]
        if preserve:
            cmd += ["--tag", tag or ""]
        r = sh(cmd, timeout=900)
        return r.returncode == 0, (r.stdout + r.stderr).strip()


# ----------------------------------------------------------------------------- tickets
def ticket_cwd() -> Path:
    """px resolves the board from .project.json, which the hardlinked pipeline clone does not carry."""
    for d in (SEED, CLONE, INSTALL):
        if (d / ".project.json").exists():
            return d
    return SEED


def file_ticket(run: Run, key: str, title: str, body: str, priority: str = "high", state: str = "Todo",
                labels: str = "hermes-upgrade") -> str:
    """One idempotent HERMES ticket per key. px resolves the board from the clone's .project.json."""
    r = sh(["px", "task", "create", title, "--description", body, "--priority", priority, "--labels", labels,
            "--state", state, "--idempotency-key", key], cwd=ticket_cwd(), timeout=180)
    out = (r.stdout + r.stderr).strip()
    run.log(f"ticket {key}: rc={r.returncode} {out[:200]}")
    m = re.search(r"\b([A-Z]{2,8}-\d+)\b", out)
    if r.returncode and m and "idempotency key is already used" in out:
        # A later run of the same key carries new evidence (another gate, another candidate): px refuses a
        # second create with a different payload, so the update goes onto the existing ticket as a comment.
        c = sh(["px", "comment", m.group(1), "-m", f"{title}\n\n{body}"], cwd=ticket_cwd(), timeout=180)
        run.log(f"ticket {key}: updated {m.group(1)} by comment rc={c.returncode}")
        return m.group(1)
    return m.group(1) if m else (out[:60] if r.returncode else "filed")


# ----------------------------------------------------------------------------- gates
def live_python() -> Path | None:
    try:
        facts = next((HERMES_HOME / "installs").glob("*/facts.json"))
        env = json.loads(facts.read_text())["packages"]["venv"]["environment"]
        py = Path(env) / "bin/python"
        return py if py.exists() else None
    except (StopIteration, OSError, KeyError, ValueError):
        return None


def live_extras() -> list[str]:
    try:
        facts = next((HERMES_HOME / "installs").glob("*/facts.json"))
        return list(json.loads(facts.read_text())["packages"]["venv"]["extras"])
    except (StopIteration, OSError, KeyError, ValueError):
        return []


def fork_test_files(g: Git, ref: str) -> list[str]:
    text = g("show", f"{ref}:fork/inventory.toml")
    rows = tomllib.loads(text).get("row", [])
    files: set[str] = set()
    for r in rows:
        if r.get("status") in ("retained", "upstream-pr"):
            for t in r.get("tests", []):
                if g.rc("cat-file", "-e", f"{ref}:{t}") == 0:
                    files.add(t)
    return sorted(files)


def failed_files(text: str) -> list[str]:
    """Files the runner marked failed. Its progress prefix is `[ 12.0% | 5/~40 | ✓9 | ✗ 0] ✗ tests/x.py (1e, 3s)`:
    only the status mark right before the path counts; a bare `✗` in the counters is not a failure."""
    return sorted(set(re.findall(r"\]\s+✗\s+(tests/\S+?\.py)\b", text)))


def failed_ids(text: str) -> list[str]:
    """pytest short-summary ids the runner echoes: `FAILED tests/x.py::test_y` and, for a file that cannot
    be collected, `ERROR tests/x.py`. Comparing ids (not files) keeps a collection error on the old fork from
    hiding a real test failure on the candidate."""
    return sorted(set(re.findall(r"(?:FAILED|ERROR) (tests/[^\s]+?\.py(?:::[^\s]+)?)", text)))


def run_tests(tree: Path, files: list[str], run: Run, tag: str, timeout: int = 7200) -> dict[str, Any]:
    """scripts/run_tests.sh keeps per-file subprocess isolation. Returns {failed: [files], rc, tail}."""
    if not files:
        return {"failed": [], "rc": 0, "tail": "no test files"}
    r = sh(heavy(["scripts/run_tests.sh", "-q", *files]), cwd=tree, timeout=timeout)
    text = r.stdout + r.stderr
    (run.dir / f"tests-{tag}.log").write_text(text)
    failed = failed_files(text)
    ids, flaky = split_flaky(failed_ids(text), failed)
    return {"failed": failed, "ids": ids, "flaky": flaky, "rc": r.returncode,
            "tail": "\n".join(text.strip().splitlines()[-6:])}


def split_flaky(ids: list[str], failed: list[str]) -> tuple[list[str], list[str]]:
    """run_tests.sh retries a failing file and echoes the first attempt's `FAILED` lines even when the retry
    passes (`⚠ FLAKY`). Only a file the runner finally marks ✗ fails; ids from other files are flakes, which a
    gate reports but does not count (a 5s thread wait under a loaded box is not a regression)."""
    final = set(failed)
    kept = [i for i in ids if i.split("::")[0] in final]
    flaky = sorted({i.split("::")[0] for i in ids if i.split("::")[0] not in final})
    return kept, flaky


def worktree(g: Git, name: str, ref: str) -> Path:
    path = STATE / f"wt-{name}"
    if path.exists():
        g("worktree", "remove", "--force", str(path), check=False)
        shutil.rmtree(path, ignore_errors=True)
    g("worktree", "prune")
    g("worktree", "add", "--detach", str(path), ref)
    return path


def gate_g1(ctx: dict) -> tuple[bool, str]:
    ok, out = run_inventory(ctx["g"], ctx["candidate"], f"{UP}/main", tag=ctx["tag"], preserve=True)
    return ok, out[-1500:]


def gate_g2(ctx: dict) -> tuple[bool, str]:
    g, run = ctx["g"], ctx["run"]
    files = fork_test_files(g, ctx["candidate"])
    cand_tree = worktree(g, "cand", ctx["candidate"])
    res = run_tests(cand_tree, files, run, "g2-candidate")
    flaky = f"; flaky (passed on retry): {res['flaky']}" if res.get("flaky") else ""
    if not res["failed"] and res["rc"] == 0:
        return True, f"{len(files)} fork test files pass{flaky}"
    base_tree = worktree(g, "base", f"{FORK}/main")
    base = run_tests(base_tree, res["failed"] or files, run, "g2-baseline")
    new_ids = sorted(set(res["ids"]) - set(base["ids"]))
    new = new_ids or sorted(set(res["failed"]) - set(base["failed"]))
    if base["rc"] != 0 and not base["failed"]:
        return False, f"the baseline run on the old fork failed without naming a file (rc={base['rc']}): not a usable baseline\n{base['tail']}"
    if not new and res["failed"]:
        return True, f"{len(res['failed'])} failing file(s), all failing on the old fork too: {res['failed'][:5]}{flaky}"
    return False, f"new failures vs the old fork: {new or 'runner rc=%s' % res['rc']}\n{res['tail']}"


def g3_files(tree: Path) -> list[str]:
    files: set[str] = set()
    for pat in FLEET_TESTS_G3:
        p = tree / pat
        if p.is_dir():
            files |= {str(f.relative_to(tree)) for f in p.rglob("test_*.py")}
        else:
            files |= {str(f.relative_to(tree)) for f in tree.glob(pat)}
    return sorted(files - G3_EXCLUDE)


def gate_g3(ctx: dict) -> tuple[bool, str]:
    g, run, tag = ctx["g"], ctx["run"], ctx["tag"]
    cand_tree = worktree(g, "cand", ctx["candidate"])
    files = g3_files(cand_tree)
    res = run_tests(cand_tree, files, run, "g3-candidate", timeout=14400)
    if not res["failed"]:
        return True, f"{len(files)} fleet-critical upstream test files pass"
    cache = STATE / "baseline" / f"{tag}.json"
    base_failed: list[str]
    if cache.exists():
        base_failed = json.loads(cache.read_text())["failed"]
    else:
        base_tree = worktree(g, "base", tag)
        base = run_tests(base_tree, res["failed"], run, "g3-pristine", timeout=14400)
        base_failed = base["failed"]
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"failed": base_failed, "checked": res["failed"]}))
    new = sorted(set(res["failed"]) - set(base_failed))
    return (not new), (f"{len(res['failed'])} failing, {len(new)} not failing on pristine {tag}: {new[:8]}")


def parse_extras(pyproject: str) -> list[str]:
    data = tomllib.loads(pyproject)
    return sorted((data.get("project", {}).get("optional-dependencies") or {}).keys())


def gate_g4(ctx: dict) -> tuple[bool, str]:
    g, tag = ctx["g"], ctx["tag"]
    policy = load_policy()
    cand_extras = set(parse_extras(g("show", f"{ctx['candidate']}:pyproject.toml")))
    mapped = (policy.get("extras") or {})
    problems = []
    for e in live_extras():
        if e in cand_extras:
            continue
        if e in mapped:
            if mapped[e]:
                if mapped[e] not in cand_extras:
                    problems.append(f"extra {e!r} maps to {mapped[e]!r}, which the candidate does not define")
            continue  # null = the fleet accepts the drop (reason is in the policy file)
        problems.append(f"the live dependency generation has extra {e!r}, which {tag} dropped; map or accept it in upgrade/config-policy.yaml (extras:)")
    py = live_python()
    if py is None:
        problems.append("no live venv python found (installs/*/facts.json)")
    else:
        pin = g("show", f"{ctx['candidate']}:.python-version", check=False).strip()
        have = sh([str(py), "-c", "import sys;print('%d.%d.%d' % sys.version_info[:3])"]).stdout.strip()
        if pin and not have.startswith(pin):
            problems.append(f".python-version pins {pin}, the live venv is {have}")
        if shutil.which("uv") and not ctx.get("no_resolve"):
            keep = [e for e in live_extras() if e in cand_extras and e != "all"]
            cand_tree = worktree(g, "cand", ctx["candidate"])
            # Resolve from inside the candidate tree: uv reads [tool.uv] (override-dependencies, e.g. the
            # pillow 13 override over browser-harness's exact pin) only from the project in the working
            # directory, so resolving the path from elsewhere reports conflicts the real install never has.
            spec = f".[{','.join(keep)}]" if keep else "."
            r = sh(heavy(["uv", "pip", "install", "--dry-run", "--python", str(py), "-e", spec]), cwd=cand_tree,
                   timeout=1800)
            if r.returncode != 0:
                problems.append("dependency resolution failed: " + (r.stderr or r.stdout).strip()[-300:])
    return (not problems), ("; ".join(problems) if problems else f"extras {sorted(live_extras())} all covered; live python {have}; resolves")


def gate_g5(ctx: dict) -> tuple[bool, str]:
    """Config migration on the SOURCES: base copy migrated by the candidate, fleet-owned keys put back,
    the deltas re-rendered in a scratch fleet home. The runtime never rewrites rendered configs."""
    g, run = ctx["g"], ctx["run"]
    policy = load_policy()
    py = live_python()
    if py is None:
        return False, "no live venv python to run the candidate's migrate_config"
    cand_tree = worktree(g, "cand", ctx["candidate"])
    base_src = HERMES_HOME / "config.yaml"
    with tempfile.TemporaryDirectory(prefix="hu-g5-") as td:
        scratch = Path(td) / "home"
        scratch.mkdir()
        shutil.copy2(base_src, scratch / "config.yaml")
        before = load_yaml(scratch / "config.yaml")
        code = ("import sys, json; sys.path.insert(0, %r); from hermes_cli.config import migrate_config; "
                "print(json.dumps(migrate_config(interactive=False, quiet=True), default=str))" % str(cand_tree))
        r = sh([str(py), "-I", "-c", code], env={"HERMES_HOME": str(scratch), "HOME": str(Path(td))}, timeout=600)
        if r.returncode != 0:
            return False, "candidate migrate_config failed: " + (r.stderr or r.stdout).strip()[-400:]
        after = load_yaml(scratch / "config.yaml")
        restored = []
        for item in policy.get("fleet_owned_keys", []):
            key = item["key"]
            want = before_val = dotted_get(before, key, "__missing__")
            if before_val == "__missing__":
                continue
            if dotted_get(after, key, "__missing__") != before_val:
                dotted_set(after, key, before_val)
                restored.append(f"{key}={before_val!r} ({item.get('reason', 'fleet-owned')})")
        fb, fa = flatten(before), flatten(after)
        added = sorted(set(fa) - set(fb))
        removed = sorted(set(fb) - set(fa))
        changed = sorted(k for k in set(fb) & set(fa) if fb[k] != fa[k])
        out = run.dir / "base-config.migrated.yaml"
        out.write_text(yaml.safe_dump(after, sort_keys=False, allow_unicode=True))
        report = {"added": added, "removed": removed, "changed": changed, "policy_restored": restored,
                  "version": [before.get("_config_version"), after.get("_config_version")]}
        (run.dir / "config-migration.json").write_text(json.dumps(report, indent=1, default=str))
        # re-render every delta against the migrated base in a scratch fleet home
        fleet = Path(td) / "fleet"
        (fleet / "profiles").mkdir(parents=True)
        shutil.copy2(out, fleet / "config.yaml")
        reg = HERMES_HOME / "agents-registry.yaml"
        if reg.exists():
            shutil.copy2(reg, fleet / "agents-registry.yaml")
        n = 0
        for d in (HERMES_HOME / "profiles").glob("*/config.delta.yaml"):
            (fleet / "profiles" / d.parent.name).mkdir()
            shutil.copy2(d, fleet / "profiles" / d.parent.name / "config.delta.yaml")
            n += 1
        env = {"HERMES_FLEET_HOME": str(fleet), "HERMES_AGENTS_REGISTRY": str(fleet / "agents-registry.yaml")}
        rr = sh([sys.executable, str(HERE / "hermes-profile-config.py"), "render", "--all"], env=env, timeout=900)
        render_ok = rr.returncode == 0
        detail = (f"version {report['version'][0]} -> {report['version'][1]}; +{len(added)} -{len(removed)} ~{len(changed)} keys; "
                  f"policy restored {len(restored)}: {restored}; rendered {n} deltas "
                  f"{'ok' if render_ok else 'FAILED: ' + (rr.stderr or rr.stdout).strip()[-300:]}")
        return render_ok, detail


def installed_plugin_roots(name: str) -> list[Path]:
    return [p for p in [HERMES_HOME / "plugins" / name, *(HERMES_HOME / "profiles").glob(f"*/plugins/{name}")] if (p / "plugin.yaml").exists()]


def fleet_hindsight_keys() -> dict[str, set[str]]:
    keys: dict[str, set[str]] = {}
    for p in (HERMES_HOME / "profiles").glob("*/hindsight/config.json"):
        try:
            for k in json.loads(p.read_text()):
                keys.setdefault(k, set()).add(p.parent.parent.name)
        except (OSError, ValueError):
            pass
    return keys


def resolvable_plugins(g: Git, ref: str) -> set[str]:
    """Plugin names a tree can load without anything installed: its catalog entries and the `name:` of every
    bundled plugins/**/plugin.yaml."""
    names = {Path(p).stem for p in g("ls-tree", "--name-only", ref, "plugin-catalog/", check=False).splitlines() if p.endswith(".yaml")}
    r = sh(["git", "-C", str(g.path), "grep", "-h", "-E", "^name:", ref, "--", "plugins/*plugin.yaml", "plugins/**/plugin.yaml"], timeout=120)
    for line in r.stdout.splitlines():
        names.add(re.sub(r"""^name:\s*|["']""", "", line).strip())
    return names


def standalone_plugins() -> set[str]:
    """Plugins installed outside the tree on purpose: the fleet home's and every profile's plugins/ dirs."""
    roots = [HERMES_HOME / "plugins", *(HERMES_HOME / "profiles").glob("*/plugins")]
    return {d.name for r in roots if r.is_dir() for d in r.iterdir() if (d / "plugin.yaml").exists()}


def gate_g6(ctx: dict) -> tuple[bool, str]:
    """Plugins: every plugin an enabled profile uses that the DEPLOYED fork can load is still loadable on the
    candidate (bundled, catalog, installed standalone, or a move recorded in upgrade/config-policy.yaml with
    its target present), and the Hindsight version the candidate pins reads every key the fleet writes into
    hindsight/config.json. An enabled name the old fork could not load either (a stale entry) is not a regression."""
    g, tag = ctx["g"], ctx["tag"]
    policy = load_policy()
    problems: list[str] = []
    cand = ctx["candidate"]
    new_names = resolvable_plugins(g, cand)
    old_names = resolvable_plugins(g, f"{FORK}/main")
    standalone = standalone_plugins()
    moved = {str(k): str(v) for k, v in ((policy.get("plugins") or {}).get("moved") or {}).items()}
    enabled: dict[str, set[str]] = {}
    for cfg in (HERMES_HOME / "profiles").glob("*/config.yaml"):
        try:
            data = load_yaml(cfg)
        except Exception:  # noqa: BLE001
            continue
        for name in (data.get("plugins") or {}).get("enabled") or []:
            enabled.setdefault(str(name).split("/")[-1], set()).add(cfg.parent.name)
    left_core = set((policy.get("plugins") or {}).get("left_core") or [])
    stale = []
    for name, profs in sorted(enabled.items()):
        if name in new_names or name in left_core or name in standalone:
            continue
        if name in moved:
            if moved[name] not in new_names:
                problems.append(f"plugin {name!r} moved to {moved[name]!r} by policy, but {tag} has no {moved[name]!r}")
            continue
        if name not in old_names:
            stale.append(name)  # enabled but not loadable on the deployed fork either: nothing to lose
            continue
        problems.append(f"plugin {name!r} (enabled by {len(profs)} profile(s)) loads on the deployed fork but is not in {tag}'s tree or catalog, "
                        f"not installed standalone and not mapped in upgrade/config-policy.yaml (plugins.moved)")
    pin_text = g("show", f"{cand}:plugin-catalog/hindsight.yaml", check=False)
    pin = yaml.safe_load(pin_text) if pin_text else {}
    pin_ver = str((pin or {}).get("version") or (pin or {}).get("pin") or "")
    roots = installed_plugin_roots("hindsight")
    by_ver: dict[str, Path] = {}
    for r in roots:
        try:
            by_ver[str(load_yaml(r / "plugin.yaml").get("version"))] = r
        except Exception:  # noqa: BLE001
            pass
    note = f"hindsight catalog pin {pin_ver or '?'}; installed versions {sorted(by_ver)}; stale enabled entries (not loadable before either): {stale}"
    pin_sha = str((pin or {}).get("sha") or "")
    ref_root = None
    for root in roots:
        try:
            sidecar = json.loads((root / ".hermes-catalog.json").read_text())
            if pin_sha and sidecar.get("sha") == pin_sha:
                ref_root = root
                break
        except (OSError, ValueError):
            continue
    if ref_root is None:
        problems.append(f"Hindsight candidate pin {pin_sha or '?'} is not installed; cannot verify its vocabulary offline")
    else:
        src = "\n".join(p.read_text(errors="ignore") for p in ref_root.rglob("*.py")
                        if not any(part in ("test", "tests") for part in p.relative_to(ref_root).parts)
                        and not p.name.startswith("test_") and not p.name.endswith("_test.py"))
        accepted = {a["key"] for a in (policy.get("plugins") or {}).get("hindsight_unread_ok", [])}
        for k, profs in sorted(fleet_hindsight_keys().items()):
            if k not in src and k not in accepted:
                problems.append(f"fleet writes hindsight key {k!r} ({len(profs)} profiles) but the plugin version the candidate runs does not read it (HERMES-11)")
    return (not problems), ("; ".join(problems) if problems else note)


def gate_g7(ctx: dict) -> tuple[bool, str]:
    """Candidate smoke: the live interpreter imports the candidate's entry points under a scratch home.
    (The transient canary gateway of the design is a follow-up; this catches broken shims and imports.)"""
    g = ctx["g"]
    py = live_python()
    if py is None:
        return False, "no live venv python"
    cand_tree = worktree(g, "cand", ctx["candidate"])
    mods = ["hermes_cli.main", "gateway.run", "run_agent", "cli", "hermes_cli.config", "tools.calls", "approval.gate"]
    probe = (
        "import sys, importlib, json\n"
        f"sys.path.insert(0, {str(cand_tree)!r})\n"
        "bad = {}\n"
        f"for m in {mods!r}:\n"
        "    try:\n"
        "        importlib.import_module(m)\n"
        "    except ModuleNotFoundError as e:\n"
        "        if e.name == m: continue  # a module this tag never had\n"
        "        bad[m] = repr(e)\n"
        "    except Exception as e:\n"
        "        bad[m] = repr(e)[:200]\n"
        "print(json.dumps(bad))\n")
    with tempfile.TemporaryDirectory(prefix="hu-g7-") as td:
        r = sh([str(py), "-I", "-c", probe], cwd=td, env={"HERMES_HOME": td, "HOME": td, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=600)
    if r.returncode != 0:
        return False, "import probe crashed: " + (r.stderr or r.stdout).strip()[-400:]
    try:
        bad = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return False, "import probe printed nothing parseable: " + r.stdout[-200:]
    return (not bad), (f"imports fail: {bad}" if bad else f"{len(mods)} entry modules import under the live interpreter")


GATES: dict[str, Callable[[dict], tuple[bool, str]]] = {
    "G1": gate_g1, "G2": gate_g2, "G3": gate_g3, "G4": gate_g4, "G5": gate_g5, "G6": gate_g6, "G7": gate_g7}


def run_gates(ctx: dict, names: list[str], keep_going: bool) -> bool:
    run: Run = ctx["run"]
    all_ok = True
    for n in names:
        t0 = time.time()
        run.step(f"gate {n} {GATE_NAMES[n]}")
        try:
            ok, detail = GATES[n](ctx)
        except Exception as exc:  # noqa: BLE001 - a gate that crashes is a failed gate
            ok, detail = False, f"gate crashed: {exc!r}"
        run.state["gates"][n] = {"ok": ok, "detail": detail[-2000:], "seconds": round(time.time() - t0, 1)}
        run.save()
        run.log(f"   {n} {'PASS' if ok else 'FAIL'} ({time.time() - t0:.0f}s): {detail[:300]}")
        all_ok = all_ok and ok
        if not ok and not keep_going:
            break
    return all_ok


# ----------------------------------------------------------------------------- deploy
def catalog_skew(g: Git, ref: str) -> list[dict]:
    rows = []
    roots = [HERMES_HOME / "plugins", *(HERMES_HOME / "profiles").glob("*/plugins")]
    for root in roots:
        if root.is_symlink() or not root.is_dir():
            continue
        metadata = root / ".install-metadata.json"
        if not metadata.exists():
            continue
        records = json.loads(metadata.read_text())
        for name, rec in sorted(records.items()):
            if not isinstance(rec, dict) or rec.get("pinned") is not True or not isinstance(rec.get("catalog"), dict):
                continue
            path = root / name
            if path.is_symlink() or not path.is_dir() or Path(name).name != name:
                continue
            catalog_name = rec["catalog"].get("name") or name
            if Path(catalog_name).name != catalog_name:
                raise RuntimeError(f"invalid catalog name {catalog_name!r}")
            text = g("show", f"{ref}:plugin-catalog/{catalog_name}.yaml", check=False)
            entry = yaml.safe_load(text) if text else None
            if not isinstance(entry, dict) or not entry.get("sha"):
                raise RuntimeError(f"catalog entry missing or unpinned: {catalog_name} at {ref}")
            if not isinstance(entry.get("repo"), str) or not entry["repo"]:
                raise RuntimeError(f"catalog entry missing repo: {catalog_name} at {ref}")
            rows.append({"home": root.parent, "path": path, "name": catalog_name,
                         "repo": entry["repo"], "subdir": entry.get("subdir") or "",
                         "tier": entry.get("tier") or "", "installed": rec.get("revision") or "",
                         "wanted": str(entry["sha"])})
    return rows


def snapshot_plugins(snap: Path, rows: list[dict]) -> None:
    dest = snap / "plugins"
    dest.mkdir(parents=True, exist_ok=True)
    homes = set()
    for row in rows:
        rel = row["path"].relative_to(HERMES_HOME)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            continue
        with tempfile.TemporaryDirectory(prefix="plugin-snapshot-", dir=snap) as tmp:
            staged = Path(tmp) / "tree"
            shutil.copytree(row["path"], staged, symlinks=True)
            os.replace(staged, target)
        homes.add(row["home"])
    for home in homes:
        metadata = home / "plugins/.install-metadata.json"
        target = dest / metadata.relative_to(HERMES_HOME)
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="metadata-snapshot-", dir=snap) as tmp:
            staged = Path(tmp) / "metadata"
            shutil.copy2(metadata, staged)
            os.replace(staged, target)


def restore_plugins(snap: Path) -> None:
    dest = snap / "plugins"
    if not dest.exists():
        return
    roots = [dest / "plugins", *(dest / "profiles").glob("*/plugins")]
    for root in roots:
        if not root.is_dir():
            continue
        live = HERMES_HOME / root.relative_to(dest)
        for item in root.iterdir():
            target = live / item.name
            if item.is_dir() and not item.is_symlink():
                if target.is_symlink() or target.is_file():
                    target.unlink()
                elif target.exists():
                    shutil.rmtree(target)
                shutil.copytree(item, target, symlinks=True)
            elif item.name == ".install-metadata.json":
                shutil.copy2(item, target)


def preflight_plugin(row: dict) -> None:
    """Refuse renamed destinations before an installer can replace an unsnapshotted tree."""
    subdir = row["subdir"]
    if subdir and (Path(subdir).is_absolute() or ".." in Path(subdir).parts or "#" in subdir):
        raise RuntimeError(f"invalid plugin subdir: {subdir!r}")
    if "#" in row["repo"] or not row["repo"].startswith(("https://", "http://", "file://", "ssh://", "git@")):
        raise RuntimeError("catalog repo must be an explicit Git URL without a fragment")
    with tempfile.TemporaryDirectory(prefix="hermes-plugin-preflight-") as tmp:
        for args in (["git", "init", "-q", tmp],
                     ["git", "-C", tmp, "fetch", "-q", "--depth=1", row["repo"], row["wanted"]]):
            result = sh(args, timeout=600)
            if result.returncode:
                raise RuntimeError(f"plugin preflight failed: {(result.stderr or result.stdout)[-400:]}")
        manifest = None
        for filename in ("plugin.yaml", "plugin.yml"):
            path = f"{subdir}/{filename}" if subdir else filename
            result = sh(["git", "-C", tmp, "show", f"FETCH_HEAD:{path}"], timeout=60)
            if result.returncode == 0:
                manifest = yaml.safe_load(result.stdout)
                break
        if not isinstance(manifest, dict) or manifest.get("name") != row["path"].name:
            raise RuntimeError(f"plugin {row['name']} destination differs from installed {row['path'].name}; refusing rename")


def converge_plugins(rows: list[dict], snap: Path) -> None:
    changed = [row for row in rows if row["installed"] != row["wanted"]]
    if not changed:
        return
    py = live_python()
    if py is None:
        raise RuntimeError("no live venv python")
    for row in changed:
        preflight_plugin(row)
    snapshot_plugins(snap, changed)

    def install(row: dict) -> None:
        identifier = row["repo"] + (f"#{row['subdir']}" if row["subdir"] else "")
        catalog = {"name": row["name"], "repo": row["repo"], "tier": row["tier"], "pin": row["wanted"]}
        code = (f"import sys; sys.path.insert(0, {str(INSTALL)!r}); "
                "from hermes_cli.plugins_cmd import _install_plugin_core; "
                f"_install_plugin_core({identifier!r}, force=True, ref={row['wanted']!r}, "
                f"reviewed_pin={row['wanted']!r}, catalog={catalog!r}, assume_deps_consent=True)")
        args = [str(py), "-I", "-c", code]
        r = sh(args, env={"HERMES_HOME": str(row["home"])}, timeout=1800)
        if r.returncode:
            raise RuntimeError(f"plugin {row['name']} at {row['home']} failed: {(r.stderr or r.stdout)[-400:]}")
        metadata = json.loads((row["path"].parent / ".install-metadata.json").read_text())
        record = metadata.get(row["path"].name, {})
        provenance = record.get("catalog") or {}
        if (record.get("pinned") is not True or record.get("revision") != row["wanted"]
                or provenance.get("repo") != row["repo"] or provenance.get("sha") != row["wanted"]
                or record.get("source") != identifier):
            raise RuntimeError(f"plugin {row['name']} install provenance mismatch")

    # Each row is its own profile home and plugin dir. Run serially (one install a minute) the v1.0.0
    # deploy spent 49 min here with the tree already swapped (HERMES-19); a pool keeps that window short.
    # Rows sharing one plugin dir stay in one worker, in order.
    groups: dict[str, list[dict]] = {}
    for row in changed:
        groups.setdefault(str(row["path"].parent), []).append(row)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(8, len(groups))) as pool:
        for fut in [pool.submit(lambda rows: [install(r) for r in rows], rows) for rows in groups.values()]:
            fut.result()
    remaining = [r for r in catalog_skew(Git(INSTALL), "HEAD") if r["installed"] != r["wanted"]]
    if remaining:
        raise RuntimeError(f"plugins remain skewed after install: {remaining}")


def venv_sync_cmd(root: Path, py: Path, extra: list[str] | None = None) -> list[str]:
    vs = (f"import sys; sys.path.insert(0, {str(root)!r}); from hermes_cli.venv_sync import main; "
          "raise SystemExit(main(sys.argv[1:]))")
    return [str(py), "-I", "-c", vs, "--project-root", str(root), *(extra or [])]


def wait_checkout_free(run: Run, timeout: int = 1200) -> bool:
    """Wait until no Hermes process holds the install's checkout lock (``.git/hermes-update.lock``).
    Any `hermes` launch may take it for a launch-time repair (a Candybar cron run held it 5+ min on
    2026-12-10) and an update tail refuses at once while it is held (HERMES-19). Probe only: the
    lock is released immediately, so the next step takes it for itself."""
    path = INSTALL / ".git" / "hermes-update.lock"
    deadline = time.monotonic() + timeout
    noted = False
    while True:
        try:
            fd = os.open(path, os.O_RDONLY)
        except FileNotFoundError:
            return True
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            if not noted:
                holder = path.read_text(errors="ignore").split("\n", 1)[0].strip()
                run.log(f"checkout lock held (holder pid {holder or '?'}); waiting up to {timeout}s")
                noted = True
            time.sleep(5)
        finally:
            os.close(fd)


def swap(run: Run, to_sha: str, config_from: Path | None, *, allow_reset: bool = False) -> tuple[bool, str]:
    """The deploy swap, in the install. ff-only for an upgrade; reset only for a rollback."""
    g = Git(INSTALL)
    py = live_python()
    if py is None:
        return False, "no live venv python"
    if g("status", "--porcelain", "--untracked-files=no"):
        return False, "install has uncommitted tracked changes"
    g("fetch", "-q", FORK)
    # untracked files that new tracked paths would overwrite
    new_paths = set(g("diff", "--name-only", "--diff-filter=A", "HEAD", to_sha).splitlines())
    untracked = set(g("ls-files", "--others", "--exclude-standard").splitlines())
    clash = sorted(new_paths & untracked)
    if clash:
        return False, f"untracked install files would be overwritten: {clash[:5]}"
    if not wait_checkout_free(run):
        return False, "the install's checkout lock stayed held for 20 min; another Hermes update owns it"
    if allow_reset:
        g("reset", "--hard", to_sha)
    else:
        g("merge", "--ff-only", to_sha)
    env = {"HERMES_HOME": str(HERMES_HOME)}
    # The deploy window (tree swapped, gateway still on the old code) runs at normal weight: under `heavy`
    # (CPUWeight=10) a busy box starved the v1.0.0 product builds past the timeout (HERMES-19). Each step
    # streams to the run dir, so a failure or timeout shows where it stood.
    r = sh(venv_sync_cmd(INSTALL, py), env=env, timeout=3600, log=run.dir / "deploy-venv-sync.log")
    if r.returncode != 0:
        return False, "venv_sync failed: " + (r.stderr or r.stdout).strip()[-400:]
    r = sh(venv_sync_cmd(INSTALL, py, ["--check"]), env=env, timeout=600)
    if "current" not in (r.stdout + r.stderr).lower() or "would-sync" in (r.stdout + r.stderr).lower():
        return False, "venv_sync --check is not 'current': " + (r.stdout + r.stderr).strip()[-300:]
    finish = [str(py), "-I", "-B", "-u", str(INSTALL / "hermes_cli/source_completion.py"), "--source", str(INSTALL),
              "--finish-update"]
    for attempt in range(3):
        if not wait_checkout_free(run):
            return False, "the install's checkout lock stayed held for 20 min; another Hermes update owns it"
        r = sh(finish, env=env, timeout=3600, log=run.dir / f"deploy-finish-update-{attempt + 1}.log")
        if r.returncode == 0 or "already running" not in (r.stdout + r.stderr):
            break
        run.log(f"finish-update attempt {attempt + 1} lost the checkout lock to another Hermes process; retrying")
    if r.returncode != 0:
        return False, "source_completion --finish-update failed: " + (r.stderr or r.stdout).strip()[-300:]
    if config_from and config_from.exists():
        base = HERMES_HOME / "config.yaml"
        shutil.copy2(base, run.dir / "config.yaml.pre-swap")
        tmp = base.with_suffix(".yaml.tmp")
        shutil.copy2(config_from, tmp)
        os.replace(tmp, base)
        r = sh([sys.executable, str(HERE / "hermes-profile-config.py"), "render", "--all"], timeout=900)
        if r.returncode != 0:
            return False, "render --all failed: " + (r.stderr or r.stdout).strip()[-300:]
    if not allow_reset:
        try:
            converge_plugins(catalog_skew(g, "HEAD"), run.dir / "snapshot")
        except Exception as exc:  # deploy must use its rollback path even when a plugin operation raises
            return False, f"plugin convergence failed: {exc}"
    return True, f"install at {to_sha[:10]}"


def snapshot(run: Run) -> Path:
    snap = run.dir / "snapshot"
    snap.mkdir(exist_ok=True)
    shutil.copy2(HERMES_HOME / "config.yaml", snap / "config.yaml")
    for d in (HERMES_HOME / "profiles").glob("*/config.delta.yaml"):
        (snap / "deltas").mkdir(exist_ok=True)
        shutil.copy2(d, snap / "deltas" / f"{d.parent.name}.yaml")
    for h in (HERMES_HOME / "profiles").glob("*/hindsight/config.json"):
        (snap / "hindsight").mkdir(exist_ok=True)
        shutil.copy2(h, snap / "hindsight" / f"{h.parent.parent.name}.json")
    (snap / "install.json").write_text(json.dumps(install_state(), indent=1))
    return snap


def restore_snapshot(snap: Path) -> None:
    restore_plugins(snap)
    if (snap / "config.yaml").exists():
        shutil.copy2(snap / "config.yaml", HERMES_HOME / "config.yaml")
    for d in (snap / "deltas").glob("*.yaml") if (snap / "deltas").exists() else []:
        dest = HERMES_HOME / "profiles" / d.stem / "config.delta.yaml"
        if dest.parent.exists():
            shutil.copy2(d, dest)
    for h in (snap / "hindsight").glob("*.json") if (snap / "hindsight").exists() else []:
        dest = HERMES_HOME / "profiles" / h.stem / "hindsight/config.json"
        if dest.parent.exists():
            shutil.copy2(h, dest)
    sh([sys.executable, str(HERE / "hermes-profile-config.py"), "render", "--all"], timeout=900)


def restart_gateway(run: Run, reason: str, expect_sha: str | None = None, boot_wait: int = 1800) -> bool:
    """The one coalesced restart. Fallback ordering until infra grows `--between` (HERMES ticket): the
    swap has already put the new code on disk; the restart waits for idle and drains the old process.

    hermes-gateway-restart's own clock (HGR_RESTART_TIMEOUT) covers drain + stop + boot. On 2026-12-10 the
    old gateway drained for 28 min and the clock ran out 74 s into the v1.0.0 boot; the deploy rolled
    back a gateway that was still starting, and the rollback's tree reset crashed it mid-import (HERMES-19).
    So the clock is widened, and when it still runs out the gateway is judged by gateway_state.json: a
    gateway that reports ``running``/``degraded`` on ``expect_sha`` within ``boot_wait`` is a success."""
    run.log(f"hermes-gateway-restart --reason {reason!r}")
    # The clock that ran out on 2026-12-11/12 is the readiness wait (--boot-timeout, default 10 min), which
    # starts once `hermes gateway restart` returns and so also covers the old process's drain.
    r = sh([str(HOME / ".local/bin/hermes-gateway-restart"), "--reason", reason, "--foreground",
            "--boot-timeout", "45"], timeout=7200, env={"HGR_RESTART_TIMEOUT": "3600"})
    run.log((r.stdout + r.stderr).strip()[-600:])
    if r.returncode == 0 or not expect_sha:
        return r.returncode == 0
    run.log(f"restart helper gave up; waiting up to {boot_wait}s for the gateway to report running on {expect_sha[:10]}")
    deadline = time.monotonic() + boot_wait
    while time.monotonic() < deadline:
        gw = install_state()["gateway"]
        if gw.get("code_sha") == expect_sha and gw.get("state") in ("running", "degraded"):
            run.log(f"gateway is {gw['state']} on {expect_sha[:10]}")
            return True
        time.sleep(15)
    gw = install_state()["gateway"]
    run.log(f"gateway still {gw.get('state')} on {str(gw.get('code_sha'))[:10]} after {boot_wait}s")
    return False


def verify(run: Run, expect_sha: str, before: dict[str, Any]) -> tuple[bool, list[str]]:
    fails: list[str] = []
    st = install_state()
    gw = st["gateway"]
    if gw.get("state") not in ("running", "degraded"):
        fails.append(f"H1 gateway is {gw.get('state')}")
    if gw.get("code_sha") != expect_sha:
        fails.append(f"H2 gateway code_sha {str(gw.get('code_sha'))[:10]} != promoted {expect_sha[:10]}")
    if set(before["served"]) - set(gw["served"]):
        fails.append(f"H2 served profiles dropped: {sorted(set(before['served']) - set(gw['served']))[:8]}")
    if set(gw["parked"]) - set(before["parked"]):
        fails.append(f"H2 profiles parked since deploy: {sorted(set(gw['parked']) - set(before['parked']))[:8]}")
    lost = [k for k, v in before["platforms"].items() if v == "connected" and gw["platforms"].get(k) != "connected"]
    if lost:
        fails.append(f"H2 adapters connected before and not now: {lost[:8]}")
    since = (now_utc() - dt.timedelta(minutes=45)).strftime("%Y-%m-%d %H:%M:%S")
    j = sh(["journalctl", "--user", "-u", "hermes-gateway", "--since", since, "--no-pager", "-q"], timeout=120).stdout
    bad = [ln for ln in j.splitlines() if re.search(r"ImportError|ModuleNotFoundError|plugin.*(load|import).*fail|A2A: could not bind", ln)]
    if bad:
        fails.append(f"H3 {len(bad)} boot error line(s): {bad[0][:200]}")
    r = sh([sys.executable, str(HERE / "hermes-single-install-check.py")], timeout=300)
    if r.returncode != 0:
        fails.append("H5 single-install-check: " + (r.stdout + r.stderr).strip()[-200:])
    r = sh([sys.executable, str(HERE / "hermes-profile-config.py"), "check"], timeout=600)
    if r.returncode != 0:
        fails.append("H6 profile config drift: " + (r.stdout + r.stderr).strip()[-200:])
    try:
        with urllib.request.urlopen("http://127.0.0.1:9900/", timeout=10) as resp:
            if resp.status >= 500:
                fails.append(f"H4 A2A root answered {resp.status}")
    except urllib.error.HTTPError as exc:  # 401 without the bearer is a live listener
        if exc.code >= 500:
            fails.append(f"H4 A2A root answered {exc.code}")
    except Exception as exc:  # noqa: BLE001
        fails.append(f"H4 A2A listener unreachable: {exc!r}")
    try:
        skew = [r for r in catalog_skew(Git(INSTALL), "HEAD") if r["installed"] != r["wanted"]]
        if skew:
            run.log(f"H7 WARNING catalog plugin skew: {len(skew)} install(s)")
    except Exception as exc:  # reporting is non-fatal for existing fleet drift
        run.log(f"H7 WARNING cannot inspect catalog plugins: {exc}")
    return (not fails), fails


# ----------------------------------------------------------------------------- pipeline
def lock_or_exit() -> Any:
    STATE.mkdir(parents=True, exist_ok=True)
    fh = open(STATE / "lock", "w")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another hermes-upgrade run holds the lock", file=sys.stderr)
        sys.exit(2)
    return fh


def conflict_ticket(run: Run, tag: str, files: list[str], mapped: dict[str, list[str]], old: str) -> str:
    rows = sorted({r for v in mapped.values() for r in v})
    body = "\n".join([
        f"[hermes-upgrade] Merging {tag} into delorenj/main ({old[:10]}) conflicts in {len(files)} file(s).",
        "",
        "Resolve in a full clone of the fork (never the install). Upstream's design is the base; re-express each row's intent on top.",
        "A file upstream turned into a generated shim is MOVED: re-apply the fork hunk to the new module (see `scripts/move/generate_shims.py` marker).",
        "",
        "Conflicted files and the inventory rows that own them:",
        *[f"- {f}  [{', '.join(mapped.get(f) or ['no row'])}]" for f in files[:60]],
        "",
        f"Rows affected: {', '.join(rows) or 'none'} (fork/inventory.toml: every row's tests and probes must pass).",
        "",
        "Do:",
        f"1. git clone -o delorenj {FORK_URL}; git remote add origin {UP_URL}; git fetch --tags origin",
        f"2. git checkout -b {CANDIDATE_BRANCH} delorenj/main && git merge --no-ff {tag}   (no rebase, no --skip, no -X ours/theirs)",
        "3. python3 scripts/fork_inventory.py preserve --tag " + tag + "   and run each affected row's tests",
        f"4. git push delorenj {CANDIDATE_BRANCH}   then: candybar run hermes-upgrade --wait   (resumes at the gates)",
        "",
        f"Run: {run.dir}   Runbook: ~/.config/zshyzsh/claude/commands/hermes-sync.md",
    ])
    return file_ticket(run, f"hermes-upgrade:{tag}", f"hermes-upgrade: {tag} conflicts with the fork ({len(files)} files)", body)


def cmd_run(a: argparse.Namespace) -> int:
    lockfh = lock_or_exit()
    run = Run("run-dry" if a.dry_run else "run")
    try:
        return _run(a, run)
    except Exception as exc:  # noqa: BLE001
        run.log(f"UNABLE: {exc!r}")
        notify("hermes-upgrade: unable to run", f"{exc!r}\nrun {run.dir}", "high")
        return run.finish("unable", 2, error=repr(exc))
    finally:
        lockfh.close()


def _run(a: argparse.Namespace, run: Run) -> int:
    holds = [] if a.allow_hold else load_holds()
    run.step("fetch")
    g = ensure_clone(run, fetch=not a.no_fetch)
    fork_main = g("rev-parse", f"{FORK}/main")
    inst = install_state()
    blockers = deploy_blockers(inst, fork_main)
    run.state["install"] = {k: v for k, v in inst.items() if k != "gateway"}
    run.state["deploy_blockers"] = blockers
    run.step("precheck", fork_main=fork_main[:10], blockers=len(blockers))
    for b in blockers:
        run.log(f"   deploy blocker: {b}")
    if blockers and not a.dry_run:
        return fail_action(run, "precheck", "the install is not in a deployable state:\n- " + "\n- ".join(blockers), None)

    tag, why = select_tag(g, a.target, holds)
    run.step("select", tag=tag or "-", why=why)
    behind = int(g("rev-list", "--count", f"{fork_main}..{UP}/main"))
    run.state.update(tag=tag, behind_upstream_main=behind)
    # inventory on the current stack, always
    ok, out = run_inventory(g, f"{FORK}/main", f"{UP}/main")
    run.step("inventory", ok=ok)
    if not ok:
        run.log(out[-1500:])
        return fail_action(run, "inventory", "the fork inventory fails on delorenj/main:\n" + out[-1500:], tag)
    if tag is None:
        return run.finish("noop", 0, reason=why)
    if g.rc("merge-base", "--is-ancestor", tag, fork_main) == 0:
        lag = lag_releases(g, tag)
        run.log(f"{tag} is already in the fork; {lag} newer stable release(s) pending/unsettled")
        return run.finish("noop", 0, reason=f"{tag} already merged", releases_behind=lag)

    names = ALL_GATES if (a.gates in (None, "all") and not a.dry_run) or a.gates == "all" else (
        FAST_GATES if a.gates in (None, "fast") else [x.strip().upper() for x in a.gates.split(",")])
    # candidate: a resolver's pushed ref, else a fresh merge
    cand_ref = None
    if g.rc("rev-parse", "-q", "--verify", f"refs/remotes/{FORK}/{CANDIDATE_BRANCH}") == 0:
        tag_sha = g("rev-parse", f"{tag}^{{commit}}")
        if candidate_is_current(g, f"{FORK}/{CANDIDATE_BRANCH}", fork_main, tag_sha):
            cand_ref = f"{FORK}/{CANDIDATE_BRANCH}"
            run.step("candidate", source="resolver", ref=cand_ref)
        else:
            run.log(f"{FORK}/{CANDIDATE_BRANCH} is not a merge of {fork_main[:10]} and {tag}; superseded")
            carried = carry_candidate(g, run, f"{FORK}/{CANDIDATE_BRANCH}", fork_main, tag, tag_sha, push=not a.dry_run)
            if carried:
                cand_ref = carried
                run.step("candidate", source="carried resolver", ref=cand_ref)
    if cand_ref is None:
        pred = sh(["git", "-C", str(g.path), "merge-tree", "--write-tree", "--name-only", "--no-messages", fork_main, tag])
        conflicted = [ln for ln in pred.stdout.splitlines()[1:] if ln.strip()] if pred.returncode == 1 else []
        rows = tomllib.loads(g("show", f"{FORK}/main:fork/inventory.toml")).get("row", [])
        mapped = map_conflicts(conflicted, rows)
        run.step("predict", conflicts=len(conflicted))
        if conflicted:
            (run.dir / "conflicts.json").write_text(json.dumps(mapped, indent=1))
            tkt = conflict_ticket(run, tag, conflicted, mapped, fork_main)
            msg = f"{tag} conflicts with the fork in {len(conflicted)} file(s); ticket {tkt}"
            notify("hermes-upgrade: conflict", msg, "high")
            return run.finish("conflict", 1, tag=tag, conflicts=conflicted, ticket=tkt)
        g("checkout", "-q", "--force", "-B", CANDIDATE_BRANCH, fork_main)
        r = sh(["git", "-C", str(g.path), "merge", "--no-ff", "-m",
                f"merge(upstream): {tag} into the fork\n\nweekly hermes-upgrade run {run.id}", tag])
        if r.returncode != 0:
            g("merge", "--abort", check=False)
            return fail_action(run, "merge", f"merge-tree said clean but the merge failed: {(r.stderr + r.stdout)[-400:]}", tag)
        cand_ref = CANDIDATE_BRANCH
        run.step("candidate", source="clean merge", ref=cand_ref)
    cand_sha = g("rev-parse", cand_ref)
    ctx = {"g": g, "run": run, "tag": tag, "candidate": cand_sha, "no_resolve": a.no_resolve}
    run.state["candidate"] = cand_sha
    ok = run_gates(ctx, names, a.keep_going)
    if not ok:
        bad = {n: v["detail"][:400] for n, v in run.state["gates"].items() if not v["ok"]}
        return fail_action(run, "gates", f"{tag} candidate {cand_sha[:10]} fails: {json.dumps(bad, indent=1)}", tag, candidate=cand_sha)
    if a.dry_run:
        run.log(f"dry-run: {tag} would promote as {cand_sha[:10]} (gates {','.join(names)} green); nothing pushed")
        return run.finish("dry-run-green", 0, tag=tag, candidate=cand_sha, gates=names)
    if names != ALL_GATES:
        return fail_action(run, "gates", "a promotion needs all gates G1-G7", tag)
    return promote_and_deploy(run, g, tag, cand_sha, fork_main, inst["gateway"])


CARRY_BRANCH = "upgrade/candidate-carried"


def carry_candidate(g: Git, run: Run, ref: str, fork_main: str, tag: str, tag_sha: str, *, push: bool) -> str | None:
    """Carry a superseded resolver candidate onto the current fork main, so one fork commit landing
    between a resolution and the next run does not throw the resolution away (HERMES-17).

    The resolver's merge M has parents (old main, tag). The new merge has parents (fork main, tag) and
    the tree M + diff(old main -> fork main), applied 3-way; the resolver's linear follow-ups are then
    cherry-picked. Any conflict gives up (None) and the caller files the usual conflict ticket. The
    gates still judge the result. ``push`` updates the fork's candidate branch (with a lease); a dry
    run keeps the carried candidate local."""
    merge = old_main = None
    follow: list[str] = []
    for line in g("rev-list", "--first-parent", "--parents", "-n", "200", ref).splitlines():
        parts = line.split()
        if len(parts) == 3 and tag_sha in parts[1:]:
            merge, old_main = parts[0], next(p for p in parts[1:] if p != tag_sha)
            break
        if len(parts) != 2:
            return None  # another merge on the line: not a resolver candidate
        follow.append(parts[0])
    if not merge or g.rc("merge-base", "--is-ancestor", old_main, fork_main) != 0:
        return None  # no resolver merge for this tag, or the fork main was rewritten
    wt = worktree(g, "carry", fork_main)
    w = Git(wt)
    nr = ["-c", "rerere.enabled=false"]

    def give_up(why: str) -> None:
        run.log(f"carry {merge[:10]} onto {fork_main[:10]}: {why}; falling back to a fresh merge")
        sh(["git", "-C", str(wt), "merge", "--abort"])
        sh(["git", "-C", str(wt), "cherry-pick", "--abort"])

    sh(["git", "-C", str(wt), *nr, "merge", "--no-commit", "--no-ff", tag])  # conflicts expected: tree is replaced
    w("read-tree", "--reset", "-u", merge)
    w("clean", "-fdq")
    delta = sh(["git", "-C", str(wt), "diff", "--binary", old_main, fork_main])
    if delta.stdout.strip():
        r = subprocess.run(["git", "-C", str(wt), *nr, "apply", "--3way", "--index"], input=delta.stdout,
                           text=True, capture_output=True, timeout=900)
        unmerged = w("diff", "--name-only", "--diff-filter=U", check=False)
        if r.returncode != 0 or unmerged:
            give_up("the fork commits since the resolution conflict: "
                    + (unmerged.replace("\n", ", ") or (r.stderr or r.stdout).strip()[-300:]))
            return None
    w("commit", "-q", "-m",
      f"merge(upstream): {tag} into the fork\n\nCarried from resolver merge {merge[:10]} (on {old_main[:10]}) onto "
      f"{fork_main[:10]} by hermes-upgrade run {run.id}.")
    for c in reversed(follow):
        if sh(["git", "-C", str(wt), *nr, "cherry-pick", "--allow-empty", "-x", c]).returncode != 0:
            give_up(f"follow-up {c[:10]} does not apply")
            return None
    head = w("rev-parse", "HEAD")
    run.log(f"carried resolver candidate {merge[:10]} onto {fork_main[:10]}: {head[:10]} ({len(follow)} follow-up(s))")
    if not push:
        g("branch", "-f", CARRY_BRANCH, head)
        return CARRY_BRANCH
    old = g("rev-parse", ref)
    g("push", "-q", f"--force-with-lease=refs/heads/{CANDIDATE_BRANCH}:{old}", FORK, f"{head}:refs/heads/{CANDIDATE_BRANCH}")
    g("fetch", "-q", FORK, f"+refs/heads/{CANDIDATE_BRANCH}:refs/remotes/{FORK}/{CANDIDATE_BRANCH}")
    return f"{FORK}/{CANDIDATE_BRANCH}"


def candidate_is_current(g: Git, ref: str, fork_main: str, tag_sha: str) -> bool:
    """A resolver's ref: a merge of exactly (fork main, the tag) somewhere on its first-parent line,
    with only linear follow-up commits (inventory re-homing, test fixes) on top."""
    if g.rc("merge-base", "--is-ancestor", fork_main, ref) != 0 or g.rc("merge-base", "--is-ancestor", tag_sha, ref) != 0:
        return False
    for line in g("rev-list", "--first-parent", "--parents", f"{fork_main}..{ref}").splitlines():
        parts = line.split()
        if len(parts) == 3 and set(parts[1:]) == {fork_main, tag_sha}:
            return True
    return False


def lag_releases(g: Git, merged_tag: str) -> int:
    ts = {t["name"]: t["ts"] for t in stable_tags(g)}
    return sum(1 for n, t in ts.items() if t > ts.get(merged_tag, 0))


def fail_action(run: Run, stage: str, detail: str, tag: str | None, **kw: Any) -> int:
    run.log(f"ACTION NEEDED at {stage}: {detail[:600]}")
    tkt = file_ticket(run, f"hermes-upgrade:{tag or 'precheck'}:{stage}",
                      f"hermes-upgrade: {stage} failed" + (f" for {tag}" if tag else ""),
                      f"{detail}\n\nRun dir: {run.dir}\nRunbook: ~/.config/zshyzsh/claude/commands/hermes-sync.md")
    notify(f"hermes-upgrade: {stage} failed", detail[:500], "high")
    return run.finish(f"failed:{stage}", 1, tag=tag, ticket=tkt, **kw)


def promote_and_deploy(run: Run, g: Git, tag: str, cand_sha: str, old_sha: str, before_gw: dict) -> int:
    today = now_utc().strftime("%Y-%m-%d")
    run.step("promote", candidate=cand_sha[:10])
    g("tag", "-f", f"fleet/pre-upgrade/{today}-{tag}", old_sha)
    g("tag", "-f", f"fleet/deployed/{today}-{tag}", cand_sha)
    g("push", "-q", FORK, f"refs/tags/fleet/pre-upgrade/{today}-{tag}", f"refs/tags/fleet/deployed/{today}-{tag}", "--force")
    r = sh(["git", "-C", str(g.path), "push", FORK, f"{cand_sha}:refs/heads/main"], timeout=900)
    if r.returncode != 0:
        return fail_action(run, "promote", f"fast-forward push refused (main moved?): {(r.stderr + r.stdout)[-300:]}", tag)
    snap = snapshot(run)
    run.step("deploy", to=cand_sha[:10])
    ok, detail = swap(run, cand_sha, run.dir / "base-config.migrated.yaml")
    if ok:
        ok = restart_gateway(run, f"hermes-upgrade {old_sha[:10]} -> {tag} ({cand_sha[:10]})", expect_sha=cand_sha)
        detail = detail if ok else "gateway restart did not complete"
    if ok:
        sh(["systemctl", "--user", "restart", "hermes-dashboard.service"], timeout=120)
        run.step("verify")
        time.sleep(60)
        ok, fails = verify(run, cand_sha, before_gw)
        detail = "; ".join(fails)
    if ok:
        notify("hermes-upgrade: deployed", f"{old_sha[:10]} -> {tag} ({cand_sha[:10]}), gates G1-G7 green", "low")
        return run.finish("deployed", 0, tag=tag, candidate=cand_sha, previous=old_sha)
    run.log(f"DEPLOY FAILED ({detail}); rolling back to {old_sha[:10]}")
    rb = do_rollback(run, old_sha, snap)
    # Fork main is "what the fleet runs" (precheck refuses an install that differs from it). Leaving the
    # promoted candidate on main after a rollback blocks every later run; put main back, with a lease so a
    # commit another agent pushed on top is never discarded (then the precheck says so).
    r = sh(["git", "-C", str(g.path), "push", f"--force-with-lease=refs/heads/main:{cand_sha}", FORK,
            f"{old_sha}:refs/heads/main"], timeout=900)
    rb += "; fork main restored" if r.returncode == 0 else f"; fork main NOT restored: {(r.stderr + r.stdout).strip()[-200:]}"
    tkt = file_ticket(run, f"hermes-upgrade:{tag}:rollback", f"hermes-upgrade: {tag} deploy rolled back",
                      f"{detail}\n\nRolled back to {old_sha}: {rb}\nAdd {tag} to upgrade/hold.toml with this ticket until fixed.\nRun: {run.dir}",
                      priority="urgent")
    notify("hermes-upgrade: ROLLED BACK", f"{tag}: {detail[:400]}", "urgent")
    return run.finish("rolled-back", 1, tag=tag, candidate=cand_sha, previous=old_sha, detail=detail, ticket=tkt)


def do_rollback(run: Run, to_sha: str, snap: Path | None) -> str:
    ok, detail = swap(run, to_sha, None, allow_reset=True)
    if snap:
        restore_snapshot(snap)
    if ok:
        ok = restart_gateway(run, f"hermes-upgrade rollback to {to_sha[:10]}", expect_sha=to_sha)
    return "ok" if ok else f"FAILED: {detail}"


# ----------------------------------------------------------------------------- other commands
def cmd_plugins(a: argparse.Namespace) -> int:
    lock = lock_or_exit() if a.apply else None
    try:
        ref = a.ref or "HEAD"
        rows = catalog_skew(Git(INSTALL), ref)
        print("HOME\tPLUGIN\tINSTALLED\tCATALOG\tSTATUS")
        for row in rows:
            print(f"{row['home']}\t{row['name']}\t{row['installed']}\t{row['wanted']}\t"
                  f"{'ok' if row['installed'] == row['wanted'] else 'skew'}")
        if a.apply:
            if Git(INSTALL)("rev-parse", f"{ref}^{{commit}}") != Git(INSTALL)("rev-parse", "HEAD"):
                raise RuntimeError("--apply requires the deployed catalog HEAD")
            run = Run("plugins")
            try:
                converge_plugins(rows, run.dir / "snapshot")
            except Exception:
                restore_plugins(run.dir / "snapshot")
                raise
            return run.finish("plugins-converged", 0)
        return 0
    finally:
        if lock is not None:
            lock.close()


def cmd_select(a: argparse.Namespace) -> int:
    run = Run("select")
    g = ensure_clone(run, fetch=not a.no_fetch)
    tag, why = select_tag(g, a.target, load_holds())
    print(json.dumps({"tag": tag, "why": why}))
    return 0 if tag else 1


def cmd_status(a: argparse.Namespace) -> int:
    p = STATE / "last.json"
    print(p.read_text() if p.exists() else "no run yet")
    return 0


def cmd_swap(a: argparse.Namespace) -> int:
    run = Run("swap")
    ok, detail = swap(run, a.to, Path(a.config) if a.config else None)
    run.log(detail)
    return run.finish("swapped" if ok else "swap-failed", 0 if ok else 1)


def cmd_verify(a: argparse.Namespace) -> int:
    run = Run("verify")
    inst = install_state()
    ok, fails = verify(run, a.expect or inst["head"], inst["gateway"])
    for f in fails:
        run.log("FAIL " + f)
    return run.finish("healthy" if ok else "unhealthy", 0 if ok else 1, fails=fails)


def cmd_rollback(a: argparse.Namespace) -> int:
    run = Run("rollback")
    last = json.loads((STATE / "last.json").read_text()) if (STATE / "last.json").exists() else {}
    target = a.to or last.get("previous")
    if not target:
        run.log("no previous deployed sha known; pass --to SHA")
        return run.finish("rollback-failed", 2)
    snaps = sorted((STATE / "runs").glob("*/snapshot"))
    detail = do_rollback(run, target, snaps[-1] if snaps else None)
    return run.finish("rolled-back" if detail == "ok" else "rollback-failed", 0 if detail == "ok" else 1, detail=detail)


DEPLOY_DRIFT = re.compile(r"booted from|detached|install is|install HEAD|install main|update custody|profile configs?:|!= base\+delta|not an ancestor", re.I)


def classify_drift(lines: list[str]) -> tuple[list[str], list[str]]:
    """Fleet drift lines the deploy itself can cause (code sha, install state, profile config) fail the soak;
    standing fleet drift (first-turn memory, provider assets, ...) has its own tickets and never reddens it."""
    drift = [ln.strip() for ln in lines if ln.startswith("DRIFT")]
    return [ln for ln in drift if DEPLOY_DRIFT.search(ln)], [ln for ln in drift if not DEPLOY_DRIFT.search(ln)]


def cmd_soak(a: argparse.Namespace) -> int:
    """Error deltas between the window after the last deploy and the same-length window before it, then the
    fleet drift report. Hard signals (a crash loop) and soft ones are reported, never silently green."""
    last = json.loads((STATE / "last.json").read_text()) if (STATE / "last.json").exists() else {}
    findings: list[str] = []
    dep = last.get("finished") if last.get("outcome") == "deployed" else None
    if dep:
        t0 = dt.datetime.fromisoformat(dep)
        span = min(now_utc() - t0, dt.timedelta(hours=48))
        def errs(a_: dt.datetime, b_: dt.datetime) -> int:
            out = sh(["journalctl", "--user", "-u", "hermes-gateway", "--since", a_.strftime("%Y-%m-%d %H:%M:%S"),
                      "--until", b_.strftime("%Y-%m-%d %H:%M:%S"), "-p", "err", "--no-pager", "-q"], timeout=300).stdout
            return len(out.splitlines())
        after, before = errs(t0, t0 + span), errs(t0 - span, t0)
        restarts = sh(["systemctl", "--user", "show", "hermes-gateway.service", "-p", "NRestarts"]).stdout.strip()
        print(f"soak: {span} after {last.get('tag')}: gateway err lines {after} (before: {before}); {restarts}")
        if after > max(50, before * 2):
            findings.append(f"gateway error lines rose {before} -> {after} since the {last.get('tag')} deploy")
        if restarts.split("=")[-1].isdigit() and int(restarts.split("=")[-1]) > 3:
            findings.append(f"gateway {restarts}")
    else:
        print("soak: no deploy recorded; drift report only")
    r = sh([sys.executable, str(HERE / "hermes-drift-report.py"), "fleet"], timeout=900)
    print((r.stdout + r.stderr).strip()[-1500:])
    related, other = classify_drift((r.stdout + r.stderr).splitlines())
    findings += [f"deploy-related drift: {ln}" for ln in related]
    if other:
        print(f"soak: {len(other)} fleet drift item(s) unrelated to the deploy (owned by their own tickets), not a soak finding")
    if r.returncode not in (0, 1):
        findings.append(f"fleet drift report exit {r.returncode}")
    # A fork commit landed without a Fork-Row trailer or inventory row fails G1 at the next Sunday run, a
    # week after the fact. Checking here gives its owner the week to map it before the upgrade is blocked.
    ok, out = run_inventory(Git(INSTALL), "HEAD", "origin/main")
    print(f"soak: fork inventory: {out.splitlines()[-1] if out else '(no output)'}")
    if not ok:
        problems = [ln for ln in out.splitlines() if ln.startswith("FAIL")]
        findings.append(f"fork inventory: {len(problems)} problem(s) would block the next hermes-upgrade run")
        shas = sorted(set(re.findall(r"\bunmapped fork commit ([0-9a-f]{7,40})", out))) or ["other"]
        file_ticket(Run("soak"), f"hermes-upgrade:inventory:{'+'.join(s[:10] for s in shas)}",
                    "hermes-upgrade: fork inventory check fails (next Sunday run will be blocked)",
                    "`scripts/fork_inventory.py check` on the install HEAD reports:\n\n"
                    + "\n".join(problems[:40])
                    + "\n\nFix: add or extend a `[[row]]` in fork/inventory.toml listing each commit, or amend the "
                      "commit with a `Fork-Row: <id>` trailer, then rerun the check (expect 0 problems).")
    if findings:
        print("SOAK FINDINGS:\n- " + "\n- ".join(findings))
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--dry-run", action="store_true", help="everything up to promotion; push and deploy nothing")
    p.add_argument("--target", help="a tag instead of the selected one")
    p.add_argument("--gates", help="fast|all|G1,G5,.. (default: fast in a dry run, all otherwise)")
    p.add_argument("--no-fetch", action="store_true")
    p.add_argument("--no-resolve", action="store_true", help="G4: skip the uv dependency dry-run resolution")
    p.add_argument("--keep-going", action="store_true", help="run every gate even after a failure")
    p.add_argument("--allow-hold", action="store_true", help="ignore upgrade/hold.toml (a human decision)")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("select")
    p.add_argument("--target")
    p.add_argument("--no-fetch", action="store_true")
    p.set_defaults(fn=cmd_select)
    p = sub.add_parser("plugins")
    p.add_argument("--ref", help="catalog ref (default: deployed HEAD)")
    p.add_argument("--apply", action="store_true", help="converge against deployed HEAD")
    p.set_defaults(fn=cmd_plugins)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    p = sub.add_parser("swap")
    p.add_argument("--to", required=True)
    p.add_argument("--config")
    p.set_defaults(fn=cmd_swap)
    p = sub.add_parser("verify")
    p.add_argument("--expect")
    p.set_defaults(fn=cmd_verify)
    p = sub.add_parser("rollback")
    p.add_argument("--to")
    p.set_defaults(fn=cmd_rollback)
    sub.add_parser("soak").set_defaults(fn=cmd_soak)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
