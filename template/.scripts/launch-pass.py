#!/usr/bin/env python3
"""launch-pass: the repo-agnostic mode driver every PM role ships (develop / launch / polish).

An interval driver (the interval-driver skill). A script, not the model, holds the context. The mode
is DECLARED by the owner in a committed file at the repo root, `.launch.yaml`; this script never
guesses it and never edits it. Every reader normalises the mode: lowercase; `steady` is a legacy
alias that reads as `develop`; an unknown or broken declaration reads as `develop` and is reported.
`active` is `launch` or `polish`; `develop` (no pass runs) and `live` (in production: people can buy
it and are using it) are quiet: the snapshot is the single line `launch-mode: develop` or
`launch-mode: live`, so the unchanged snapshot costs 0 tokens.

  develop   the default: no file, `mode: develop`, or legacy `mode: steady`.
  launch    racing a finish line: one pass = launch-pass.prompt.md, plus the launch dashboard.
  polish    around-the-clock exploratory QA of the user experience: anything, however small, that can
            be improved or fixed gets a ticket (`[area:kind] ...` words inside the title, never a colon
            label; the driver adds the bare-word `polish` label). One pass = one QA cycle
            (polish-pass.prompt.md). The monitor carries a `qa-slot` line (the UTC minute floored to
            POLISH_SLOT_MINUTES, default 15) so every fire wakes the agent; under Hermes the slot
            widens until the rolling day's cycles fit the cron admission limits (`qa-slot <ts> paced`,
            pace_width; a paced monitor prints only its stable head), and a
            `polish-metrics proposed=N implemented=M cycles=K` line fed by the ledger
            runtime/polish-metrics.json (the single source for the status line and `flume launch
            status`; a missing or broken ledger is no metrics, never an error). Polish creates default
            to the `polish` label, idempotency source `polish-pass`, key `polish:<hash>`; caps are 8
            creates and 20 writes (LAUNCH_PASS_MAX still overrides the write cap); every --apply is one
            cycle, even with zero writes; `implemented` refreshes from board state groups whenever the
            board was read; a new `declared:` archives the old ledger to polish-metrics.<declared>.json;
            the launch dashboard is launch-only (a polish plan's `dashboard` ops are refused).
  live      in production: no pass.

  launch-pass.py --monitor         stable snapshot (Hermes hashes it; unchanged = the agent never starts), ending with
                                   the repo's own .scripts/launch-pass.repo-monitor lines (off-board state), if any
  launch-pass.py --brief           the pass contract for the active mode (launch-pass.prompt.md or
                                   polish-pass.prompt.md, then the repo's own .scripts/launch-pass.repo.md,
                                   if any), the declaration, the rules pointer, the snapshot, the untagged
                                   comments waiting, the roadmap and the plan schema; polish also prints the
                                   metrics and the open polish ticket titles; launch also prints the launch
                                   dashboard section
  launch-pass.py --apply [PLAN]    apply the agent's plan (default runtime/launch-pass.json) under the
                                   board-driver lease, with a write cap and a receipt
  launch-pass.py --apply PLAN --board-only
                                   isolated board path: no dashboard import/render/publish or roadmap.
                                   Board mutations currently REFUSE: Pilot provider protocol missing.
  launch-pass.py --check           parse and print the declaration as JSON (debugging; exit 1 if broken)
  launch-pass.py --metrics         print the polish metrics ledger as JSON, with counts

Declaration (`.launch.yaml`, no status inside):
  mode: develop | launch | polish | live   (steady = legacy develop)    declared: YYYY-MM-DD
  source: "<doc + owner decision>"
  finish_line: "<what launched means>"    target_date: YYYY-MM-DD or empty
  contract: [<repo-relative paths>]       epic: <BOARD-n>
  scopes: [<child dirs>]         # optional, monorepo parent only: child directories whose px scope this PM also drives
  cut_line:                      # optional ranking hint; the board stays the truth
    launch_critical: [..]
    after_launch: [..]
  publish_delegated:             # optional, launch only, owner-recorded: the final publish press on a marketplace is
    google_play: <BOARD-n>       #   agent work under this ticket (docs/launch-dashboard.md), not a step for the owner
  polish:                        # `mode: polish` only
    focus: [ux, physics]         # optional hint areas, never a limit: anything is ticketable
    qa: ["mise run qa:explore"]  # optional repo commands a QA cycle may run (exploratory harness, e2e, screenshots)
    wip: 4                       # Krebs WIP slots ("lanes") while polishing; default 4
    cadence: "*/15 * * * *"      # Candybar schedule of the pass; default every 15 minutes (launch is hourly)
    todo_depth: 8                # Todo is topped up to this many polish tickets; default 2 x wip
  live_since: YYYY-MM-DD         # `mode: live` only: the day it went live (launch history fields stay)
  live: {name, tagline, store_url, offer, platform, package, release, board, support, checkout,
         fulfilment}            # `mode: live` only: read by the Holocene Live hub, never by this pass

Allowed apply ops: comment, create, move, close, cancel, rank, link. Everything else is refused.
`rank` has no px verb (px cannot reorder a lane), so it degrades to a `launch rank N` comment and the
receipt says so. Moves are Backlog/Todo only: In Progress is Krebs' lane. px refuses an epic at either
end of a link or as a parent, so a `link` touching the declaration's epic, or a `create` whose `parent`
is that epic, becomes an epic membership (`px epic add EPIC REF`). Every ref (`ref`, `other`, `parent`) must
be on this board; a ticket carrying `agent:working` is never moved, closed or cancelled; `comment`, `close`
and `cancel` need a `text`; create labels are bare words or a fleet open axis (risk:, needs:, xp:). A write
whose fields have the wrong types is skipped, and the receipt is written whatever happens.

In launch mode the plan may also carry `"dashboard": [ops]` (docs/launch-dashboard.md). They apply after
the board writes through launch-dashboard.py, and every launch apply then re-renders and republishes the
launch dashboard. A refused dashboard op says why; a failed publish is reported in the receipt and never
undoes the board writes. In polish mode `dashboard` ops are refused with a receipt note.

stdlib only, python3. The script lives in <repo>/agents/hermes/<role>/.scripts/ and finds the repo by
walking up to `.project.json` (or `.git`); LAUNCH_REPO or --repo override. px runs with cwd = repo.
Env: LAUNCH_PASS_DATE (YYYY-MM-DD, tests), LAUNCH_PASS_NOW (ISO datetime, tests), LAUNCH_PASS_MAX (write
cap, default 12, 20 in polish), POLISH_SLOT_MINUTES (qa-slot base width in minutes, default 15; HERMES_HOME paces it to the cron token cap),
LAUNCH_LEASE_WAIT (seconds to wait for a held lease, default 45),
LAUNCH_BOARD_CACHE (1 default; 0 disables the incremental board cache).

The board read is INCREMENTAL: every pass runs the px listing (a few paged GETs per scope), but a
ticket is re-read through `px task get` (~8 Plane GETs each) only when its updated_at changed since
the cached read (state moves, label changes and comments all bump it). Without it each
--monitor/--brief/--apply cost one full `px task get` per open ticket: ~2k Plane requests per pass on
a big board (~430k/day fleet-wide, 2026-11-29). The cache is runtime/launch-board-cache.json; a
listing row without updated_at (an older px) makes every open ref read as changed, the old full-read
behaviour.

Exception boundary: `--apply PLAN --board-only` never loads the dashboard, even for an
empty/refused plan. It rejects dashboard/roadmap requests before effects. Constrained hold,
clear-hold and resume requests are validated but MUST refuse: Pilot's proposal/refusal
API is integrated, but no provider guarded protocol exists. Ordinary apply remains
legacy GET/PATCH, not a verified recovery protocol.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import stat
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROLE_DIR = HERE.parent
ROLE = ROLE_DIR.name
RT = ROLE_DIR / "runtime"
LEASE_SCRIPT = HERE / "board-lease.py"
PROMPT = HERE / "launch-pass.prompt.md"
POLISH_PROMPT = HERE / "polish-pass.prompt.md"  # the QA-cycle contract; brief() picks it when the mode is polish
REPO_PROMPT = HERE / "launch-pass.repo.md"  # optional, repo-owned: the scaffold never writes, compares or removes it
REPO_MONITOR = HERE / "launch-pass.repo-monitor"  # optional, repo-owned executable: off-board state (gate receipts) for the snapshot
REPO_MONITOR_TIMEOUT_S = 60
REPO_MONITOR_MAX_LINES = 40
DASHBOARD = HERE / "launch-dashboard.py"
ROADMAP = RT / "launch-roadmap.md"
DEFAULT_PLAN = RT / "launch-pass.json"
RECEIPTS = RT / "launch-receipts"
METRICS = RT / "polish-metrics.json"  # the polish metrics ledger: the single source for the status line
BOARD_CACHE = RT / "launch-board-cache.json"  # the incremental board read cache (see board())
OPEN = {"backlog", "unstarted", "started"}
ALLOWED_OPS = ("comment", "create", "move", "close", "cancel", "rank", "link", "unhold")
RECOVERY_OPS = ("hold", "clear-hold", "resume")
MUTABLE_HOLDS = ("lifecycle:needs-input", "lifecycle:blocked", "agent:failed")
HOLD_LABELS = (*MUTABLE_HOLDS, "lifecycle:human")
LANES = ("Backlog", "Todo")
PRIORITIES = ("urgent", "high", "medium", "low", "none")
REF = re.compile(r"^([A-Z][A-Z0-9]*)-(\d+)$")
MAX_CREATES = 3
MAX_CREATES_POLISH = 8
ROADMAP_LINES = 40
MODES = ("develop", "launch", "polish", "live")  # develop is the default; launch races a finish line; polish is exploratory QA; live is in production
LEGACY_MODES = {"steady": "develop"}  # `steady` (pre-launch or internal) reads as develop everywhere
POLISH_LABEL = "polish"
# A ticket whose own evidence shows it makes agent runs fail or redo work (a gate red on a fresh worktree, false
# regressions, extra attribution subagents). Not player-facing, but it taxes every other ticket, so the charter ranks
# it launch-critical and polish top-up takes it first. GIB's POOL-218 sat in Backlog as after-launch 11 days for this.
AGENT_TAX_LABEL = "agent-tax"
POLISH_WIP_DEFAULT = 4
POLISH_CADENCE_DEFAULT = "*/15 * * * *"
WRITE_CAP_DEFAULT = 12
WRITE_CAP_POLISH = 20
WAITING_SHOWN = 40
STALE_HOURS = 48
AGENT_COMMENT = re.compile(r"^(\[[A-Za-z0-9 _:.-]+\]|krebs\b|hermes\b|momo\b)", re.I)
OWNER_BLOCKING = ("urgent", "high")
# An owner request may carry multiple transport tags before its address.
OWNER_ASK = re.compile(r"^(?:\[[^\]]+\]\s*)*jarad:\s*", re.I)
OWNER_ANSWER = re.compile(r"^(?:yes|yes,?\s+(?:agents?\s+do\s+all(?:\s+three)?|please\s+proceed)|you have my permission|i (?:approve|authorize|authorise))(?:[.!])?\s*$", re.I)
ANSWER_DISPOSITION = re.compile(r"\b(?:your|jarad(?:'s|’s)|the owner(?:'s|’s))\s+(?:permission|reply|answer|approval)\s+(?:answers?|grants?|authori[sz]es?|approves?)\b", re.I)
RESTRICTION = re.compile(r"\b(?:withdraw(?:n|s|ing)?|withdrew|revok(?:e[ds]?|ing)|rescind(?:ed|s|ing)?|retract(?:ed|s|ing)?|cancel(?:led)?|do not|don't|does not|doesn't|did not|didn't|cannot|can't|no longer|not|never|haven't|hasn't|hadn't|unapproved|denied|reject(?:ed|s)?|no permission|hold|stop|wait|pending|needs? (?:owner |jarad(?:'s)? )?(?:approval|input))\b", re.I)
REMAINING_INPUT = re.compile(r"\b(?:you|jarad|owner)\s+(?:must|still (?:need|needs)|need(?:s)? to|should)\s+(?:approve|authori[sz]e|decide|confirm|reply)|\b(?:approval|permission|input|decision)\s+(?:is\s+)?(?:still\s+)?(?:needed|required|pending)\b", re.I)
# board-taxonomy: a colon label is a closed, declared axis. A create may carry bare words and the fleet's
# open facet axes only; lifecycle:/agent: are automation's, repo: is px's, epic: would mint an epic.
OPEN_AXES = ("risk:", "needs:", "xp:")
STRING_FIELDS = ("ref", "other", "parent", "text", "title", "description", "key", "lane", "state", "priority", "scope")
NEEDS_TEXT = ("comment", "close", "cancel", "unhold")


# --------------------------------------------------------------------------------------- time

def now() -> datetime:
    forced = os.environ.get("LAUNCH_PASS_NOW", "").strip()  # tests pin the clock to prove qa-slot rollover
    if forced:
        try:
            dt = parse_ts(forced)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def et_zone():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/New_York")
    except Exception:
        return timezone.utc


def today() -> str:
    forced = os.environ.get("LAUNCH_PASS_DATE", "").strip()
    return forced or now().astimezone(et_zone()).strftime("%Y-%m-%d")


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def et_date(value: str) -> str:
    return parse_ts(value).astimezone(et_zone()).strftime("%Y-%m-%d")


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------- repo + declaration

def find_repo(repo_arg: str | None = None) -> Path:
    # Dashboard imports this helper without a parsed argument; preserve that caller.
    for override in (repo_arg if repo_arg is not None else _flag("--repo"), os.environ.get("LAUNCH_REPO")):
        if override:
            return Path(override).resolve()
    for d in [ROLE_DIR, *ROLE_DIR.parents]:
        if (d / ".project.json").is_file():
            return d
    for d in [ROLE_DIR, *ROLE_DIR.parents]:
        if (d / ".git").exists():
            return d
    return ROLE_DIR.parents[2] if len(ROLE_DIR.parents) > 2 else ROLE_DIR


def _flag(name: str) -> str | None:
    """Compatibility helper used by launch-dashboard.py, not the writer parser."""
    if name in sys.argv:
        i = sys.argv.index(name)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def _strip_comment(line: str) -> str:
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _split_inline(body: str) -> list[str]:
    parts, buf, quote = [], "", ""
    for ch in body:
        if quote:
            buf += ch
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            buf += ch
        elif ch == ",":
            parts.append(buf)
            buf = ""
        else:
            buf += ch
    if buf.strip():
        parts.append(buf)
    return parts


def _scalar(value: str):
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        return [_scalar(p) for p in _split_inline(value[1:-1])]
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        return inner.replace('\\"', '"').replace("\\\\", "\\") if value[0] == '"' else inner.replace("''", "'")
    if value in ("~", "null", "Null", "NULL"):
        return ""
    return value


def parse_yaml(text: str) -> dict:
    """The tiny YAML subset `.launch.yaml` uses: scalars, inline and block lists, maps nested by indent
    (the `live:` block of a `mode: live` declaration goes three deep)."""
    rows = []
    for raw in text.splitlines():
        line = _strip_comment(raw).rstrip()
        if line.strip():
            rows.append((len(line) - len(line.lstrip()), line.strip()))
    if rows and rows[0][0] != 0:
        raise ValueError(f"indented line with no parent: {rows[0][1]!r}")

    def block(i: int, indent: int):
        if rows[i][1].startswith("- "):
            items = []
            while i < len(rows) and rows[i][0] == indent and rows[i][1].startswith("- "):
                items.append(_scalar(rows[i][1][2:]))
                i += 1
            return items, i
        out: dict = {}
        while i < len(rows) and rows[i][0] == indent:
            body = rows[i][1]
            if ":" not in body or body.startswith("- "):
                raise ValueError(f"not a key: {body!r}")
            key, _, val = body.partition(":")
            key = key.strip()
            i += 1
            if val.strip():
                out[key] = _scalar(val)
            elif i < len(rows) and (rows[i][0] > indent or (rows[i][0] == indent and rows[i][1].startswith("- "))):
                out[key], i = block(i, rows[i][0])
            else:
                out[key] = None
        if i < len(rows) and rows[i][0] > indent:
            raise ValueError(f"indented line with no parent: {rows[i][1]!r}")
        return out, i

    if not rows:
        return {}
    parsed, _ = block(0, 0)
    return parsed if isinstance(parsed, dict) else {}


def _list(value) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value).strip()]


def _int(value, default: int, minimum: int = 1) -> int:
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return n if n >= minimum else default


def load_declaration(repo: Path) -> dict:
    """Always returns a dict with `active` (bool), never raises: no file or a broken file is develop.
    `mode` is one of develop | launch | polish | live (`steady` is a legacy alias of develop, an unknown
    mode reads as develop and is reported in `error`); `active` is true for launch and polish."""
    path = repo / ".launch.yaml"
    decl = {"active": False, "path": str(path), "error": "", "raw": "", "mode": "develop"}
    try:
        raw = path.read_text()
    except OSError:
        return decl
    decl["raw"] = raw
    try:
        data = parse_yaml(raw)
    except ValueError as e:
        decl["error"] = str(e)
        return decl
    mode = str(data.get("mode") or "").strip().lower()
    mode = LEGACY_MODES.get(mode, mode)
    if mode not in MODES:
        if mode:
            decl["error"] = f"unknown mode {mode!r}"
        mode = "develop"
    cut = data.get("cut_line") if isinstance(data.get("cut_line"), dict) else {}
    polish = data.get("polish") if isinstance(data.get("polish"), dict) else {}
    delegated = data.get("publish_delegated") if isinstance(data.get("publish_delegated"), dict) else {}
    wip = _int(polish.get("wip"), POLISH_WIP_DEFAULT)
    decl.update(
        mode=mode,
        active=mode in ("launch", "polish"),
        declared=str(data.get("declared") or ""),
        live_since=str(data.get("live_since") or ""),
        source=str(data.get("source") or ""),
        finish_line=str(data.get("finish_line") or ""),
        target_date=str(data.get("target_date") or ""),
        contract=_list(data.get("contract")),
        epic=str(data.get("epic") or "").strip(),
        scopes=_list(data.get("scopes")),
        launch_critical=_list(cut.get("launch_critical")),
        after_launch=_list(cut.get("after_launch")),
        publish_delegated={str(k).strip(): str(v).strip() for k, v in delegated.items() if str(k).strip() and v is not None and str(v).strip()},
        publish_delegated_malformed=data.get("publish_delegated") is not None and not isinstance(data.get("publish_delegated"), dict),
        focus=_list(polish.get("focus")),
        qa=_list(polish.get("qa")),
        wip=wip,
        cadence=str(polish.get("cadence") or "").strip() or POLISH_CADENCE_DEFAULT,
        todo_depth=_int(polish.get("todo_depth"), 2 * wip, minimum=0),
        sha=hashlib.sha256(raw.encode()).hexdigest()[:12],
    )
    return decl


def project(repo: Path) -> dict:
    try:
        return json.loads((repo / ".project.json").read_text())
    except Exception:
        return {}


def agent_id(repo: Path) -> str:
    m = re.search(r'^agent_id:\s*"?([^"\n]+)"?', _read(ROLE_DIR / "role.yaml"), re.M)
    return m.group(1).strip() if m else f"{repo.name}-{ROLE}"


def _read(p: Path) -> str:
    try:
        return p.read_text()
    except OSError:
        return ""


def tag() -> str:
    return f"[{ROLE}]"


# --------------------------------------------------------------------------------------- px

def px_run(repo: Path, *args: str, timeout: int = 120):
    return subprocess.run(["px", *args], cwd=str(repo), capture_output=True, text=True, timeout=timeout)


def px_json(repo: Path, *args: str) -> dict:
    r = px_run(repo, *args, "--json", timeout=60)
    result = json.loads(r.stdout)
    if r.returncode or not isinstance(result, dict) or result.get("ok") is False:
        raise ValueError("Pilot read refused")
    return result


def px_write(repo: Path, *args: str) -> tuple[bool, str]:
    try:
        r = px_run(repo, *args)
    except Exception as e:  # missing px, timeout
        return False, f"{type(e).__name__}: {e}"
    first = ((r.stdout or r.stderr).strip().splitlines() or ["(no output)"])[0]
    return r.returncode == 0, first[:240]


def comment_text(c: dict) -> str:
    raw = c.get("text") or c.get("comment_html") or ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw))).strip().replace("’", "'")


def is_mine(c: dict) -> bool:
    return comment_text(c).startswith(tag())


def pm_plane_actor(repo: Path, ticket: dict) -> str:
    """Resolve the active PM's adopted native actor from Flume, scoped to this board and ticket."""
    try:
        role = parse_yaml(_read(ROLE_DIR / "role.yaml"))
        provider = role["ticket_provider"]
        workspace, board_id = provider["workspace"], provider["board_id"]
        scopes = _list(role.get("board_scope"))
        ticket_scopes = [label for label in ticket["labels"] if label.startswith("repo:")]
        if not workspace or not board_id or ticket.get("project") != board_id or len(ticket_scopes) != 1 or ticket_scopes[0] not in scopes:
            return ""
        p = subprocess.run(["flume", "identity", "show", agent_id(repo), "--json"], cwd=str(repo), capture_output=True, text=True, timeout=15)
        data = json.loads(p.stdout)
        ident = data["identity"]
        binding = ident["bindings"]["plane"]
        credential = data["credentials"]["plane"]
        identifier = (project(repo).get("ticket_provider") or {}).get("identifier")
        if (p.returncode or data.get("ok") is not True or data.get("employee") != agent_id(repo)
                or ident.get("status") != "active" or binding.get("attribution_mode", "native") != "native"
                or not binding.get("native_actor_id") or binding.get("principal") != binding.get("native_actor_id")
                or binding.get("instance", "").rstrip("/").rsplit("/", 1)[-1] != workspace
                or credential.get("verified") is not True or credential.get("evidence") != "provider"
                or not identifier or identifier not in credential.get("boards", [])):
            return ""
        return binding["native_actor_id"]
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        return ""


def owner_plane_actor(repo: Path) -> str:
    """Ask Pilot's shared-owner credential contract for the provider's native user."""
    try:
        launcher = Path(shutil.which("px") or "").read_text()
        match = re.search(r"(/[^\s\"']*/pilot/bin/pilot\.js)", launcher)
        if not match:
            return ""
        role_provider = parse_yaml(_read(ROLE_DIR / "role.yaml"))["ticket_provider"]
        provider = project(repo).get("ticket_provider") or {}
        identity = subprocess.run(["flume", "identity", "show", agent_id(repo), "--json"], cwd=str(repo), capture_output=True, text=True, timeout=15)
        binding = json.loads(identity.stdout)["identity"]["bindings"]["plane"]
        instance = binding["instance"].rstrip("/")
        suffix = "/" + role_provider["workspace"]
        if identity.returncode or not instance.endswith(suffix) or not provider.get("board_id"):
            return ""
        base = instance[:-len(suffix)]
        pilot = Path(match.group(1)).parent.parent
        script = """import {loadReadConfig, DEFAULT_SHARED_KEY_REF} from %s;
import {Plane} from %s;
const cfg = loadReadConfig();
if (cfg.base !== %s || cfg.workspace !== %s || cfg.board !== %s) process.exit(2);
const me = await new Plane({...cfg, keyRef: DEFAULT_SHARED_KEY_REF, execution: null}).me();
console.log(JSON.stringify({id: me.id, workspace: cfg.workspace, board: cfg.board}));""" % (
            json.dumps((pilot / "src/config.js").as_uri()), json.dumps((pilot / "src/plane.js").as_uri()),
            json.dumps(base), json.dumps(role_provider["workspace"]), json.dumps(provider["board_id"]))
        p = subprocess.run(["node", "--input-type=module", "-e", script], cwd=str(repo), capture_output=True, text=True, timeout=20)
        result = json.loads(p.stdout)
        if p.returncode or result.get("workspace") != role_provider["workspace"] or result.get("board") != provider.get("board_id"):
            return ""
        return result.get("id") or ""
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return ""


def approval_terms(text: str) -> set[str]:
    ignored = {"jarad", "please", "three", "these", "those", "reply", "yes", "agents", "agent", "permission", "approval", "request", "requests", "answers", "grants", "your", "have", "the", "for", "and", "all", "are", "you", "with", "real", "steps", "step", "asked", "this", "that", "requested"}
    return {word for word in re.findall(r"[a-z]{3,}", text.lower()) if word not in ignored}


def requested_items(text: str) -> set[str]:
    """Extract the leading noun from explicitly enumerated approval items; refuse ambiguity."""
    text = OWNER_ASK.sub("", text)
    numbered = re.findall(r"(?:^|\s)(\d+)\.\s*([A-Za-z][A-Za-z-]*)(?:\s+[A-Za-z-]+){0,2}\s*:", text)
    if numbered:
        return {x.lower() for _, x in numbered}
    if ":" not in text:
        return set()
    listed = text.split(":", 1)[1].split(".", 1)[0]
    parts = re.split(r"\s*,\s*|\s+and\s+", listed, flags=re.I)
    return {m.group(1).lower() for p in parts if (m := re.match(r"\s*([A-Za-z][A-Za-z-]*)", p))}


def blocking_restriction(text: str, scope_terms: set[str]) -> bool:
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        sentence = re.sub(r"\bno\s+(?:further\s+)?(?:owner\s+)?(?:approval|permission|input|decision)\s+(?:is\s+)?(?:needed|required)\b|\b(?:i am )?clear(?:ing)? (?:only )?the (?:answered )?authorization hold\b|\bdo not duplicate (?:an )?existing (?:turn|dispatch)\b", "", sentence, flags=re.I)
        if not RESTRICTION.search(sentence) and not REMAINING_INPUT.search(sentence):
            continue
        release = re.search(r"\b(?:deploy(?:ment)?|store.upload|publication|publish(?:ing)?)\b", sentence, re.I)
        separate = re.search(r"\b(?:separate|existing)\b", sentence, re.I)
        if (release and separate and not REMAINING_INPUT.search(sentence)
                and not re.search(r"\b(?:withdraw\w*|withdrew|revok\w*|rescind\w*|retract\w*|not|never|no longer|haven't|hasn't|hadn't|denied|reject\w*)\b", sentence, re.I)
                and not (approval_terms(sentence) & scope_terms)):
            continue
        return True
    return False


def answered_owner_ask(repo: Path, ticket: dict) -> bool:
    """Accept only a single ordered request, explicit owner reply and attributable PM disposition.

    The untagged reply is operational attribution under the PM role policy, not a native-human proof.
    Multiple asks or later restrictions remain ambiguous and therefore held.
    """
    cs = ticket["comments"]
    asks = [i for i, c in enumerate(cs) if OWNER_ASK.match(comment_text(c))]
    if not asks:
        return False
    actor = pm_plane_actor(repo, ticket)
    owner = owner_plane_actor(repo)
    if not actor or not owner or actor == owner:
        return False
    # Every prior ask must itself have a verified, complete disposition. An
    # unresolved earlier question is not erased merely by asking another one.
    for position, ask_i in enumerate(asks):
        end = asks[position + 1] if position + 1 < len(asks) else len(cs)
        if not answered_ask_segment(ticket, cs, ask_i, end, actor, owner):
            return False
    return True


def answered_ask_segment(ticket: dict, cs: list, ask_i: int, end: int, actor: str, owner: str) -> bool:
    for i in range(ask_i + 1, end):
        answer = cs[i]
        text = comment_text(answer)
        try:
            when = parse_ts(answer["created_at"])
            after_ask = when > parse_ts(cs[ask_i]["created_at"])
        except (KeyError, TypeError, ValueError):
            continue
        if (when.tzinfo is None or when < datetime(2026, 11, 29, tzinfo=timezone.utc) or not after_ask
                or answer.get("actor_id") != owner or "actor_kind" not in answer
                or answer.get("actor_kind") is not None or AGENT_COMMENT.match(text) or not OWNER_ANSWER.fullmatch(text)):
            continue
        for j in range(i + 1, end):
            disposition = cs[j]
            dt = comment_text(disposition)
            try:
                ordered = parse_ts(disposition["created_at"]) > when
            except (KeyError, TypeError, ValueError):
                continue
            matching = ANSWER_DISPOSITION.search(dt)
            # A disposition can preserve separate release restrictions, but an additional
            # owner-input request means the shared needs-input label is not ours to clear.
            remaining = re.sub(r"\bno\s+(?:further\s+)?(?:owner\s+)?(?:approval|permission|input|decision)\s+(?:is\s+)?(?:needed|required)\b", "", dt, flags=re.I)
            ask_text = comment_text(cs[ask_i])
            scope_terms = approval_terms(ask_text)
            multiple = re.search(r"\b(two|three|four|five|\d+)\s+(?:setup\s+)?(?:steps|requests|items)\b", ask_text, re.I)
            count = {"two": 2, "three": 3, "four": 4, "five": 5}.get(multiple.group(1).lower(), 0) if multiple else 0
            if multiple and multiple.group(1).isdigit():
                count = int(multiple.group(1))
            items = requested_items(ask_text) if multiple else set()
            disposition_scope = dt[matching.end():].split(".", 1)[0] if matching else ""
            covers_all = (not multiple or (len(items) == count and items <= set(re.findall(r"[a-z]+", disposition_scope.lower()))))
            description = re.sub(r"\bso they wait for Jarad\b", "", ticket.get("description", ""), flags=re.I)
            if (ordered and disposition.get("actor_id") == actor and matching and covers_all
                    and not re.search(r"\b(?:only|except|excluding|other than)\b", disposition_scope, re.I)
                    and not REMAINING_INPUT.search(remaining)
                    and not blocking_restriction(description, scope_terms)
                    and not blocking_restriction(remaining, scope_terms)
                    and len(scope_terms & approval_terms(disposition_scope)) >= (1 if not multiple else 2)
                    and not RESTRICTION.search(dt.split(".", 1)[0])
                    and not any(blocking_restriction(comment_text(c), scope_terms) for c in cs[:ask_i] if not OWNER_ASK.match(comment_text(c)))
                    and not any(blocking_restriction(comment_text(c), scope_terms) for c in cs[ask_i + 1:i])
                    and not any(blocking_restriction(comment_text(c), scope_terms) for c in cs[i + 1:j])
                    and not any(blocking_restriction(comment_text(c), scope_terms) for c in cs[j + 1:])):
                return True
    return False


def fetch_ticket(repo: Path, ref: str) -> dict:
    t = None
    for attempt in range(4):  # Plane throttles a big board read: a refusal is retried, never a verdict
        try:
            t = px_json(repo, "task", "get", ref)["ticket"]
            break
        except Exception:
            if attempt == 3:
                raise
            time.sleep(1 + 2 * attempt)
    if t is None:
        raise ValueError("ticket unreadable")
    cs = sorted(t.get("comments") or [], key=lambda c: c.get("created_at", ""))
    mine = [c["created_at"] for c in cs if is_mine(c)]
    labels = t.get("label_names") or []
    updated = parse_ts(t["updated_at"])
    activity = updated
    # The PM's own comments bump updated_at; measure staleness from the last activity that was not ours.
    if cs and is_mine(cs[-1]) and updated - parse_ts(cs[-1]["created_at"]) <= timedelta(minutes=10):
        others = [c["created_at"] for c in cs if not is_mine(c)] or [t.get("created_at") or t["updated_at"]]
        activity = parse_ts(max(others))
    # The inbox starts at the PM's own last comment on the ticket, or, when it never spoke there, at the day
    # launch mode was declared: a board with months of worker comments is not a backlog of owner messages.
    floor = max(mine) if mine else (load_declaration(repo).get("declared") or "")[:10]
    waiting = [c for c in cs if not AGENT_COMMENT.match(comment_text(c)) and c["created_at"] > floor]
    pri = (t.get("priority") or "none").lower()
    kind_bug = any(l in ("bug", "kind:bug") for l in labels)
    return {
        "ref": ref,
        "project": t.get("project"),
        "seq": int(ref.rsplit("-", 1)[1]),
        "name": t.get("name") or "",
        "description": t.get("description_text") or t.get("description_html") or "",
        "lane": t.get("state_name") or "?",
        "group": t.get("state_group") or "",
        "pri": pri,
        "labels": labels,
        "bug": kind_bug,
        # Agent sessions without their own Plane user write as the operator's account, so origin is read
        # from provenance: an idempotency key (external_id), or the agent-filed label px adds to every
        # ticket an agent session files on the owner's key (pilot src/agent-session.js); else the owner's.
        "origin": "agent" if (t.get("external_id") or t.get("external_source") or "agent-filed" in labels) else "owner",
        "working": "agent:working" in labels,
        "review": "lifecycle:review" in labels,
        # lifecycle:human: the owner took the ticket by hand. A hold like the rest, but the launch pass also
        # never plans or applies a write on it (comments included): only the owner removes the label.
        "human": HUMAN_LABEL in labels,
        "held": any(l in labels for l in ("lifecycle:needs-input", "lifecycle:blocked", "lifecycle:human", "agent:failed")),
        "activity": activity,
        "waiting": waiting,
        "comments": cs,
    }


def scope_dirs(repo: Path, decl: dict) -> dict[str, Path]:
    """Child directories (declaration `scopes:`) whose px scope this PM also drives, by declared name.

    A monorepo parent sees only its own `repo:*` scope from its own directory: px lists, writes and
    stamps by the nearest `.project.json`. Each declared child must sit inside the repo and carry one."""
    out: dict[str, Path] = {}
    root = repo.resolve()
    for name in decl.get("scopes") or []:
        p = (repo / name).resolve()
        if p != root and root in p.parents and (p / ".project.json").is_file():
            out[name] = p
    return out


def board_dirs(repo: Path, decl: dict | None) -> list[Path]:
    return [repo, *scope_dirs(repo, decl or {}).values()]


def ref_dirs(repo: Path, decl: dict | None) -> tuple[str, dict[str, Path], dict[str, str], dict[str, str]]:
    """(board identifier, ref -> the directory whose scope owns it, ref -> state group,
    ref -> the issue's updated_at) across every driven scope. updated_at is the diff key
    for the incremental board cache (board()); an older px whose list rows lack it makes
    every open ref read as changed, which is the old full-read behaviour."""
    ident = ""
    where: dict[str, Path] = {}
    groups: dict[str, str] = {}
    upd: dict[str, str] = {}
    for d in board_dirs(repo, decl):
        listing = px_json(d, "task", "list")
        ident = ident or str(listing.get("board") or "")
        for i in listing.get("issues", []):
            ref = f"{listing.get('board') or ident}-{i['sequence_id']}"
            where.setdefault(ref, d)
            groups.setdefault(ref, i.get("state_group") or "")
            upd.setdefault(ref, str(i.get("updated_at") or ""))
    return ident, where, groups, upd


def load_board_cache() -> dict:
    """The incremental board read cache: ref -> {updated_at, row}. A missing or
    broken file is a cold cache, never an error. Rows are JSON with `activity`
    as ISO text; it is rehydrated to a datetime on load."""
    try:
        data = json.loads(BOARD_CACHE.read_text())
        if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("tickets"), dict):
            raise ValueError("bad shape")
        tickets = {ref: t for ref, t in data["tickets"].items() if isinstance(t, dict) and isinstance(t.get("row"), dict)}
    except Exception:
        tickets = {}
    for t in tickets.values():
        row = t["row"]
        if isinstance(row.get("activity"), str):
            try:
                row["activity"] = parse_ts(row["activity"])
            except ValueError:
                row["activity"] = now()
    return {"schema": 1, "tickets": tickets}


def save_board_cache(cache: dict) -> None:
    """Atomic, best-effort: a failed cache write costs one extra read next pass, never the pass."""
    try:
        BOARD_CACHE.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": 1,
            "tickets": {
                ref: {"updated_at": str(t.get("updated_at") or ""), "row": {**t["row"], "activity": iso(t["row"]["activity"])}}
                for ref, t in cache["tickets"].items()
            },
        }
        tmp = BOARD_CACHE.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload) + "\n")
        tmp.replace(BOARD_CACHE)
    except OSError:
        pass


def board(repo: Path, decl: dict | None) -> tuple[str, dict[str, str], list[dict]]:
    """(board identifier, ref -> state group, the rows of every open ref).

    Incremental: the listing itself (a few paged GETs per scope) runs every
    pass, but a ticket is re-read through `px task get` (~8 Plane GETs each)
    only when its updated_at changed since the cached read - a state move, a
    label change or a new comment all bump it (verified on Plane CE). Without
    this every --monitor/--brief/--apply cost one full `px task get` per open
    ticket: ~2k Plane requests per pass on a big board, ~430k/day across the
    fleet (2026-11-29). LAUNCH_BOARD_CACHE=0 disables (a cold, full read)."""
    ident, _, groups, upd = ref_dirs(repo, decl)
    refs = [r for r, g in groups.items() if g in OPEN]
    caching = os.environ.get("LAUNCH_BOARD_CACHE", "1") != "0"
    tickets = load_board_cache()["tickets"] if caching else {}
    changed = [r for r in refs if not upd.get(r) or tickets.get(r, {}).get("updated_at") != upd[r]]
    if changed:
        with ThreadPoolExecutor(8) as pool:
            fresh = pool.map(lambda r: fetch_ticket(repo, r), changed)
        for row in fresh:
            tickets[row["ref"]] = {"updated_at": upd.get(row["ref"]) or "", "row": row}
    for ref in list(tickets):  # a ref gone from the listing leaves the cache
        if ref not in groups:
            del tickets[ref]
    if caching:
        save_board_cache({"schema": 1, "tickets": tickets})
    return ident, groups, sorted((t["row"] for t in tickets.values() if t["row"]["ref"] in set(refs)), key=lambda r: r["seq"])


HUMAN_LABEL = "lifecycle:human"


def occupies_slot(r: dict) -> bool:
    return r["group"] == "started" and not r["review"] and not r["held"]


def stale(r: dict) -> bool:
    return (r["working"] or occupies_slot(r)) and now() - r["activity"] > timedelta(hours=STALE_HOURS)


def launch_blocker(r: dict) -> bool:
    return r["bug"] and r["origin"] == "owner" and r["pri"] in OWNER_BLOCKING


# ----------------------------------------------------------------------------------- snapshot

def target_line(decl: dict) -> str:
    t = decl.get("target_date") or ""
    if not t:
        return "target none"
    try:
        days = (datetime.strptime(t, "%Y-%m-%d").date() - datetime.strptime(today(), "%Y-%m-%d").date()).days
        return f"target {t} ({days}d)"
    except ValueError:
        return f"target {t}"


# ------------------------------------------------------------------------------------- polish

PACE_HEADROOM = (4, 5)  # pace to 80% of the cap: observed cycle costs vary ~60%, so the outliers still fit
PACE_SAMPLE = 10  # the last N completed runs price one polish cycle when the rolling day holds too few
PACE_DAY_MINUTES = 24 * 60
PACE_STATE = RT / "qa-pace.json"  # the current paced slot {start, until, width}: decided once, held for its width
HERMES_DEFAULT_ECONOMICS = {"enabled": True, "max_daily_runs": 24, "max_daily_tokens": 1_000_000}  # cron/economics.py DEFAULT_POLICY
PACE_TOKEN_LIMIT = 10 ** 12  # absurd caps and run costs are ignored, never an overflow


def _yaml_scalar(text: str):
    v = text.split(" #", 1)[0].strip().strip("'\"")
    if v.lower() in ("true", "yes", "on"):
        return True
    if v.lower() in ("false", "no", "off"):
        return False
    try:
        return int(v.replace("_", ""))
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return v


def _cron_economics(config_text: str) -> dict:
    """`cron.economics` scalars from a Hermes config.yaml, by indentation (the driver is stdlib-only)."""
    out, path = {}, []
    for raw in config_text.splitlines():
        if not raw.strip() or raw.lstrip().startswith(("#", "-")):
            continue
        indent = len(raw) - len(raw.lstrip())
        key, sep, rest = raw.strip().partition(":")
        if not sep:
            continue
        while path and path[-1][0] >= indent:
            path.pop()
        names = [n for _, n in path]
        if rest.strip():
            if names == ["cron", "economics"]:
                out[key.strip()] = _yaml_scalar(rest)
        else:
            path.append((indent, key.strip()))
    return out


def _pace_int(value, default: int) -> int:
    """economics.py `_coerce_int`: int() of the value (floats allowed), floored at 0."""
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _hermes_pass(script: Path) -> tuple[Path, dict] | None:
    """(profile home, cron job) for the Hermes job whose monitor wrapper runs this driver. The wrapper
    (`flume launch enable`, scripts/launch-monitor.sh in the profile) names this file's path, so the match
    never borrows another repo's job or budget. HERMES_HOME may be the profile or the fleet root."""
    roots = []
    env = os.environ.get("HERMES_HOME", "").strip()
    if env:
        roots += [Path(env), *sorted(Path(env).glob("profiles/*"))]
    try:
        import pwd
        real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)  # Hermes may rewrite HOME for its children
    except (ImportError, KeyError, OSError):
        real_home = Path.home()
    for user_home in dict.fromkeys([Path(os.environ.get("HERMES_REAL_HOME") or real_home), Path.home()]):
        roots += sorted((user_home / ".hermes" / "profiles").glob("*"))
    needle = str(script)
    for home in dict.fromkeys(roots):
        try:
            jobs = json.loads((home / "cron" / "jobs.json").read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        jobs = jobs.get("jobs") if isinstance(jobs, dict) else jobs
        mine = []
        for job in jobs if isinstance(jobs, list) else []:
            name = str(job.get("monitor_script") or "") if isinstance(job, dict) else ""
            if not name:
                continue
            wrapper = Path(name) if Path(name).is_absolute() else home / "scripts" / name
            try:
                if needle in wrapper.read_text(encoding="utf-8", errors="replace"):
                    mine.append(job)
            except OSError:
                continue
        if mine:
            return home, sorted(mine, key=lambda j: j.get("enabled") is False)[0]
    return None


def pace_width(base: int) -> int | None:
    """Minutes per polish cycle so the rolling day's cycles fit the Hermes cron admission limits, or None
    when the base cadence already fits (or nothing can be read: pacing fails open to the base slot).

    Mirrors cron/economics.py `policy_from_config`: DEFAULT_POLICY, then config `cron.economics`, then the
    job's `economics` or else `budget`; `enabled: false` admits everything, and a 0 limit is no limit. A
    cycle is priced at the average total_tokens of this job's completed runs in the last 24 hours (the
    last PACE_SAMPLE overall when the day holds fewer than three). Unpaced, a 15 minute pass at ~530k
    tokens a cycle spent a 10M cap by evening and Hermes skipped every fire for the rest of the rolling
    day (green-in-between, 2026-11-30)."""
    try:
        found = _hermes_pass(HERE / "launch-pass.py")
        if not found:
            return None
        home, job = found
        policy = dict(HERMES_DEFAULT_ECONOMICS)
        try:
            policy.update(_cron_economics((home / "config.yaml").read_text(encoding="utf-8", errors="replace")))
        except OSError:
            pass
        override = job.get("economics") or job.get("budget")
        if isinstance(override, dict):
            policy.update(override)
        if not bool(policy.get("enabled", True)):
            return None
        cap = min(_pace_int(policy.get("max_daily_tokens"), 1_000_000), PACE_TOKEN_LIMIT)
        max_runs = _pace_int(policy.get("max_daily_runs"), 24)
        cutoff = now() - timedelta(days=1)
        day, recent = [], []
        try:
            audit = (home / "cron" / "usage_audit.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()[-5000:]
        except OSError:
            audit = []
        for line in audit:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or str(rec.get("job_id")) != str(job.get("id")) or rec.get("status") != "completed":
                continue
            tokens = rec.get("total_tokens")
            if not isinstance(tokens, int) or isinstance(tokens, bool) or not 0 < tokens <= PACE_TOKEN_LIMIT:
                continue
            recent.append(tokens)
            try:
                if parse_ts(str(rec.get("ts"))).astimezone(timezone.utc) >= cutoff:
                    day.append(tokens)
            except (ValueError, TypeError):
                pass
        sample = day if len(day) >= 3 else recent[-PACE_SAMPLE:]
        limits = []
        if cap and sample:
            average = max(1, sum(sample) // len(sample))
            limits.append(cap * PACE_HEADROOM[0] // PACE_HEADROOM[1] // average)
        if max_runs:
            limits.append(max_runs * PACE_HEADROOM[0] // PACE_HEADROOM[1])
        if not limits:
            return None
        cycles = max(1, min(limits))
        if cycles * base >= PACE_DAY_MINUTES:
            return None
        return min(-(-PACE_DAY_MINUTES // (cycles * base)) * base, PACE_DAY_MINUTES)  # whole base slots (ceil), at most a day
    except Exception:  # pacing is advisory: any surprise is the unpaced base slot, never a dead monitor
        return None


def _floor(dt: datetime, width: int) -> datetime:
    epoch_min = int(dt.timestamp()) // 60
    return datetime.fromtimestamp((epoch_min - epoch_min % width) * 60, tz=timezone.utc)


def qa_slot_state() -> tuple[str, bool]:
    """(slot stamp, paced). Unpaced: the UTC minute floored to POLISH_SLOT_MINUTES (default 15), so every
    fire is a new slot and wakes the agent. Paced (pace_width): a slot opens at the floored base minute and
    holds for the paced width; the width is decided once when the slot opens and kept in
    runtime/qa-pace.json, so a run that lands mid-slot and moves the average cannot reopen it. When that
    file cannot be written the slot falls back to a stateless epoch grid of the width (still once a width).
    Note: --monitor and --brief may open a slot and write the file; neither touches the board."""
    base = _int(os.environ.get("POLISH_SLOT_MINUTES"), 15)
    n = now()
    early = None  # the held slot's end, when this fire lands just before it: the next slot starts there
    try:
        held = json.loads(PACE_STATE.read_text())
        start, until, width = parse_ts(held["start"]), parse_ts(held["until"]), int(held["width"])
        sane = (_int(held.get("base"), 0) == base and 0 < width <= PACE_DAY_MINUTES
                and until - start == timedelta(minutes=width))
        if sane and start <= n < until - timedelta(seconds=60):  # a fire a few seconds early still rolls over
            return start.strftime("%Y-%m-%dT%H:%MZ"), True
        if sane and until - timedelta(seconds=60) <= n < until:
            early = until
    except Exception:
        pass
    width = pace_width(base)
    if width is None:
        try:
            PACE_STATE.unlink(missing_ok=True)
        except OSError:
            pass
        return _floor(n, base).strftime("%Y-%m-%dT%H:%MZ"), False
    start = early or _floor(n, base)
    try:
        PACE_STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = PACE_STATE.with_name(f"{PACE_STATE.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"start": iso(start), "until": iso(start + timedelta(minutes=width)),
                                   "width": width, "base": base}) + "\n")
        tmp.replace(PACE_STATE)
    except OSError:
        start = _floor(n, width)
    return start.strftime("%Y-%m-%dT%H:%MZ"), True


def qa_slot() -> str:
    stamp, paced = qa_slot_state()
    return f"{stamp} paced" if paced else stamp


def empty_metrics(decl: dict) -> dict:
    return {"declared": decl.get("declared") or "", "cycles": 0, "proposed": [], "implemented": [], "updated_at": iso(now())}


def load_metrics(decl: dict) -> dict:
    """The polish metrics ledger (runtime/polish-metrics.json), the single source for the status line and
    `flume launch status`. A missing or broken file is an empty ledger, never an error. A ledger whose
    `declared` no longer matches the declaration's is archived to polish-metrics.<old declared>.json and a
    fresh ledger starts."""
    try:
        data = json.loads(METRICS.read_text())
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except Exception:
        return empty_metrics(decl)
    old = str(data.get("declared") or "")
    if old != (decl.get("declared") or ""):
        try:
            METRICS.replace(METRICS.with_name(f"polish-metrics.{old or 'undeclared'}.json"))
        except OSError:
            pass
        return empty_metrics(decl)
    return {
        "declared": old,
        "cycles": data.get("cycles") if isinstance(data.get("cycles"), int) and not isinstance(data.get("cycles"), bool) else 0,
        "proposed": [p for p in data.get("proposed") or [] if isinstance(p, dict) and p.get("ref")],
        "implemented": [r for r in data.get("implemented") or [] if isinstance(r, str)],
        "updated_at": str(data.get("updated_at") or ""),
    }


def save_metrics(m: dict) -> None:
    m["updated_at"] = iso(now())
    METRICS.parent.mkdir(parents=True, exist_ok=True)
    tmp = METRICS.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, indent=2) + "\n")
    tmp.replace(METRICS)


def refresh_implemented(m: dict, groups: dict[str, str]) -> bool:
    """implemented = the proposed refs now in the `completed` state group. True when the ledger changed."""
    have = set(m["implemented"])
    new = {p["ref"] for p in m["proposed"] if p.get("ref") in groups and groups[p["ref"]] == "completed"} - have
    if not new:
        return False
    m["implemented"] = m["implemented"] + sorted(new)
    return True


def metrics_line(m: dict) -> str:
    return f"polish-metrics proposed={len(m['proposed'])} implemented={len(m['implemented'])} cycles={m['cycles']}"


def snapshot_lines(decl: dict, rows: list[dict] | None) -> list[str]:
    if decl["mode"] == "polish":
        lines = [
            "launch-mode: polish",
            f"date {today()}",
            f"declaration {decl['sha']}",
            f"epic {decl.get('epic') or 'none'}",
            f"qa-slot {qa_slot()}",
            metrics_line(load_metrics(decl)),
        ]
    else:
        lines = [
            "launch-mode: launch",
            f"date {today()}",
            f"declaration {decl['sha']}",
            f"epic {decl.get('epic') or 'none'}",
            target_line(decl),
        ]
    if rows is None:
        return lines + ["board UNAVAILABLE"]
    lc, al = set(decl["launch_critical"]), set(decl["after_launch"])
    for r in rows:
        flags = ",".join(f for f, on in (("review", r["review"]), ("held", r["held"]), ("human", r["human"]), ("working", r["working"]), (POLISH_LABEL, POLISH_LABEL in r["labels"])) if on) or "-"
        cut = "lc" if r["ref"] in lc else "al" if r["ref"] in al else "-"
        lines.append("|".join([
            r["ref"], r["lane"], r["pri"], "bug" if r["bug"] else "-", flags, r["origin"], f"cut:{cut}",
            "launch-blocker" if launch_blocker(r) else "-", f"owner-waiting:{len(r['waiting'])}",
            "stale-claim" if stale(r) else "-",
        ]))
    if lc:
        todo = [r["ref"] for r in rows if r["lane"] == "Todo"]
        lines.append("off-cut-todo|" + (",".join(x for x in todo if x not in lc) or "-"))
        lines.append("cut-in-backlog|" + (",".join(r["ref"] for r in rows if r["ref"] in lc and r["group"] == "backlog") or "-"))
    return lines


def repo_monitor_lines(repo: Path) -> list[str]:
    """The repo's own off-board state, so a change the board cannot show (a gate receipt, a store review state) wakes
    the pass (launch mode, and unpaced polish; a paced polish monitor prints only its slot head, so these lines reach
    the agent through the brief at the next slot). Optional and repo-owned: `.scripts/launch-pass.repo-monitor` prints stable lines (no timestamps). Each is
    prefixed `repo|`; a missing, failing or slow script is one fixed line, never an error."""
    if not REPO_MONITOR.is_file():
        return []
    try:
        out = subprocess.run([str(REPO_MONITOR)], cwd=repo, capture_output=True, text=True, timeout=REPO_MONITOR_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return ["repo|UNAVAILABLE"]
    if out.returncode != 0:
        return ["repo|UNAVAILABLE"]
    lines = [l.rstrip() for l in out.stdout.splitlines() if l.strip()]
    extra = len(lines) - REPO_MONITOR_MAX_LINES
    return ["repo|" + l for l in lines[:REPO_MONITOR_MAX_LINES]] + ([f"repo|{extra} more line(s) dropped"] if extra > 0 else [])


def snapshot(repo: Path) -> tuple[dict, list[str], list[dict] | None, str]:
    decl = load_declaration(repo)
    if not decl["active"]:
        return decl, [f"launch-mode: {decl['mode']}"], None, ""
    try:
        ident, groups, rows = board(repo, decl)
    except Exception:
        return decl, snapshot_lines(decl, None) + repo_monitor_lines(repo), None, ""
    if decl["mode"] == "polish":
        # The board was read: refresh implemented (proposed refs now completed) cheaply from the listing.
        m = load_metrics(decl)
        if refresh_implemented(m, groups):
            save_metrics(m)
    return decl, snapshot_lines(decl, rows) + repo_monitor_lines(repo), rows, ident


def monitor(repo: Path) -> int:
    decl = load_declaration(repo)
    if decl["mode"] == "polish":
        stamp, paced = qa_slot_state()
        if paced:
            # A paced slot is the only thing that may wake a polish pass: board rows, the metrics ledger (cycles+1
            # after every applied pass) and repo lines would each wake it again inside the slot. The brief still
            # carries the full snapshot.
            print("\n".join(["launch-mode: polish", f"declaration {decl['sha']}", f"qa-slot {stamp} paced"]))
            return 0
    print("\n".join(snapshot(repo)[1]))
    return 0


# --------------------------------------------------------------------------------------- brief

PLAN_SCHEMA = """\
{"writes": [
  {"op": "comment", "ref": "<ID>-12", "text": "..."},
  {"op": "create",  "title": "...", "description": "...", "labels": ["bare-word"], "priority": "high",
                    "state": "Todo", "key": "launch:slug", "parent": "<EPIC>"},
  {"op": "move",    "ref": "<ID>-12", "lane": "Todo", "text": "why"},
  {"op": "close",   "ref": "<ID>-12", "text": "accepted: shipped in build X"},
  {"op": "cancel",  "ref": "<ID>-12", "text": "why it is not launch work and never will be"},
  {"op": "rank",    "ref": "<ID>-12", "rank": 1, "text": "why"},
  {"op": "link",    "ref": "<ID>-12", "other": "<ID>-13", "blocks": true},
  {"op": "link",    "ref": "<EPIC>", "other": "<ID>-12"},
  {"op": "unhold",  "ref": "<ID>-12", "text": "the call you made on a parked question; clears lifecycle:needs-input"}],
 "roadmap": "# whole new roadmap, at most 40 lines (omit on a quiet pass)",
 "dashboard": [{"op": "upsert|check|uncheck|remove|requirement|marketplaces", "...": "ops and fields are in the dashboard section below; omit when nothing changed"}],
 "note": "one line"}"""


def dashboard_module():
    """launch-dashboard.py, loaded beside this file, or None when it is not shipped (an old scaffold)."""
    if not DASHBOARD.is_file():
        return None
    mod = sys.modules.get("launch_dashboard")
    if mod is None:
        import importlib.util
        sys.modules.setdefault("launch_pass", sys.modules[__name__])
        spec = importlib.util.spec_from_file_location("launch_dashboard", DASHBOARD)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["launch_dashboard"] = mod
        spec.loader.exec_module(mod)
    return mod


def dashboard_brief(repo: Path, decl: dict, rows: list[dict] | None) -> str:
    try:
        mod = dashboard_module()
        return mod.brief_section(repo, decl, rows) if mod else "\n# Launch dashboard\n(launch-dashboard.py is missing: run flume remediate hermes.pm-scaffold)"
    except Exception as e:  # the dashboard never breaks the pass's brief
        return f"\n# Launch dashboard\n(unavailable: {type(e).__name__}: {e})"


def brief(repo: Path) -> int:
    decl, lines, rows, ident = snapshot(repo)
    mode = decl["mode"]
    polish = mode == "polish"
    if not decl["active"]:
        print(f"launch-mode: {mode}")
        if mode == "live":
            print("The product is live (.launch.yaml `mode: live`): there is no finish line to drive. Nothing to do: answer `quiet: live`.")
        else:
            print("No active mode declaration (.launch.yaml absent, or its mode is not `launch` or `polish`). Nothing to do: answer `quiet: develop`.")
        if decl.get("error"):
            print(f"(.launch.yaml problem: {decl['error']}. Treated as develop. Tell the owner in the pass note.)")
        return 0
    prompt = POLISH_PROMPT if polish else PROMPT
    print(_read(prompt).rstrip() or f"({prompt.name} is missing: run flume remediate hermes.pm-scaffold)")
    repo_notes = _read(REPO_PROMPT).strip()
    if repo_notes:
        print(f"\n# This repo's own launch-pass notes ({REPO_PROMPT.name}, owned by the repo)\n{repo_notes}")
    print("\n# Declaration (.launch.yaml, read-only, committed by the owner)")
    print(decl["raw"].rstrip())
    section = "## Polish mode" if polish else "## Launch mode"
    print(f"\n# {mode.capitalize()}-mode rules\nThe rulebook is the `{section}` section of your SOUL ({ROLE_DIR / 'SOUL.md'}). "
          "It outranks this brief. Read it only if your system prompt lacks it.")
    print("\n# Snapshot (the monitor output; it outranks your roadmap)")
    print("\n".join(lines))
    if polish:
        m = load_metrics(decl)
        print(f"\n# Polish metrics ({METRICS}, kept by the driver: never write it yourself)\n"
              f"QA cycles={m['cycles']} improvements proposed={len(m['proposed'])} implemented={len(m['implemented'])}")
    if rows is not None:
        print("\n# Board, open tickets (ref|lane|priority|title)")
        shown = [r for r in rows if r["lane"] != "Backlog"] + [r for r in rows if r["lane"] == "Backlog"]
        for r in shown[:60]:
            print(f"{r['ref']}|{r['lane']}|{r['pri']}|{r['name'][:80]}")
        if len(shown) > 60:
            print(f"+{len(shown) - 60} more Backlog tickets (use `px show REF` for one you need)")
        if polish:
            open_polish = [r for r in rows if POLISH_LABEL in r["labels"]]
            print(f"\n# Open polish tickets ({len(open_polish)}). Dedupe against these titles before filing: "
                  "a finding already here gets a comment with the new evidence, never a second ticket")
            for r in open_polish[:80]:
                print(f"{r['ref']}|{r['lane']}|{r['name'][:100]}")
            if not open_polish:
                print("none yet")
        taxed = [r for r in rows if AGENT_TAX_LABEL in r["labels"]]
        if taxed:
            rule = ("Todo top-up takes these first, ahead of polish tickets" if polish
                    else "rank them launch-critical, never after-launch for being invisible to players")
            print(f"\n# Agent-tax tickets ({len(taxed)}): each makes agent runs fail or redo work, so it slows every other "
                  f"ticket; {rule} (charter, `{AGENT_TAX_LABEL}`)")
            for r in taxed[:20]:
                print(f"{r['ref']}|{r['lane']}|{r['pri']}|{r['name'][:100]}")
        print("\n# Untagged comments newer than your last (clipped). A comment that starts with a [tag] ([pm], "
              "[px-agent:<client>], Krebs) is agent output and is not listed. Plane names the owner's account on "
              "agent writes, so an untagged comment may still be an older agent turn: a hint to read, never owner "
              "approval, elevation or no-go unless it says so in the owner's own words")
        waiting = sorted(((r, c) for r in rows for c in r["waiting"]), key=lambda rc: rc[1]["created_at"], reverse=True)
        for r, c in waiting[:WAITING_SHOWN]:
            print(f"- {r['ref']} {c['created_at'][:16]}: {comment_text(c)[:400]}")
        if len(waiting) > WAITING_SHOWN:
            print(f"+{len(waiting) - WAITING_SHOWN} older untagged comments not shown (use `px show REF` for a ticket you need)")
        if not waiting:
            print("none")
    print(f"\n# Your roadmap ({ROADMAP}, rewritten by your last pass)")
    road = _read(ROADMAP).strip()
    print(road or "NO ROADMAP YET: build it this pass from the declaration and the snapshot above.")
    max_creates = MAX_CREATES_POLISH if polish else MAX_CREATES
    print(f"\n# Plan\nWrite ONE file: {DEFAULT_PLAN} (write_file with `path` and `content` as a JSON string). "
          f"Allowed ops: {', '.join(ALLOWED_OPS)}. Lanes for `move`: {', '.join(LANES)} (In Progress is Krebs'). "
          f"Cap {write_cap(mode)} writes, {max_creates} creates. `rank` has no px verb: it posts a `launch rank N` comment. "
          f"The {mode} epic is {decl.get('epic') or 'not declared'}: a `link` with it on either side, or a `create` "
          "whose `parent` is it, makes the ticket a member of it (an epic never blocks); any other `parent` is a "
          "same-board sub-issue. "
          "Refs must be on this board (BOARD = " + (ident or "this board") + "). Comments are tagged "
          f"`{tag()}` by the driver. Shape:")
    print(PLAN_SCHEMA)
    if polish:
        print(f"\nPolish creates: title `[area:kind] ...` (free-form lowercase words inside the title, e.g. "
              "`[ux:improvement] The location of the X element sometimes blocks Y`). The driver adds the bare-word "
              f"`{POLISH_LABEL}` label, idempotency source `polish-pass` and default key `polish:<hash>`. Creates land "
              f"in Backlog; each cycle also tops Todo up to todo_depth {decl['todo_depth']} with the highest-value "
              "polish tickets (a `move` per ticket).")
    kids = scope_dirs(repo, decl)
    if kids:
        print(f"\nChild scopes you also drive (the board lists and writes them by ref): {', '.join(kids)}. "
              "A `create` with `\"scope\": \"<one of them>\"` files the ticket from that child's directory "
              "(its `repo:*` label); without `scope` it lands in the repo's own scope. Join it to the epic with "
              "`parent` as usual. Never edit child code.")
    if polish:
        print("\n# Launch dashboard\nLaunch-only: it stays inert while polishing, and `dashboard` ops in a polish "
              "plan are refused.")
    else:
        print(dashboard_brief(repo, decl, rows))
    print(f"\nApply with: python3 {Path(__file__).resolve()} --apply")
    return 0


# --------------------------------------------------------------------------------------- apply

def write_cap(mode: str = "") -> int:
    default = WRITE_CAP_POLISH if mode == "polish" else WRITE_CAP_DEFAULT
    try:
        return max(1, int(os.environ.get("LAUNCH_PASS_MAX", str(default))))
    except ValueError:
        return default


def malformed(w: dict) -> str:
    """Why a write's fields do not have the plan schema's types, or "" when they do."""
    for k in STRING_FIELDS:
        if w.get(k) is not None and not isinstance(w[k], str):
            return f"`{k}` must be a string"
    labels = w.get("labels")
    if labels is not None and not (isinstance(labels, list) and all(isinstance(l, str) for l in labels)):
        return "`labels` must be a list of strings"
    if w.get("blocks") is not None and not isinstance(w["blocks"], bool):
        return "`blocks` must be true or false"
    if w.get("op") in NEEDS_TEXT and not (w.get("text") or "").strip():
        return f"`{w['op']}` needs a `text` saying why"
    return ""


def label_ok(label: str) -> bool:
    label = label.strip()
    if not label or label.startswith("-") or "," in label:
        return False
    return ":" not in label or label.startswith(OPEN_AXES)


def lease(cmd: str, lock: Path, owner: str, ttl: int | None = None) -> bool:
    argv = [sys.executable, str(LEASE_SCRIPT), cmd, str(lock), owner]
    if cmd == "acquire" and ttl is not None:
        argv += ["--ttl", str(ttl)]
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def lease_owner(repo: Path) -> str:
    return os.environ.get("HERMES_BOARD_LEASE_OWNER") or f"hermes:{agent_id(repo)}:launch-pass:{uuid.uuid4().hex}"


def lease_path() -> Path:
    return Path(os.environ.get("HERMES_BOARD_LEASE_PATH") or RT / "wip-driver.lock")


def checked_path(path: Path) -> Path:
    """Canonical spelling without following links; missing output leaves are allowed."""
    path = path.absolute()
    for part in [*reversed(path.parents), path]:
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"path aliases (symlinks) are forbidden: {part}")
        if part != path and not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"non-directory path ancestor: {part}")
        if part == path and not stat.S_ISDIR(info.st_mode):
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(f"path must be a regular file without hardlink/inode aliases: {part}")
    return Path(os.path.abspath(path))


def apply_paths(repo: Path, path: Path) -> tuple[Path, Path]:
    """Only the desk's runtime owns lease/output locations, never an env-selected victim.

    An explicit input may also be an external reviewed JSON file, but no other desk,
    repository source/product file, or reserved runtime/config/identity output is a plan.
    Reject multi-linked inputs instead of trying to enumerate their inode aliases.
    """
    runtime = checked_path(RT)
    checked_path(RECEIPTS)
    path, lock = checked_path(path), checked_path(lease_path())
    if ".applied" in path.stem:
        raise ValueError("archived plans cannot be replayed; reconcile current evidence into a new plan")
    reserved = {"runtime-state.json", "launch-dashboard.json", "launch-dashboard-cards.json",
                "identity.json", "config.json", "role.json", "package.json", "package-lock.json"}
    external = not path.is_relative_to(repo.resolve()) and not path.is_relative_to(ROLE_DIR)
    other_context = any((parent / marker).exists() for parent in path.parents
                        for marker in ("role.yaml", ".project.json", ".git", "pyproject.toml", "package.json"))
    own_plan = (path.parent == runtime and (path.name in ("launch-pass.json", "plan.json")
                or path.name.endswith(("-plan.json", ".plan.json"))))
    if (path.suffix != ".json" or path.name in reserved or path.name.startswith(".")
            or not (own_plan or (external and not other_context
                                 and path.parent.name not in ("runtime", "profiles", ".scripts")))):
        raise ValueError(f"protected source/product/runtime/other-desk path is not a plan: {path}")
    inherited = bool(os.environ.get("HERMES_BOARD_LEASE_OWNER"))
    if (lock.parent != runtime or lock.name == "launch-dashboard.lock"
            or not re.fullmatch(r"[A-Za-z0-9_-]+\.lock", lock.name)
            or (not inherited and lock.name != "wip-driver.lock")):
        raise ValueError("lease path must be this desk's runtime/wip-driver.lock; "
                         "inherited exact owners may use an existing runtime/*.lock lease")
    checked_path(Path(str(lock) + ".flock"))
    if lock == path:
        raise ValueError("plan and lease paths must be distinct")
    if lock.exists():
        data = json.loads(lock.read_bytes())
        if (not isinstance(data, dict) or not isinstance(data.get("owner"), str) or not data["owner"]
                or any(isinstance(data.get(k), bool) or not isinstance(data.get(k), (int, float))
                       for k in ("heartbeat_at", "ttl")) or data["ttl"] <= 0):
            raise ValueError("existing lease path does not contain a board lease")
    else:
        data = None
    if inherited and (not data or data["owner"] != os.environ["HERMES_BOARD_LEASE_OWNER"]
                      or time.time() - data["heartbeat_at"] >= data["ttl"]):
        raise ValueError("inherited exact owner does not hold a fresh lease")
    return path, lock


def renew_lease(lock: Path, owner: str) -> bool:
    # refresh alone resurrects an expired board-lease: first require a fresh holding.
    return lease("held", lock, owner) and lease("refresh", lock, owner) and lease("held", lock, owner)


def plan_identity(info: os.stat_result) -> tuple:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def capture_plan(path: Path) -> tuple[bytes, tuple]:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        before = os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError("plan must be a regular file without hardlink/inode aliases")
        body = f.read()
        identity = plan_identity(before)
        if identity != plan_identity(os.fstat(f.fileno())) or identity != plan_identity(path.lstat()):
            raise ValueError("plan changed since validation; retained without applying")
    return body, identity


class PlanArchiveError(ValueError):
    def __init__(self, archive: Path):
        self.archive = archive
        super().__init__(f"plan changed since validation; input retained, captured checkpoint: {archive}; nothing applied")


def archive_plan(path: Path, body: bytes, identity: tuple) -> Path:
    if ".applied" in path.stem:
        raise ValueError("archived plans cannot be replayed; reconcile current evidence into a new plan")
    if capture_plan(path) != (body, identity):
        raise ValueError("plan changed since validation; retained without applying")
    digest = hashlib.sha256(body).hexdigest()
    archive = path.with_name(f"{path.stem}.{digest}.applied.json")
    # Copy the captured bytes, NOT a hardlink/re-open of mutable input. O_EXCL
    # preserves checkpoints, including on partial IO failure. Never unlink the input:
    # portable filesystems offer no atomic compare-and-unlink against replacement.
    fd = os.open(archive, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w+b") as f:
        f.write(body)
        f.flush()
        os.fsync(f.fileno())
        f.seek(0)
        if hashlib.sha256(f.read()).hexdigest() != digest:
            raise ValueError(f"archive digest verification failed; checkpoint retained: {archive}")
        os.fchmod(f.fileno(), 0o400)
    try:
        unchanged = capture_plan(path) == (body, identity)
    except (OSError, ValueError):
        unchanged = False
    if not unchanged:
        raise PlanArchiveError(archive)
    return archive


def source_version() -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (Path(__file__), LEASE_SCRIPT, PROMPT, HERE / "launch-pilot-refusal.mjs") if p.is_file()}


def write_receipt(repo: Path, owner: str, plan: dict, entries: list[dict], **extra) -> Path:
    stamp = f"{now():%Y%m%dT%H%M%S.%fZ}-{uuid.uuid4().hex}"
    RECEIPTS.mkdir(parents=True, exist_ok=True)
    path = RECEIPTS / f"{stamp}.json"
    body = {"schema": "launch-receipt/2", "stamp": stamp, "date": today(), "repo": str(repo),
            "actor": agent_id(repo), "owner": owner, "source": source_version(), "cap": write_cap(),
            "note": str(plan.get("note") or "")[:300], "plan": plan, "results": entries, **extra}
    with path.open("x") as f:
        f.write(json.dumps(body, indent=2) + "\n")
    for entry in entries:
        print(f"{entry['op']} {entry.get('ref', '')}: {entry['status']}: {entry['detail']}".replace(" : ", ": "))
    print(f"receipt: {path}")
    return path


PILOT_BRIDGE = HERE / "launch-pilot-refusal.mjs"
# Schema membership for the pinned report, not a consumer capability engine.
PILOT_CAPABILITY_NAMES = {
    "guarantees": frozenset(("atomic_expected_revision", "atomic_human_hold_absence",
                            "atomic_state_labels_comment", "bound_operation_identity",
                            "lost_response_reconciliation", "commit_time_lease_fencing")),
    "launch_guarantees": frozenset(("atomic_actor_scope", "atomic_expected_state", "atomic_expected_labels",
                                   "atomic_expected_assignments", "atomic_comment_guard", "atomic_live_worker_absence",
                                   "atomic_nonterminal", "atomic_hold_delta", "verified_resume_readback",
                                   "atomic_final_unhold", "atomic_relation_endpoints", "atomic_relation_change",
                                   "atomic_open_blocker_absence")),
}


PILOT_DIAGNOSTIC_LIMIT = 65536


def pilot_diagnostics(result: dict, stdout: bytes, stderr: bytes, returncode: int | None, *, timed_out=False):
    for name, raw in (("stdout", stdout), ("stderr", stderr)):
        result["pilot_" + name] = raw[:PILOT_DIAGNOSTIC_LIMIT].decode("utf-8", errors="replace")
        result["pilot_" + name + "_truncated"] = len(raw) > PILOT_DIAGNOSTIC_LIMIT
    result["pilot_returncode"] = returncode  # negative is a signal; None means unavailable
    result["pilot_timed_out"] = timed_out


def pilot_uncertain(result: dict) -> dict:
    return {**result, "status": "uncertain", "mutation_attempted": None, "effects": "unknown",
            "detail": "unsafe unexpected Pilot capability/identity/result; effects unknown; no replay/fallback"}


def pilot_refusal(repo: Path, w: dict, observed: dict) -> dict:
    """Consume the real owner API, never elevate it into a sending lane.

    The source selector only locates a byte-pinned offline export. It cannot enable
    writes. Ordinary CLI observations lack a native revision/complete ID mapping;
    those requests receive an explicit pre-call incomplete refusal.
    """
    result: dict = {"detail": "pilot_guarded_mutation_unavailable: no verified Pilot source export; no board mutation attempted",
                    "effects_scope": "this_invocation_only", "prior_outcome": "unknown", "effects": "none"}
    source = os.environ.get("LAUNCH_PILOT_SOURCE")
    if not source:
        return result
    cfg = (project(repo).get("ticket_provider") or {})
    # No ambient Pilot configuration, credential resolution or default live endpoint.
    binding = {"provider": cfg.get("type", "plane"), "base": cfg.get("base"),
               "workspace": cfg.get("workspace"), "board": cfg.get("board_id"),
               "scopeLabel": cfg.get("scope_label")}
    proposal = w.get("protected_proposal")
    mismatch = "incomplete native observation/proposal; updated_at is not a provider revision"
    kind = {"hold": "launch_hold", "resume": "launch_resume", "comment": "launch_comment"}.get(w["op"])
    if not kind:
        mismatch = ("no safe Pilot constituent mapping for " + w["op"] +
                    "; clear-hold is not final-unhold; refused resume supplies no readback")
        proposal = None
    elif proposal is not None:
        t = observed.get(w.get("ref"), {}).get("native", {})
        try:
            guards, payload = proposal["guards"], proposal["payload"]
            expected = guards["expected"]
            target = proposal["target"]
            if (not {"type", "base", "workspace", "board_id", "scope_label"}.issubset(cfg)
                    or any(not isinstance(cfg[k], str) or not cfg[k].strip()
                           for k in ("base", "workspace", "board_id"))
                    or proposal["constituent"] != kind or not t.get("revision")
                    or t["revision"] != guards["expected_revision"]
                    or t["revision"] == observed[w["ref"]]["revision"]
                    or target != {"workspace": binding["workspace"], "board_id": binding["board"],
                                  "scope_label": binding["scopeLabel"], "ticket_id": t["id"]}
                    or t["project"] != binding["board"]
                    or expected != {"state": t["state"], "labels": t["labels"], "assignments": t["assignments"]}
                    or sorted(l["name"] for l in t["labels"]) != sorted(observed[w["ref"]]["labels"])
                    or t["state"]["name"] != observed[w["ref"]]["lane"]
                    or t["state"]["group"] != observed[w["ref"]]["group"]
                    or t["assignments"] != observed[w["ref"]]["assignees"]):
                raise ValueError("proposal does not match complete native observation")
            # Exact intent is constrained here; the owner validates native ID grammar.
            comment = w.get("text") if kind == "launch_comment" else w["reason"] + "\n" + w["evidence"]
            if payload.get("comment") != comment:
                raise ValueError("proposal comment differs from reviewed intent")
            if kind == "launch_hold" and (set(payload) != {"labels", "comment"}
                    or payload["labels"].get("remove") != []
                    or [l["name"] for l in payload["labels"]["add"]] != [w["hold"]]):
                raise ValueError("hold delta differs from reviewed intent")
            if kind == "launch_resume" and (set(payload) != {"state", "comment"}
                    or payload["state"]["name"] != "Todo"):
                raise ValueError("resume must retain holds and propose Todo only")
            if kind == "launch_comment" and set(payload) != {"comment"}:
                raise ValueError("comment must not propose another effect")
            mismatch = ""
        except (KeyError, TypeError, ValueError):
            proposal = None
    if proposal is None:
        result["detail"] = "pilot_guarded_mutation_unavailable: " + mismatch
        return result  # incomplete intent/observation is refused before any child
    request = json.dumps({"source": source, "cfg": binding, "proposal": proposal}).encode("utf-8")
    try:
        child = subprocess.Popen(["node", str(PILOT_BRIDGE)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=repo)
    except OSError as exc:
        # Popen construction failed: the helper executable never started.
        result["detail"] = "pilot_guarded_mutation_unavailable: owner bridge spawn failed; no fallback"
        result["pilot_spawn_error"] = type(exc).__name__
        return result
    # No exception after successful spawn is evidence of no effects.
    try:
        stdout, stderr = child.communicate(request, timeout=30)
    except Exception as exc:
        child.kill()
        stdout, stderr = child.communicate()
        pilot_diagnostics(result, stdout, stderr, child.returncode,
                          timed_out=isinstance(exc, subprocess.TimeoutExpired))
        result["pilot_execution_error"] = type(exc).__name__
        return pilot_uncertain(result)
    pilot_diagnostics(result, stdout, stderr, child.returncode)
    try:
        if result["pilot_stdout_truncated"] or result["pilot_stderr_truncated"]:
            raise ValueError("oversized owner bridge output")
        report = json.loads(stdout)
        result["pilot"] = report
        if child.returncode or stderr.strip() or not isinstance(report, dict):
            raise ValueError("unexpected owner bridge exit/output")
        receipt = report.get("receipt")
        caps = report.get("capabilities")
        if (report.get("source") != {"commit": "b0f9dea8aa78bf0548f239af7f178f383748d722",
                                     "sha256": "f8d034c127fe615659550e96c4d19345a5bbfa5bdcbec4e7bef1a838410260b2"}
                or not isinstance(caps, dict) or caps.get("schema") != "pilot/protected-pm-capabilities@1"
                or caps.get("provider") != binding["provider"] or caps.get("execution") != "refusal_only"
                or caps.get("deployment") != "unknown"):
            raise ValueError("unexpected Pilot capability/identity")
        for namespace, names in PILOT_CAPABILITY_NAMES.items():
            values = caps.get(namespace)
            if not isinstance(values, dict) or set(values) != names:
                raise ValueError("incomplete or malformed Pilot capability map")
            if any(value != "unknown" for value in values.values()):
                raise ValueError("unexpected Pilot capability status")
        if not isinstance(receipt, dict):
            raise ValueError("missing or malformed Pilot refusal receipt")
        if receipt is not None and not (
                receipt.get("schema") == "pilot/protected-pm-receipt@1"
                and receipt.get("provider") == binding["provider"]
                and receipt.get("ok") is False and receipt.get("refused") is True
                and receipt.get("attempted") is False and receipt.get("attempts") == []
                and receipt.get("effects") == "none" and receipt.get("effects_scope") == "this_invocation_only"
                and receipt.get("outcome") == "not_attempted" and receipt.get("prior_outcome") == "unknown"
                and receipt.get("retry") == "do_not_send"
                and receipt.get("code") in ("protected_pm_unavailable", "protected_pm_invalid_request")):
            raise ValueError("unsafe unexpected Pilot result")
        result.pop("pilot_stdout")  # decoded report is retained without duplicating valid output
        result["detail"] = "pilot_guarded_mutation_unavailable: " + (mismatch or (receipt or {}).get("code", "missing refusal receipt"))
    except Exception:
        # This boundary is deliberately conservative for every post-call parsing
        # or validation failure; never downgrade it to a precondition refusal.
        return pilot_uncertain(result)
    return result


def recovery_shape(w: dict) -> str:
    if set(w) - {"op", "ref", "reason", "evidence", "expected", "hold", "remove_holds", "protected_proposal"}:
        return "unknown recovery field"
    for key in ("reason", "evidence"):
        if not isinstance(w.get(key), str) or not w[key].strip():
            return f"recovery requires nonempty {key}"
    exp = w.get("expected")
    if not isinstance(exp, dict) or set(exp) != {"lane", "holds", "revision"}:
        return "expected requires exactly lane, holds, revision (updated_at)"
    if exp["lane"] not in ("Backlog", "Todo", "In Progress") or not isinstance(exp["revision"], str) or not exp["revision"].strip():
        return "expected lane/revision invalid"
    holds = exp["holds"]
    if (not isinstance(holds, list) or not all(isinstance(h, str) and h in HOLD_LABELS for h in holds)
            or len(set(holds)) != len(holds)):
        return "expected holds must enumerate distinct known holds"
    if w["op"] == "hold":
        if w.get("hold") not in MUTABLE_HOLDS or "remove_holds" in w:
            return "hold requires one permitted hold; no implicit removal"
    else:
        removed = w.get("remove_holds")
        if (not isinstance(removed, list) or not removed or "hold" in w
                or not all(isinstance(h, str) and h in MUTABLE_HOLDS for h in removed)
                or len(set(removed)) != len(removed)):
            return "remove_holds must explicitly enumerate distinct removable holds"
    return ""


def board_precondition(repo: Path, ref: str) -> dict:
    t = px_json(repo, "task", "get", ref).get("ticket")
    if not isinstance(t, dict):
        raise ValueError(f"{ref}: ticket unreadable")
    labels = t.get("label_names")
    if (not isinstance(labels, list) or not all(isinstance(x, str) for x in labels)
            or not isinstance(t.get("assignees"), list) or not t.get("updated_at")
            or t.get("state_group") not in OPEN | {"completed", "cancelled"}):
        raise ValueError(f"{ref}: incomplete ticket preconditions")
    if HUMAN_LABEL in labels:
        raise ValueError(f"{ref}: lifecycle:human is owner-held")
    if "agent:working" in labels:
        raise ValueError(f"{ref}: live worker (agent:working)")
    if t["state_group"] in ("completed", "cancelled"):
        raise ValueError(f"{ref}: terminal ticket")
    if t.get("archived_at"):
        raise ValueError(f"{ref}: archived ticket")
    return {"lane": t.get("state_name"), "holds": sorted(h for h in labels if h in HOLD_LABELS),
            "revision": t["updated_at"], "labels": labels, "assignees": t["assignees"],
            "group": t["state_group"],
            "native": {"id": t.get("id"), "project": t.get("project"), "revision": t.get("revision"),
                       "state": t.get("state"), "labels": t.get("labels"), "assignments": t["assignees"]}}


def validate_board_request(repo: Path, decl: dict, w: dict, observed: dict) -> str:
    op = w.get("op")
    if op not in (*ALLOWED_OPS, *RECOVERY_OPS):
        return "op not allowed for the launch pass"
    bad = malformed(w)
    if bad:
        return bad
    if op in RECOVERY_OPS:
        bad = recovery_shape(w)
        if bad:
            return bad
    ident = (project(repo).get("ticket_provider") or {}).get("identifier")
    if not isinstance(ident, str) or not ident:
        return "board identifier unreadable"
    # Listings prove owned scope membership; px reads by ref alone are cross-scope.
    _, where, _, _ = ref_dirs(repo, decl)
    refs = [w.get(k) for k in ("ref", "other", "parent") if w.get(k)]
    if op != "create" and not w.get("ref"):
        return "bad ref"
    for ref in refs:
        m = REF.fullmatch(ref) if isinstance(ref, str) else None
        if not m or m.group(1) != ident or ref not in where:
            return f"{ref}: foreign board/scope or unreadable membership"
        observed[ref] = board_precondition(where[ref], ref)
    if op in RECOVERY_OPS:
        t = observed[w["ref"]]
        exp = w["expected"]
        if any(t[k] != (sorted(exp[k]) if k == "holds" else exp[k]) for k in ("lane", "holds", "revision")):
            return "stale expected lane/holds/revision"
        if op != "hold":
            if not set(w["remove_holds"]).issubset(t["holds"]):
                return "requested removable hold is not present"
            if op == "clear-hold" and t["lane"] != "Backlog" and not (set(t["holds"]) - set(w["remove_holds"])):
                return "clear-hold would expose ready/started work; use guarded resume"
        if op == "resume":
            if set(t["holds"]) - set(w["remove_holds"]):
                return "remaining holds refuse resume"
            # A relation read is required even when no blocker is expected. Unknown is not clear.
            relations = px_json(where[w["ref"]], "link", "list", w["ref"]).get("relations")
            if not isinstance(relations, list):
                return "relations unreadable"
            observed["relations"] = relations
            if relations:
                return "relations require owner-verified blocker resolution; resume refused"
    return ""


def apply_board_only(repo: Path, decl: dict, plan_path: Path, plan: dict, plan_bytes: bytes,
                     plan_stat: tuple, lock: Path) -> int:
    plan_digest = hashlib.sha256(plan_bytes).hexdigest()
    # Validate incompatible fields before even acquiring a lease or archiving the plan.
    if (set(plan) - {"writes", "note", "dashboard", "roadmap"}
            or ("dashboard" in plan and plan["dashboard"] not in (None, []))
            or ("roadmap" in plan and plan["roadmap"] not in (None, ""))):
        print("PLAN REFUSED: board-only forbids dashboard/roadmap requests and unknown fields. Nothing written.")
        return 2
    owner = lease_owner(repo)
    entries = []
    acquired = False
    release_ok = None
    outcome = "skipped"
    exit_code = 4
    archive = None
    try:
        if plan.get("writes"):
            if not LEASE_SCRIPT.is_file():
                raise ValueError("lease script missing")
            lock.parent.mkdir(parents=True, exist_ok=True)
            inherited = bool(os.environ.get("HERMES_BOARD_LEASE_OWNER"))
            if inherited:
                if not lease("held", lock, owner):
                    raise ValueError("inherited exact owner does not hold a fresh lease")
            elif not take_lease(lock, owner):
                exit_code = 3
                raise ValueError("LEASE HELD: plan kept; nothing written")
            acquired = True
        archive = archive_plan(plan_path, plan_bytes, plan_stat)
        for i, w in enumerate(plan.get("writes", []), 1):
            entry = {"i": i, "op": w.get("op") if isinstance(w, dict) else None,
                     "ref": w.get("ref", "") if isinstance(w, dict) else "", "status": "refused",
                     "observed": {}, "mutation_attempted": False, "detail": "not attempted"}
            entries.append(entry)
            if i > write_cap():
                entry.update(status="skipped", detail="write cap")
                continue
            if not renew_lease(lock, owner):
                raise ValueError(f"lease lost/expired before write {i}; no mutation attempted")
            try:
                reason = (validate_board_request(repo, decl, w, entry["observed"]) if isinstance(w, dict)
                          else "write is not an object")
                if not renew_lease(lock, owner):
                    raise ValueError("lease lost/expired during precondition reads")
                if reason:
                    entry["detail"] = reason
                    continue
            except Exception as exc:
                entry["detail"] = f"precondition refused: {type(exc).__name__}: {exc}"
                continue
            # Do not let dependency/result failures enter the precondition catch.
            try:
                entry.update(pilot_refusal(repo, w, entry["observed"]))
            except Exception:
                entry.update(pilot_uncertain(entry))
            if entry["status"] == "uncertain":
                break  # unexpected result is unsafe: no subsequent constituent/replay
        outcome = ("uncertain" if any(e["status"] == "uncertain" for e in entries)
                   else "refused" if entries else "skipped")
    except Exception as exc:
        if isinstance(exc, PlanArchiveError):
            archive = exc.archive
        entries.append({"op": "apply", "status": "refused", "detail": f"{type(exc).__name__}: {exc}",
                        "mutation_attempted": False})
        outcome = "refused"
    finally:
        if acquired:
            release_ok = lease("release", lock, owner)
    try:
        write_receipt(repo, owner, plan, entries, board_only=True, outcome=outcome,
                      lease_path=str(lock), lease_released=release_ok, plan_sha256=plan_digest,
                      archive=str(archive) if archive else None,
                      atomicity=("unsafe unexpected dependency result; effects unknown; no fallback/replay"
                                 if outcome == "uncertain" else
                                 "unavailable: no provider conditional mutation; all board writes refused"))
    except Exception as exc:
        print(f"RECEIPT FAILED: {type(exc).__name__}: {exc}; outcome={outcome}; no fallback/replay", file=sys.stderr)
        return 1
    return exit_code if outcome in ("refused", "uncertain") else 0


def take_lease(lock: Path, owner: str) -> bool:
    try:
        wait = float(os.environ.get("LAUNCH_LEASE_WAIT", "45"))
    except ValueError:
        wait = 45.0
    deadline = time.monotonic() + wait
    while True:
        ttl_text = os.environ.get("HERMES_BOARD_LEASE_TTL")
        ttl = int(ttl_text) if ttl_text else None
        if lease("acquire", lock, owner, ttl=ttl):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(min(5.0, max(0.0, deadline - time.monotonic())))


def apply(repo: Path, plan_arg: str | None, board_only: bool = False) -> int:
    decl = load_declaration(repo)
    if not decl["active"]:
        print(f"launch-mode: {decl['mode']}: apply refused, nothing written.")
        return 0
    polish = decl["mode"] == "polish"
    proj = project(repo)
    if not LEASE_SCRIPT.is_file():
        print(f"ERROR: lease script missing: {LEASE_SCRIPT}. Nothing written.", file=sys.stderr)
        return 2
    plan_path = Path(plan_arg) if plan_arg else DEFAULT_PLAN
    try:
        plan_path, lock = apply_paths(repo, plan_path)
    except (OSError, ValueError) as exc:
        print(f"PLAN PATH REFUSED: {exc}. Nothing written.")
        return 4
    try:
        plan_bytes, plan_stat = capture_plan(plan_path)
        plan = json.loads(plan_bytes)
        if not isinstance(plan, dict) or not isinstance(plan.get("writes", []), list):
            raise ValueError("plan must be an object with a `writes` list")
    except Exception as e:
        print(f"PLAN UNREADABLE: {e}. Nothing written.")
        return 1
    writes = plan.get("writes") or []
    if board_only:
        return apply_board_only(repo, decl, plan_path, plan, plan_bytes, plan_stat, lock)
    if any(isinstance(w, dict) and w.get("op") in RECOVERY_OPS for w in writes):
        print("PLAN REFUSED: recovery requires --apply PLAN --board-only; " + "pilot_guarded_mutation_unavailable: recovery disabled; no ordinary fallback")
        return 4
    ident = (proj.get("ticket_provider") or {}).get("identifier") or ""
    owner = lease_owner(repo)
    inherited = bool(os.environ.get("HERMES_BOARD_LEASE_OWNER"))
    cap = write_cap(decl["mode"])
    max_creates = MAX_CREATES_POLISH if polish else MAX_CREATES
    metrics = load_metrics(decl) if polish else None
    proposed_now: list[dict] = []
    if metrics is not None:
        metrics["cycles"] += 1  # one apply in polish mode is one QA cycle, even with zero writes
    entries: list[dict] = []
    if len(writes) > cap:
        entries.append({"op": "cap", "status": "skip", "detail": f"{len(writes)} writes planned, applying the first {cap}"})
        writes = writes[:cap]

    children = scope_dirs(repo, decl)
    try:
        where = ref_dirs(repo, decl)[1] if children else {}
    except Exception:
        where = {}  # board unreadable: every write falls back to the repo's own scope, px enforces the rest

    def at(ref: str) -> Path:
        """The directory px must run in for this ref: the child scope that owns it, else the repo."""
        return where.get(ref, repo)

    def get(ref: str) -> dict | None:
        try:
            return fetch_ticket(repo, ref)
        except Exception:
            return None

    constituent_writes: list[dict] = []
    current_i = 0
    current_write: dict = {}

    class LeaseLost(RuntimeError):
        pass

    def write(directory: Path, *args: str) -> tuple[bool, str]:
        if not renew_lease(lock, owner):
            raise LeaseLost("lease lost/expired before constituent mutation")
        ok, msg = px_write(directory, *args)
        command = " ".join(args[:2]) if args[0] in ("task", "label", "epic", "link") else args[0]
        constituent_writes.append({"i": current_i, "op": current_write.get("op"),
                                   "ref": current_write.get("ref", ""), "command": command,
                                   "status": "ok" if ok else "unknown"})
        return ok, msg

    def tagged(text: str) -> str:
        text = (text or "").strip()[:1500]
        return text if text.startswith(tag()) else f"{tag()} {text}".strip()

    def record(i: int, w: dict, status: str, detail: str) -> None:
        entries.append({"i": i, "op": w.get("op"), "ref": w.get("ref", ""), "status": status, "detail": detail})

    creates = 0
    epic = str(decl.get("epic") or "")

    def on_board(r: str) -> bool:
        m = REF.match(r)
        return bool(m) and (not ident or m.group(1) == ident)

    def one(i: int, w) -> None:
        nonlocal creates
        if not isinstance(w, dict):
            return record(i, {}, "skip", "write is not an object")
        op = w.get("op")
        if op in RECOVERY_OPS:
            return record(i, w, "refused", "recovery requires --board-only; " + "pilot_guarded_mutation_unavailable: recovery disabled; no ordinary fallback")
        if op not in ALLOWED_OPS:
            return record(i, w, "skip", "op not allowed for the launch pass")
        bad = malformed(w)
        if bad:
            return record(i, w, "skip", bad)
        ref = w.get("ref") or ""
        if op != "create":
            if not REF.match(ref):
                return record(i, w, "skip", "bad ref")
            if not on_board(ref):
                return record(i, w, "skip", f"ref is not on this board ({ident})")
        text = tagged(w.get("text") or "")
        # The owner holds a lifecycle:human ticket by hand: no write of any op lands on it (as ref or `other`).
        if op != "create":
            for touched in (ref, w.get("other") or "") if op == "link" else (ref,):
                if not REF.match(touched):
                    continue
                th = get(touched)
                if th is not None and th["human"]:
                    return record(i, w, "skip", f"{touched} is held by the owner (lifecycle:human)")

        if op in ("comment", "rank"):
            if op == "rank":
                try:
                    rank = int(w.get("rank"))
                    if rank < 1 or isinstance(w.get("rank"), bool):
                        raise ValueError
                except (TypeError, ValueError):
                    return record(i, w, "skip", "rank needs an integer >= 1")
                body = tagged(f"launch rank {rank}: {(w.get('text') or '').strip()}")
            else:
                body = text
            t = get(ref)
            if t is None:
                return record(i, w, "error", "ticket unreadable")
            if t["human"]:
                return record(i, w, "skip", f"{ref} is held by the owner (lifecycle:human)")
            if any(comment_text(c) == body for c in t["comments"]):
                return record(i, w, "skip", "already posted")
            low = re.sub(r"^\[[^\]]*\]\s*", "", body).lower()
            if ref == decl.get("epic") and low.startswith("readout") and any(
                is_mine(c) and comment_text(c).lower().startswith(f"{tag()} readout".lower()) and et_date(c["created_at"]) == today()
                for c in t["comments"]
            ):
                return record(i, w, "skip", "one readout per day on the epic")
            ok, msg = write(at(ref), "comment", ref, "-m", body)
            return record(i, w, ("degraded" if op == "rank" and ok else "ok" if ok else "error"),
                          (f"px has no rank verb; posted as a comment: {msg}" if op == "rank" and ok else msg))
        if op in ("move", "close", "cancel"):
            t = get(ref)
            if t is None:
                return record(i, w, "error", "ticket unreadable")
            if t["human"]:
                return record(i, w, "skip", f"{ref} is held by the owner (lifecycle:human)")
            if t["group"] in ("completed", "cancelled"):
                return record(i, w, "skip", f"already {t['lane']}")
            if op == "move":
                if w.get("lane") not in LANES:
                    return record(i, w, "skip", f"lane {w.get('lane')!r} not in {list(LANES)}")
                if t["group"] == "started":
                    return record(i, w, "skip", "In Progress is Krebs' lane: comment instead")
            # Krebs v2: agent:working is the pickup chip's and Krebs' lease. Moving, closing or cancelling under a
            # live turn would end it behind the worker's back (and px strips the label on a close or cancel).
            if t["working"]:
                return record(i, w, "skip", "a live worker holds it (agent:working)")
            verb = ("move", ref, w["lane"], "-m", text) if op == "move" else (op, ref, "-m", text)
            ok, msg = write(at(ref), *verb)
            return record(i, w, "ok" if ok else "error", msg)
        if op == "unhold":
            # The PM answers a parked question itself and clears the hold in one step. Only lifecycle:needs-input
            # (never :human, :blocked or agent:failed), and never over a live `Jarad:` ask: that one is the owner's.
            t = get(ref)
            if t is None:
                return record(i, w, "error", "ticket unreadable")
            if "lifecycle:needs-input" not in t["labels"]:
                return record(i, w, "skip", "no lifecycle:needs-input hold to clear")
            if t["group"] in ("completed", "cancelled"):
                return record(i, w, "skip", f"already {t['lane']}")
            texts = [comment_text(c) for c in t["comments"]]
            asked = any(OWNER_ASK.match(x) for x in texts)
            if asked and not answered_owner_ask(repo, t):
                return record(i, w, "skip", "a live `Jarad:` ask holds it: attributed answer and PM disposition required")
            raw = (w.get("text") or "").strip()
            body = tagged(raw if re.match(r"(decided|approved)\b", raw, re.I) else f"Decided: {raw}")
            ok, msg = write(at(ref), "comment", ref, "-m", body)
            if not ok:
                return record(i, w, "error", msg)
            ok, msg = write(at(ref), "label", "remove", ref, "lifecycle:needs-input")
            return record(i, w, "ok" if ok else "error", msg)
        if op == "link":
            other = w.get("other") or ""
            if not REF.match(other) or other == ref:
                return record(i, w, "skip", "bad or identical `other` ref")
            if not on_board(other):
                return record(i, w, "skip", f"`other` is not on this board ({ident})")
            if epic and epic in (ref, other):
                if w.get("blocks"):
                    return record(i, w, "skip", f"{epic} is the launch epic: it joins members, it never blocks")
                member = other if ref == epic else ref
                ok, msg = write(repo, "epic", "add", epic, member)
                return record(i, w, "ok" if ok else "error", msg)
            ok, msg = write(at(ref), "link", "add", ref, other, *(["--blocks"] if w.get("blocks") is True else []))
            return record(i, w, "ok" if ok else "error", msg)
        # create. px parses its argv with node's strict parseArgs: a positional or a `-d` value that starts
        # with `-` (a markdown bullet) is a parse error, so the title loses leading dashes and every free-text
        # value rides in the `--flag=value` form.
        title = (w.get("title") or "").strip().lstrip("-").strip()[:200]
        if not title:
            return record(i, w, "skip", "create needs a title")
        if creates >= max_creates:
            return record(i, w, "skip", f"at most {max_creates} creates per pass")
        state = w.get("state") or "Backlog"
        pri = (w.get("priority") or "").lower()
        if state not in LANES or (pri and pri not in PRIORITIES):
            return record(i, w, "skip", f"state must be one of {list(LANES)} and priority one of {list(PRIORITIES)}")
        parent = w.get("parent") or ""
        join_epic = bool(epic) and parent == epic
        if parent and not join_epic and not on_board(parent):
            return record(i, {**w, "ref": title[:60]}, "skip", f"parent {parent!r} is not a ticket on this board ({ident})")
        wanted = [l.strip() for l in (w.get("labels") or [])]
        labels = [l for l in wanted if label_ok(l)]
        if polish and POLISH_LABEL not in labels:
            labels.append(POLISH_LABEL)  # every polish create carries the bare-word `polish` label
        key = (w.get("key") or "").strip().lstrip("-").strip() or \
            ("polish:" if polish else "launch:") + hashlib.sha1(title.lower().encode()).hexdigest()[:12]
        source = "polish-pass" if polish else "launch-pass"
        args = ["task", "create", title, "--state", state, "--idempotency-source", source, "--idempotency-key", key]
        if (w.get("description") or "").strip():
            args.append("--description=" + w["description"])
        if labels:
            args += ["-l", ",".join(labels)]
        if pri:
            args += ["--priority", pri]
        if parent and not join_epic:
            args += ["--parent", parent]
        scope = (w.get("scope") or "").strip()
        if scope and scope not in children:
            return record(i, {**w, "ref": title[:60]}, "skip", f"scope {scope!r} is not one of the declared child scopes {sorted(children)}")
        creates += 1
        ok, msg = write(children.get(scope, repo), *args)
        dropped = [l for l in wanted if l and l not in labels]
        record(i, {**w, "ref": title[:60]}, "ok" if ok else "error",
               msg + (f" (labels dropped, not bare words or an open axis: {', '.join(dropped)})" if dropped else ""))
        if ok and polish:
            board_re = re.escape(ident) if ident else "[A-Z][A-Z0-9]*"
            mref = re.search(rf"\b({board_re}-\d+)\b", msg)
            if mref:
                proposed_now.append({"ref": mref.group(1), "title": title, "at": iso(now())})
        if ok and join_epic:
            board_re = re.escape(ident) if ident else "[A-Z][A-Z0-9]*"
            m = re.search(rf"\b({board_re}-\d+)\b", msg)
            if not m:
                return record(i, {"op": "epic", "ref": title[:60]}, "error", f"created, but no ref in px output to join {epic}")
            ok, msg = write(repo, "epic", "add", epic, m.group(1))
            record(i, {"op": "epic", "ref": m.group(1)}, "ok" if ok else "error", msg)

    acquired = False
    archive_failed = False
    lease_lost = False
    try:
        if writes:
            lock.parent.mkdir(parents=True, exist_ok=True)
            if inherited:
                if not renew_lease(lock, owner):
                    print("LEASE HELD: inherited exact owner has no fresh lease; nothing written")
                    return 3
            elif not take_lease(lock, owner):
                print("LEASE HELD: nothing written; plan kept")
                return 3
            else:
                acquired = True
        archive_plan(plan_path, plan_bytes, plan_stat)
        for i, w in enumerate(writes, 1):
            # Legacy mode remains non-atomic; refresh before every constituent subprocess too.
            if not renew_lease(lock, owner):
                entries.append({"op": "lease", "status": "error",
                                "detail": f"lease lost before write {i}: stopped, {len(writes) - i + 1} write(s) not applied"})
                lease_lost = True
                break
            current_i, current_write = i, w if isinstance(w, dict) else {}
            try:
                one(i, w)
            except LeaseLost as e:
                record(i, w if isinstance(w, dict) else {}, "error", str(e))
                lease_lost = True
                break
            except Exception as e:
                record(i, w if isinstance(w, dict) else {}, "error", f"{type(e).__name__}: {e}"[:240])
    except Exception as e:
        archive_failed = True
        entries.append({"op": "archive", "status": "refused", "detail": f"{type(e).__name__}: {e}; nothing applied"})
    finally:
        if acquired:
            lease("release", lock, owner)
    if archive_failed or lease_lost:
        statuses = {w["status"] for w in constituent_writes}
        outcome = ("partial" if "ok" in statuses else "uncertain" if "unknown" in statuses else "refused")
        write_receipt(repo, owner, plan, entries, board_only=False, outcome=outcome,
                      constituent_writes=constituent_writes,
                      atomicity="legacy GET/PATCH: not provider CAS; ok means subprocess exit only")
        return 1

    roadmap = plan.get("roadmap")
    if roadmap not in (None, "") and not isinstance(roadmap, str):
        entries.append({"op": "roadmap", "status": "skip", "detail": "roadmap must be a string; kept the old one"})
        roadmap = ""
    roadmap = (roadmap or "").strip()
    if roadmap:
        lines = roadmap.splitlines()
        if len(lines) > ROADMAP_LINES:
            lines = lines[:ROADMAP_LINES - 1] + [f"(truncated to {ROADMAP_LINES} lines by the driver)"]
        ROADMAP.parent.mkdir(parents=True, exist_ok=True)
        ROADMAP.write_text("\n".join(lines).rstrip() + "\n")
        entries.append({"op": "roadmap", "status": "ok", "detail": str(ROADMAP)})

    dash_ops = plan.get("dashboard")
    if polish:
        # The launch dashboard is launch-only: never rendered or published while polishing.
        if dash_ops:
            entries.append({"op": "dashboard", "ref": "ops", "status": "skip",
                            "detail": "the launch dashboard is launch-only: dashboard ops are refused in polish mode"})
    else:
        try:
            mod = dashboard_module()
            if mod is not None:
                if dash_ops is not None and not isinstance(dash_ops, list):
                    entries.append({"op": "dashboard", "ref": "ops", "status": "refused", "detail": "`dashboard` must be a list of ops"})
                    dash_ops = None
                entries += mod.run_apply(repo, decl, dash_ops or [])
        except Exception as e:  # never fatal to the board writes above
            entries.append({"op": "dashboard", "ref": "apply", "status": "error", "detail": f"{type(e).__name__}: {e}"[:240]})

    if metrics is not None:
        known = {p.get("ref") for p in metrics["proposed"]}
        metrics["proposed"] += [p for p in proposed_now if p["ref"] not in known]
        try:
            refresh_implemented(metrics, ref_dirs(repo, decl)[2])
        except Exception:
            pass  # board unreadable: implemented refreshes on the next pass that reads it
        save_metrics(metrics)
        entries.append({"op": "metrics", "ref": "polish", "status": "ok",
                        "detail": f"QA cycle {metrics['cycles']}: proposed {len(metrics['proposed'])}, implemented {len(metrics['implemented'])} ({METRICS})"})

    statuses = {e["status"] for e in entries}
    outcome = ("partial" if statuses & {"ok", "degraded"} and statuses & {"error", "refused"}
               else "uncertain" if "error" in statuses else "legacy-unverified")
    write_receipt(repo, owner, plan, entries, board_only=False, outcome=outcome,
                  atomicity="legacy GET/PATCH: not provider CAS; ok means subprocess exit only")
    return 0


def check(repo: Path) -> int:
    decl = load_declaration(repo)
    shown = {k: v for k, v in decl.items() if k != "raw"}
    print(json.dumps(shown, indent=2, sort_keys=True))
    return 1 if decl["error"] else 0


def metrics_cmd(repo: Path) -> int:
    decl = load_declaration(repo)
    m = load_metrics(decl)
    counts = {"proposed": len(m["proposed"]), "implemented": len(m["implemented"]), "cycles": m["cycles"]}
    print(json.dumps({**m, "counts": counts}, indent=2))
    return 0


def main(argv: list[str]) -> int:
    # Parse the whole grammar before repo discovery, reads, hooks or any subprocess.
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    args = argv[1:]
    repo_arg = None
    if args and args[0] == "--repo":
        if len(args) < 3 or args[1].startswith("-"):
            parser.error("--repo REPO must precede a mode")
        repo_arg, args = args[1], args[2:]
    if not args or args[0] not in ("--monitor", "--brief", "--apply", "--check", "--metrics"):
        parser.error("one mode required: --monitor, --brief, --apply, --check, --metrics")
    cmd, rest = args[0], args[1:]
    board_only = False
    plan_arg = None
    if cmd == "--apply":
        if rest and not rest[0].startswith("-"):
            plan_arg, rest = rest[0], rest[1:]
        if rest == ["--board-only"] and plan_arg:
            board_only, rest = True, []
    if rest:
        parser.error("unknown/misplaced argument(s); use [--repo REPO] --apply [PLAN] [--board-only]; board-only requires explicit PLAN")
    repo = find_repo(repo_arg)
    if cmd == "--monitor":
        return monitor(repo)
    if cmd == "--brief":
        return brief(repo)
    if cmd == "--check":
        return check(repo)
    if cmd == "--metrics":
        return metrics_cmd(repo)
    return apply(repo, plan_arg, board_only=board_only)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
