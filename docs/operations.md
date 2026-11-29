# Operations

Running the hermes fleet day-to-day: provisioning, starting, stopping, retiring,
debugging.

## Provision a new agent

`flume hire <title>` is the normal path — it drives the Copier invocation below
after resolving the host config, the template, and the target repo. Drive Copier
directly when you want one step, one role, and no wrapper:

```bash
cd /path/to/the/project-repo            # MUST be inside a git repo
copier copy gh:delorenj/hermes-agent-template ./agents/hermes/<role> \
  --data target_repo=<repo-name>        # REQUIRED — must match the parent repo name
  --data role=<role>                    # pm | dev | review | ops | qa | ci | ...
  --data agent_purpose="<one-liner>"
  --data soul_tone=direct               # direct | playful | formal | terse
  --trust
```

`target_repo` MUST be supplied explicitly. The template no longer derives it
from `dst_path` (path-based regex was unreliable across relative vs absolute
invocations).

### What runs

| Step | What happens | Skippable via |
| --- | --- | --- |
| 00 banner | Print identity | n/a |
| 01 config | Seed `~/.config/hermes-agent-template/config.toml` from the shipped example if absent (see [Configuration](#configuration)) | n/a |
| 05 fleet env | Ensure `~/.hermes/fleet.env` exists (shared Hermes binary/repo/registry source-of-truth), populated from `config.toml` | n/a |
| 10 hermes profile | Create a clean named profile without cloning credentials; seed an empty `config.delta.yaml`; project the owning project's declared skills through Skillex `profile sync` (requires its `.agents/skills.json`); reject legacy raw channel credentials for approval-gated migration | n/a |
| 20 local runtime | Populate missing files from role-local `.runtime-scaffold/` into ignored `./runtime/`, then audit/apply `flume remediate hermes.runtime-singleton`; the named profile remains a real directory | `SKIP_RUNTIME_REPO=1` |
| 30 telegram | Verify an invocation-supplied, profile-dedicated BotFather token; reject fleet reuse; store it in DeLoSecrets and map only an `op://` reference | `SKIP_TELEGRAM=1` |
| 31 slack | Deferred by default; verify a dedicated app+bot pair with `auth.test`, store both in DeLoSecrets, and map references only | `SKIP_SLACK=1` |
| 40 plane | Create Plane project in 33god workspace (1:1 with agent), patch identifier into role.yaml | `SKIP_PLANE=1` |
| 60 bloodbank | Compatibility checkpoint for fleet-shared routing; installs no files, dependencies, or services | `SKIP_BLOODBANK=1` remains a no-op |
| 70 systemd | Install the profile gateway user unit, and remove the retired heartbeat unit if an older install left one | `SKIP_SYSTEMD=1` |
| 80 registry | Append entry to ~/.hermes/agents-registry.yaml | n/a |
| 99 summary | Print summary | n/a |

Every step is idempotent — re-running the entire provisioning is safe. Each
step writes a `.done-NN-*` marker; delete that marker to force a re-run.
PM reconciliation defaults on. A deliberate opt-out sets both
`reconcile.enabled: false` and `reconcile.explicit_opt_out: true`; step 70
preserves that choice on every rerun while legacy default-off manifests migrate
to the operational default.

## Configuration

Environment-specific defaults are NOT hardcoded — they live in
`~/.config/hermes-agent-template/config.toml` (override the path with
`$HERMES_TEMPLATE_CONFIG`). Step `01 config` seeds it from the shipped
`config.example.toml` on first run. Every provisioning script and the generated
`hermes` launcher read it.

Resolution precedence for each value: **explicit env var → `~/.hermes/fleet.env`
→ `config.toml` → built-in fallback**. To retarget the whole template for a
different machine/user, edit this one file:

```toml
[fleet]
hermes_bin = "/path/to/hermes-agent/.hermes/bin/hermes"
hermes_repo = "/path/to/hermes-agent"
hermes_git_url = "https://github.com/delorenj/hermes-agent.git"
hermes_git_ref = "main"
hermes_git_sha = ""   # recorded from the install HEAD by fleet-sync
oauth_file = "~/.hermes/auth.json"
codex_home = "~/.codex"
vox_plugin_name = "vox"
vox_plugin_dir = "~/code/voxxy/plugins/tts/vox"
vox_voice = "carlin"
vox_url = "https://vox.delo.sh"
onepassword_vault = "DeLoSecrets"
onepassword_item_prefix = "hermes-agent"

[plane]
base = "https://plane.example.com"
workspace = "your-workspace"
```

`role.yaml` stores compatibility metadata for older generated roles, but the
current local-runtime provisioner does not use it for storage. Plane workspace
defaults are still filled from `config.toml`.

## Reconcile profile skills

PM desks are Skillex-only. Declare selections in the global and owning
project's `.agents/skills.json`, then preview and apply (Skillex 0.1.3+,
Node.js 24+):

```bash
skillex profile sync example-pm --project /path/to/project --skillex-only --dry-run
skillex profile sync example-pm --project /path/to/project --skillex-only
```

An explicit project is required. The profile receives the global/project union.
A strict desk carries `.skillex-only` and `.no-bundled-skills` in its profile
root and `skills.external_dirs: []` in its `config.delta.yaml`; strict sync
refuses (exit 3, `E_PROFILE_SKILLEX_ONLY`) any `skills/` entry Skillex does not
own other than Hermes bookkeeping (`.usage.json`, `.curator_state`,
`.curator_suppressed`, `.sync_state`, `.curator_backups/`), and any non-empty
external discovery root. Preview writes nothing. Receipt state is under
`$XDG_STATE_HOME/skillex/profiles/v2` (default `~/.local/state/skillex/profiles/v2`),
outside project Git state.

A desk with local skills or a whole `skills/` symlink is converted only by the
preservation-first cutover, which quarantines displaced content under
`~/.hermes/.skill-quarantine/<profile>/<stamp>/` with a journal:

```bash
python3 ~/code/skillex/scripts/hermes-skillex-cutover.py --profile example-pm \
  --project /path/to/project --registry-root ~/code/skillex \
  --renderer ~/code/33GOD/hermes-agent-template/scripts/hermes-profile-config.py
# review the preview, then rerun with --apply
```

Do not delete content to make provisioning pass. The old template
`canonical_skills_dir` and `symlinked_runtime_skills` settings no longer drive
skill writes.

## Fleet source-of-truth

`~/.hermes/fleet.env` is the single shared pointer every generated launcher reads:

- `HERMES_FLEET_BIN` (the exact Hermes executable all agents use)
- `HERMES_FLEET_REPO` (the upstream/fork checkout you keep on the edge)
- `HERMES_FLEET_REGISTRY_FILE` (defaults to `~/.hermes/agents-registry.yaml`)
- `HERMES_FLEET_OAUTH_FILE` (shared Hermes provider OAuth store)
- `HERMES_FLEET_CODEX_HOME` (shared Codex CLI/app-server auth/config home)

If you `git pull`/sync the repo at `HERMES_FLEET_REPO` and rebuild/update that
same binary path, every wrapper benefits immediately with no per-agent edits.
Every generated wrapper and systemd entrypoint also resolves the containing
project and exports `TERMINAL_CWD` for that process. Do not set `terminal.cwd`
through `hermes config`: named-profile config is shared across the fleet.
For Codex auth, run `hermes auth add openai-codex` through any generated agent
launcher once; all agents using the same fleet env read the same Hermes OAuth
store afterward.

The runtime source is the `delorenj/hermes-agent` fork, publication ref `main`, installed ONCE at
`~/.hermes/hermes-agent` and shared by the gateway, `~/.local/bin/hermes` and every wrapper.
`install-local.sh` clones it there when missing, runs the checked-out installer, and refuses an existing
checkout with no `delorenj/hermes-agent` remote. It never writes upstream `main`. Drift guard:
`scripts/hermes-single-install-check.py`.

To retrofit older provisioned agents onto this model, run:

```bash
cd /home/delorenj/code/33GOD/hermes-agent-template
./scripts/backfill-fleet-sot.sh
```

Then audit legacy consumers before relying on the fleet-shared Bloodbank
gateway:

```bash
./scripts/fleet-sync.sh
./scripts/fleet-sync.sh --apply
```

Any active, enabled, installed, or registry-declared
`hermes-<agent>-consumer.service` is unhealthy drift. Apply mode disables and
stops it, proves the unit is explicitly `inactive` and `disabled`, then removes
the unit, reloads user systemd, and removes the legacy registry metadata. A
user-manager/query error, failed disable, or ambiguous post-disable state fails
closed and preserves both the unit file and registry metadata. The same cleanup
runs in step 70 before its done marker is honored.

Fleet registry and chat identity changes share `${registry_file}.lock`. `flock`
owns the lock in the kernel (an on-disk lock file surviving a crash is safe),
while atomic replace prevents partial YAML. Registry and lock files are mode
`0600`; symlink targets are refused. Registry and profile-local credential
replacements also sync the containing directory where the platform supports it.
Unexpected directory-sync errors are reported as failures without marking the
step complete, so rerunning the idempotent provisioning step is safe.

## Fleet A2A ingress

One gateway process serves every desk, and the A2A platform mounts each profile on ONE listener
(`:9900`, each desk at `/p/<profile>/`; Hermes fork commits `f421dc027a` and `07e5bbfc85`, upstream
PR NousResearch/hermes-agent#160330). Hermes only widens the bind past loopback when a bearer token is
configured, and remote callers also need an allow-list or allow-all, so the fleet sets three variables
for every desk:

| variable | value | why |
| --- | --- | --- |
| `A2A_BEARER_TOKEN` | the item's `bearer_token` field | any token turns remote exposure on; callers send `Authorization: Bearer` |
| `A2A_HOST` | `0.0.0.0` | all interfaces (hostname routing, tailnet), not loopback |
| `A2A_ALLOW_ALL_USERS` | `true` | single operator: any caller holding the token is trusted |

They live in the DeLoSecrets item `Hermes A2A Gateway` (DeLoSecrets, `bo3wkjm35jhewyzmxpv6pd6ygu`) and reach
each desk as `secrets.onepassword.env` references, the path every other fleet credential takes. A
multiplexed profile never reads the process environment, and a third of the desks keep a private `.env`,
so neither a systemd `Environment=` line nor a shared `~/.hermes/.env` edit would reach them.
`hermes-profile-config.py` pins the three references into every generated config (`pin_a2a_ingress`,
`RENDER_PIN_PATHS`), so a new hire, a delta or `fleet-sync` cannot drop them; a desk that sets
`platforms.a2a.enabled: false` is left alone. The launch profile's config is the base itself and is
never rendered, so the same three references are also in `~/.hermes/config.yaml`. No `A2A_PUBLIC_URL`:
agent cards are built from the request's `Host`, so every hostname that reaches the box advertises itself.
Rotate by editing the item's `bearer_token` field, then one `hermes-gateway-restart`.

## Start the daemon for an agent

An agent has no systemd unit of its own: the one host gateway,
`hermes-gateway.service`, serves every profile. There is no heartbeat timer and no
timer of any kind: Candybar owns recurring schedules (it fires Bloodbank
commands and Hermes invocations), and liveness is the host gateway's own
`Restart=always`. To run reconciliation on a cadence, register a Candybar
`exec` runner (see the README's "Running reconciliation on a cadence"); never
add a `.timer`.

```bash
AGENT=bloodbank-pm

# The host gateway serves nothing for this agent until a messaging platform is wired.
# After running .scripts/30-telegram.sh or .scripts/31-slack.sh, re-run the step: it
# installs hermes-gateway.service only if missing (never restarts it), asks the host to
# rescan profiles/, and records service_state.gateway=active once the profile is served.
./agents/hermes/<role>/.scripts/70-systemd.sh

# Never `systemctl --user start|enable hermes-${AGENT}-gateway.service`: a per-agent unit
# fights the host gateway (or becomes it). To restart the host gateway use
# hermes-gateway-restart --reason "<why>".
```

## Talk to an agent

| Channel | How |
| --- | --- |
| Telegram | DM `@<repo>_<role>_bot` (once Telegram is wired) |
| Slack | DM or mention the verified per-agent Slack bot (once Slack is wired) |
| Local CLI | `./agents/hermes/<role>/hermes chat "..."` |
| Bloodbank | Publish to `bloodbank.cmd.agent.invocation.start` with `data.target_agent_id = <agent_id>` |

## Inspect fleet state

```bash
python3 - <<'EOF'
import yaml, pathlib
agents = yaml.safe_load(pathlib.Path.home().joinpath('.hermes/agents-registry.yaml').read_text())['agents']
for k, v in agents.items():
    print(f"{k:25s}  @{v['telegram']['bot_username']:30s}  plane={v['plane']['identifier']}  runtime=gh:{v['runtime_repo']}")
EOF

# Service status (gateways only — the fleet installs no hermes timers)
systemctl --user list-units --state=active 'hermes-*'

# Bloodbank routing identity consumed by the fleet-shared gateway
python3 -c "import yaml,pathlib; print(yaml.safe_load(pathlib.Path.home().joinpath('.hermes/agents-registry.yaml').read_text())['agents']['<agent-id>']['bloodbank'])"
```

No key means enabled: a resolvable target is routable unless
`bloodbank.enabled` is explicitly `false`. An absent key in `role.yaml` is
projected into the registry as `true` by `.scripts/80-registry.sh`, and the
fleet gateway treats an absent registry key as enabled too. To quarantine an
agent, set the strict boolean `enabled: false` under `bloodbank:` in the role's
`role.yaml` and rerun `.scripts/80-registry.sh`; set it back to `true` (or
delete the line) to re-enable. A non-boolean value (`yes`, `"true"`) is refused
by `80-registry.sh` and treated as disabled by the gateway, which logs an
ERROR naming `agents.<id>.bloodbank.enabled`.

## Deferred manual steps (one-time per agent)

### Telegram bot

1. Open Telegram, message `@BotFather`
2. `/newbot`, display name `<Repo> <ROLE>`, username `<repo>_<role>_bot`
3. Copy the HTTP API token
4. `/setjoingroups Disable`, `/setprivacy Disable`
5. Re-run the wire-up step:
   ```bash
   cd <project>/agents/hermes/<role>
   TELEGRAM_BOT_TOKEN='<bot-id>:<secret>' \
     SKIP_TELEGRAM=0 ./.scripts/30-telegram.sh
   ./.scripts/70-systemd.sh
   ```

The operator is always on the bot's allow-list: `30-telegram.sh` appends
`[telegram] operator_user_ids` from config.toml (built-in fallback: the fleet
creator's id) to whatever `TELEGRAM_ALLOWED_USERS` it resolves from the
invocation, `fleet.env` or `~/.hermes/.env`. Pass `TELEGRAM_ALLOWED_USERS` only
to allow additional users.

The token is captured before shared fleet configuration is loaded, verified
through Telegram `getMe`, checked against local token and bot-identity owners,
and stored directly in the configured DeLoSecrets vault. Only its `op://`
reference is mapped into `secrets.onepassword.env` in the named profile delta;
no dotenv file may contain `TELEGRAM_BOT_TOKEN`. The manifest and registry
store only verified bot identity metadata. `TELEGRAM_ALLOWED_USERS` is
non-secret and may be shared.

### Slack app and bot (opt-in)

Slack remains deferred unless `ENABLE_SLACK=1` (also accepts
`WIRE_SLACK=1`) is set or both credentials are supplied. Each enabled agent
must have its own Slack app-level Socket Mode token and bot token; neither may
be reused by another profile.

```bash
cd <project>/agents/hermes/<role>
ENABLE_SLACK=1 \
  SLACK_BOT_TOKEN='xoxb-...' \
  SLACK_APP_TOKEN='xapp-...' \
  SLACK_ALLOWED_USERS='U01ABC2DEF3' \
  ./.scripts/31-slack.sh
./.scripts/70-systemd.sh
```

The step calls Slack's read-only `auth.test` endpoint for the bot token, checks
the local fleet for token or bot-identity reuse, and records only the verified
workspace/bot identity in `role.yaml` and the fleet registry. Tokens are stored
in DeLoSecrets and only their `op://` references are mapped into the named
profile. They must never be placed in `runtime/.env`, `~/.hermes/.env`, or
`~/.hermes/fleet.env`.

`SLACK_ALLOWED_USERS` is non-secret and may instead be set in `fleet.env` as a
shared policy. An empty allow-list is safe but denies all inbound Slack users.

## Back up and restore an agent

The template does **not** ship automatic backup for the ignored
`agents/hermes/<role>/runtime/` directory. A project clone recreates the
tracked role and its empty scaffold, not accumulated local state. Configure an
encrypted filesystem backup or snapshot that includes the exact runtime path
before treating the agent as recoverable.

For a manual transfer, create a private archive, copy it to operator-managed
encrypted storage, and verify both the checksum and readable member list:

```bash
PROJECT=/absolute/path/to/project
ROLE=pm
BACKUP_DIR="$HOME/.local/state/hermes-runtime-backups"
mkdir -p -m 0700 "$BACKUP_DIR"
BACKUP="$BACKUP_DIR/$(basename "$PROJECT")-${ROLE}-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
tar -C "$PROJECT" -czf "$BACKUP" "agents/hermes/${ROLE}/runtime"
chmod 0600 "$BACKUP"
sha256sum "$BACKUP" > "${BACKUP}.sha256"
sha256sum -c "${BACKUP}.sha256"
tar -tzf "$BACKUP" >/dev/null
```

That archive may contain credentials and private conversations. It is not an
off-host backup until it has been copied to encrypted storage controlled by the
operator and independently verified there.

Recovery sources are intentionally distinct:

- The verified filesystem backup is the only complete source for local config,
  sessions, databases, skills, and other runtime files.
- Hindsight can restore only memories/events that were previously written to
  its remote bank. It is not a backup of the runtime directory.
- The secret manager can restore only credentials deliberately stored there;
  it does not contain memories, sessions, or local configuration by default.
- Re-running provisioning restores the scaffold and service definitions, not
  learned state.

Restore the project and provision the role first. With its services stopped,
extract the verified archive at the project root, run
`flume remediate hermes.runtime-singleton /absolute/path/to/project`, and confirm
the named profile is a real directory before enabling the services.

### Encrypted model credentials (retired with the per-agent unit)

Older templates could render `LoadCredentialEncrypted=model_api_key:...` into the per-agent
gateway unit from `~/.config/hermes-agent/credentials/<agent>-model-api-key.cred`. An agent
no longer has a unit, so `70-systemd.sh` renders no credential line and ignores any such
`.cred` file. Provider keys reach the host gateway through its own unit and the profile's
`secrets.onepassword.env` mapping (an `op://` reference, never a value). Never print, decrypt
to disk, or commit a credential.

## Retire an agent (preserves runtime by default)

Retirement stops external behavior and detaches the profile while preserving
the role directory and every runtime byte. Do not use a profile command whose
deletion behavior is unknown.

```bash
PROJECT=/absolute/path/to/project
ROLE=pm
AGENT=bloodbank-pm
RUNTIME="$PROJECT/agents/hermes/$ROLE/runtime"
PROFILE="$HOME/.hermes/profiles/$AGENT"

# The agent has no unit of its own, so there is nothing to stop. Never stop
# hermes-gateway.service: it serves every other profile. The host gateway drops
# the profile on its next rescan once the profile is parked or removed. (A
# leftover hermes-${AGENT}-gateway.service from an older install is retired by
# re-running ./.scripts/70-systemd.sh.)

# The profile is a real directory. Do not unlink or recursively delete it;
# no reviewed archive/retire tool for it exists yet.
test -d "$PROFILE"
test ! -L "$PROFILE"

# Archive the Plane project and retire Telegram/Slack identities through their
# administrative UIs, then remove the org-chart row. `flume offboard` is
# deliberately narrow: it removes that one record, reports the role directory,
# profile and units it did not touch, and is a dry run until --apply.
flume offboard "$AGENT"
flume offboard "$AGENT" --apply

# The runtime directory remains in place.
test -d "$RUNTIME"
```

### Runtime retention after retirement

Profile and service retirement always preserves the local runtime. This
release intentionally provides no automated runtime purge, and this operations
guide supplies no deletion recipe.

Any purge is a separate future operator-retention process. It requires a
separately reviewed, path-safe tool that canonicalizes both the repository root
and role path, refuses ambiguous or linked targets, and verifies that the
backup archive contains the expected runtime members before it can remove any
data. Until such a tool is reviewed and shipped, preserve the runtime.

Removing the tracked role scaffold is a different project change and is not
part of profile or service retirement.

## Troubleshooting

### Gateway service fails immediately
- Check the profile's `config.delta.yaml` maps a `TELEGRAM_BOT_TOKEN` `op://`
  reference under `secrets.onepassword.env`, and that `op` can read it. No
  dotenv file carries the token.
- `journalctl --user -u hermes-gateway.service` (the one host gateway; there is no per-agent unit)
- If "all configured messaging platforms failed to connect" — Telegram step wasn't run yet. Run `.scripts/30-telegram.sh` first.

### Bloodbank command not reaching an agent
- Confirm the fleet registry entry has `bloodbank.gateway_scope: fleet`
- Confirm its `bloodbank.target_agent_id` exactly matches the command's
  `data.target_agent_id`
- Inspect the fleet-shared Bloodbank gateway; there is intentionally no
  `hermes-<agent>-consumer.service` or runtime inbox to repair

### Runtime changes are not appearing in Hindsight or backups

Nothing synchronizes a pure-local runtime, and the retired heartbeat timer
never did either. Do not add a timer or cron job to do it; a recurring sync is
a Candybar manifest.
- Verify the configured filesystem backup includes the exact runtime path and
  successfully restore-test its latest snapshot.
- Query Hindsight separately for the agent bank; only events already written
  there are recoverable from Hindsight.
- Check the secret manager separately for the profile credentials you chose to
  store there.

### Profile dir contains nested `profiles/profiles/...`
- That was a `--clone-all` bug; current provisioning creates a clean profile without cloning. Preserve
  the profile and runtime, inspect the unexpected nesting, and move only the
  confirmed redundant entries to a quarantine directory for review.

### `hermes` launcher complains about HERMES_BIN
- Check the launcher script: `./agents/hermes/<role>/hermes` falls back to the shared install at `$HOME/.hermes/hermes-agent/.hermes/bin/hermes` (after `$HERMES_BIN`, `fleet.env`, and config.toml). Override with `HERMES_BIN=/path/to/hermes ./agents/hermes/pm/hermes status`.

### Bare `hermes` in a repo is the global Hermes; the PM is `hermes-pm`
- The PM launcher `agents/hermes/pm/hermes` is never on PATH (Story 7.1 AC4, 2026-11-19). mise used to
  put `agents/hermes/pm` on PATH, which made bare `hermes` mean "this repo's PM" inside PM repos and their
  children and forced the PM's `HERMES_HOME` onto every `hermes -p <profile>` call made there.
- Talk to a repo's PM with `hermes-pm <args>` (`bin/hermes-pm`, symlinked into `~/.local/bin`): it walks up
  from the cwd to the nearest `agents/hermes/pm/hermes` and execs it. `hermes-pm --pm-launcher` prints the
  launcher without running it. The explicit path `./agents/hermes/pm/hermes` still works.
- `pj audit` flags a carried `agents/hermes/pm` `_.path` entry; `pj migrate mise.config-root` removes it.
