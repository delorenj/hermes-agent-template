# Architecture

## Tracked role and local runtime split

```
┌──────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│   gh:delorenj/hermes-agent-template       ← Copier template (this repo)  │
│   ─────────────────────────────────       used once per role            │
│                                                                          │
│        copier copy ... ./agents/hermes/<role>                           │
│                                                                          │
└──────────────────────────────────────────────────────────────────────────┘
                                │
                                ▼
                  ┌────────────────────────────────┐
                  │  your-project/                  │
                  │   agents/hermes/<role>/         │  ← in YOUR project git
                  │     ├── role.yaml               │
                  │     ├── SOUL.md                 │
                  │     ├── hermes (launcher)       │
                  │     ├── .scripts/               │
                  │     └── runtime/                        │ ← ignored owned state
                  │          ├── config.yaml                │
                  │          ├── memories/                  │
                  │          ├── sessions/                  │
                  │          └── .env                       │
                  └─────────────────────────────────────────┘
```

## Why tracked role and local state are separate

The **template** is the contract / the bootstrap recipe — it doesn't change
when an agent learns something. The ignored **runtime directory** is the
agent's accumulating local state — it changes every conversation. Separating
them means:

- The template repo is small, stable, easy to update fleet-wide
- Project commits cannot accidentally publish runtime credentials or sessions
- Each agent uses a real named HERMES_HOME under `~/.hermes/profiles/`; Flume
  links the profile's owned state back to runtime and renders its config from
  the fleet base plus a per-profile delta
- Provisioning can refresh tracked launchers and scaffolds without overwriting
  existing local state

A third file ties the fleet together: `~/.hermes/fleet.env`.
It is the single source-of-truth pointer for the shared Hermes executable/repo
that every generated launcher uses.

The template never rewrites the named profile. `.scripts/20-runtime-repo.sh`
delegates that topology to `flume remediate hermes.runtime-singleton` (dry-run
audit, then idempotent apply). This prevents a stale local bootstrap from
replacing a real named profile with the legacy profile-to-runtime symlink.

The named profile's `config.yaml` is generated —
`deep_merge(~/.hermes/config.yaml, <profile>/config.delta.yaml)` — so every line
in it is either fleet truth or an override someone had to justify in the delta.
A project-specific `terminal.cwd` is neither, so provisioning never writes one.
The manual wrapper and the credential launcher instead export
`TERMINAL_CWD` as a process-local value resolved from the role's Git root.

## Per-agent gateway route and secret references

`role.yaml` may set `model.name`, `provider`, `base_url`, `api_mode`, and
`key_env`. The manual credential launcher (`.scripts/credential-launch.sh`) translates only those
non-secret values into explicit `hermes gateway run` flags; the host gateway serving the
profile reads the same values from the profile config. Session `/model`
and channel overrides still take precedence. `key_env` is a variable name,
never a key value.

There is no per-agent systemd unit, so no per-agent `LoadCredentialEncrypted`
model credential is rendered any more. Chat-channel credentials are stored in
DeLoSecrets and resolved natively by Hermes from the named profile's
`secrets.onepassword.env` mapping. Raw chat tokens are forbidden in every
dotenv file, including ignored `runtime/.env`.

## Durability boundary

Ignored local state is not automatically durable. The operator must configure
an encrypted filesystem backup or snapshot for each exact runtime path. A
project clone restores only tracked role files and the empty scaffold.
Hindsight retains only memories/events explicitly written to its bank, while a
secret manager retains only credentials explicitly stored there; neither is a
complete runtime backup. See [Operations](operations.md#back-up-and-restore-an-agent).

## One host gateway, no per-agent unit

The fleet runs ONE multiplexed gateway per host (`gateway.multiplex_profiles`): on Linux
`hermes-gateway.service` (`hermes gateway run`, `HERMES_HOME=~/.hermes`), on macOS the
LaunchAgent `ai.hermes.gateway`. It serves every profile under `~/.hermes/profiles`, so an
agent owns no gateway unit and `70-systemd.sh` never writes, enables or starts one on either
OS. What it does instead, on Linux:

1. Retires leftovers of older templates: the per-profile Bloodbank consumer, the heartbeat
   timer/service and `hermes-<agent>-gateway.service` (disable, delete the file and its
   drop-in, `daemon-reload`). A per-agent gateway unit whose process IS the live host gateway
   (or cannot be proven not to be) is disabled and deleted but never stopped, because stopping
   it kills every profile's gateway; the step warns loudly and tells the operator to hand the
   gateway over with `hermes-gateway-restart --reason "..."`.
2. When `service_state.gateway` should be `active` (a verified channel credential): installs
   `hermes-gateway.service` through the hermes CLI only if it is missing, starts it only if it
   is installed but down with nobody holding the host, never restarts a running one, then asks
   the host to rescan `profiles/` through its control socket
   (`gateway/host_attach.py` `request_serve_profile`) and records `service_state.gateway active`
   once the profile is shown served. A gateway that cannot be shown serving it is recorded
   `error`; with no credential it is `deferred`.

Why: a second `gateway run` for a profile the host already serves refuses ("already serves
profile ..."), and one that happens to start first becomes the host owner. On 2026-11-02 hiring
`tolt-pm` enabled a per-agent unit that took over as host gateway for ~45 profiles while the
canonical `hermes-gateway.service` restart-looped (~975 restarts).

## Board-reconciliation cadence

There is no per-agent heartbeat timer. One used to run `.scripts/heartbeat.sh`
about once a minute on every agent; it was retired on 2026-09-17 because the
reconciliation pass behind it is gated on `role.yaml`'s `reconcile.enabled`,
true in exactly one repo fleet-wide, so ~20,000 ticks a day fell through to a
no-op. `70-systemd.sh` now removes any heartbeat unit it finds, and an agent has
no systemd unit of its own at all (see below). The three jobs the timer appeared
to do are owned elsewhere:

- **liveness** — the host gateway unit's `Restart=always` (`hermes-gateway.service`)
- **scheduling** — Candybar, the single clock, which fires `krebs tick`; krebs
  dispatches over `bloodbank.cmd.agent.invocation.start`
- **persistence** — krebs (lifecycle v2): a failed turn is marked
  `agent:failed`, a hold label that takes the ticket out of the flow (no slot,
  no redispatch) instead of ticking forever

`.scripts/heartbeat.sh` still renders into every role and is still the
board-reconciliation sentinel's entrypoint — invoked on demand (or by a
Candybar `exec` runner, see the README) rather than on a timer. Its own cooldown/lock logic still decides whether a full, LLM-backed
reconciliation pass is worth running; see [the sentinel
docs](sentinel/README.md).

### Mode pass (PM modes: develop / launch / polish)

The mode runs on the repo's one PM, not on a director desk (launch-director,
paired-launch-director and em roles are retired, 2026-11-18). The mode is repo
data: the committed `<repo>/.launch.yaml` (`mode: develop|launch|polish|live`;
absent, unreadable or unknown means `develop`, and `steady` is a legacy alias
that reads as `develop`). Agents never edit the file. `develop` is the quiet
default (no pass); `launch` races a finish line; `polish` is around-the-clock
exploratory QA of the user experience — anything, however small, that can be
improved or fixed gets a ticket; `live` is the product in production (no pass).
`active` is `launch` or `polish`.

The role ships `.scripts/launch-pass.py` with one contract per active mode
(`launch-pass.prompt.md`, `polish-pass.prompt.md`), an
interval-driver pass (`--monitor` gate, `--brief`, `--apply plan.json`: the only
board writer, under the board-driver lease, with an op allowlist, a write cap and
receipts in `runtime/launch-receipts/`, plus `--check` and `--metrics`). Candybar
`<repo>-pm-launch-pass` is its
only clock, firing a Hermes job pinned `--scheduler external` whose wrappers
(`launch-monitor.sh`, `launch-brief.sh`) are real files in the profile's
`scripts/`. The wrappers, the Hermes job and the Candybar entry are shared by
both active modes — they drive "the active mode" and are never renamed.
`flume launch status|enable|disable` wires it; in develop or live mode the
monitor prints one fixed line and a fire costs 0 tokens.

Polish reuses the launch machinery with these deltas: the monitor adds a
`qa-slot` line (the UTC minute floored to `POLISH_SLOT_MINUTES`, default 15) so
every fire wakes the agent. Under Hermes the driver paces it: when the base cadence
would overrun the job's cron admission limits (`policy_from_config`: token cap
and run cap over a rolling day, priced at the job's recent completed runs), the
slot widens in whole base slots, is held in `runtime/qa-pace.json`, and the
monitor prints only `launch-mode`, `declaration` and `qa-slot <ts> paced`, so
nothing else wakes the agent inside the slot. The brief keeps the full snapshot,
and a `polish-metrics proposed=N implemented=M
cycles=K` line fed by the ledger `runtime/polish-metrics.json` — the single
source for the status line: proposed = improvements proposed, implemented =
proposed refs now in the completed state group (refreshed whenever a pass reads
the board), cycles = QA cycles (each apply is one, even with zero writes); a new
`declared:` archives the old ledger to `polish-metrics.<declared>.json`. Polish
creates carry `[area:kind] ...` words inside the title (never a colon label),
the bare-word `polish` label, idempotency source `polish-pass` and key
`polish:<hash>`; they land in Backlog and each cycle tops Todo up to
`todo_depth` (default 2 x `wip`, and `wip` defaults to 4 lanes while
polishing). Caps are 8 creates / 20 writes (`LAUNCH_PASS_MAX` still overrides
the write cap). The launch dashboard stays launch-only: a polish plan's
`dashboard` ops are refused with a receipt note.

A monorepo parent may list child directories in `scopes:` of `.launch.yaml`; the pass then lists those scopes too and runs each write from the directory that owns the ref (a `create` may name a declared `scope`). Behavior is
`flume/roles/pm.md`, "## Launch mode" / "## Polish mode"; operations are
`agent-fleet-operations`, "Launch mode".

Sensitive state — `.env`, `auth.json`, OAuth tokens — never enters project Git.
It lives only in ignored local storage unless the operator separately places a
credential in the secret manager or includes the runtime in an encrypted
filesystem backup.

## One bot per agent (Telegram)

Each agent gets its own BotFather bot and runs its own gateway daemon.
The BotFather token is an invocation-only provisioning input: shared
`fleet.env` may carry the non-secret allow-list policy but is never allowed to
supply `TELEGRAM_BOT_TOKEN`. Provisioning verifies `getMe`, rejects a token or
bot identity already owned anywhere in the local fleet, atomically writes the
credential in DeLoSecrets, maps only its `op://` reference into the named profile,
and records safe identity metadata in `role.yaml` and the registry. Hermes'
scoped runtime lock remains a second line of defense against duplicate pollers.

A token the operator already stored in DeLoSecrets is adopted by reference
instead of pasted: run `.scripts/30-telegram.sh` with
`TELEGRAM_BOT_TOKEN_REF=op://DeLoSecrets/<item-uuid>/<field>` (the operator's
id is always allowed; `TELEGRAM_ALLOWED_USERS` adds others). The token is read through
`store-onepassword-secret.py --read-reference` into an unexported variable,
verified with `getMe` and the same fleet ownership scan, and the profile maps
the operator's own reference -- no second vault item is staged. Passing both
`TELEGRAM_BOT_TOKEN` and `TELEGRAM_BOT_TOKEN_REF` is refused.

## Named agents (posts vs. people)

A role directory describes a **post**: `agent_id` and `profile` (`33god-pm`)
are the routing key for units, the registry row, Bloodbank `target_agent_id`
and the named profile directory. Most posts are held by an unnamed agent whose
identity memory lives in the post-derived compatibility bank `agent-<profile>`.

A **named agent** is a person-like identity that holds a post. It declares
itself in `role.yaml`:

```yaml
display_name: "Grolf"
identity:
  name: grolf               # who the agent is; never a post id
  write_bank: agent-grolf   # always agent-<name>
  recall_banks:             # read-only history it may recall explicitly
    - agent-grolf
    - agent-33god-pm
```

- `lib/role-identity.py` validates the block: a lower-case name that is not the
  post id (a name equal to the post would pin the agent to `agent-<post>`, the
  bank the next unnamed holder of that post inherits), `write_bank` exactly
  `agent-<name>`, and recall banks that are valid ids and never the shared
  fallback `custom`/`hermes`.
- `10-hermes-profile.sh` pins `<profile>/hindsight/config.json` to
  `write_bank`. It reads role.yaml first (it runs before step 80) and only
  falls back to a registry declaration for rows named before role.yaml carried
  the block.
- `80-registry.sh` projects the block into `agents.<agent_id>.identity` and
  `agents.<agent_id>.hindsight.{write_bank,recall_banks}`; a role that drops
  the block drops the projection too.
- Flume's composer addresses the agent by `display_name`, names the personal
  bank in the SOUL's memory table and lists the recall banks.

The post id never changes when an agent is named, so Bloodbank
routing, gitlinks and the profile directory are untouched. A named agent that
moves to another post takes its `identity:` block (and chat bot) to the new
role.yaml; its personal bank does not move.

## One app and bot per Slack-enabled agent

Slack is opt-in and remains deferred for newly provisioned agents unless the
operator explicitly enables it or supplies both required tokens. An enabled
agent owns one dedicated `xapp-` Socket Mode token and one dedicated `xoxb-`
bot token; provisioning rejects token reuse and a verified bot identity already
owned by another registry entry.

The bot token is verified through Slack's read-only `auth.test` endpoint.
Credentials live only in DeLoSecrets; the named profile contains `op://`
references under `secrets.onepassword.env`. The shared `~/.hermes/.env`,
`fleet.env`, ignored `runtime/.env`, `role.yaml`, and fleet registry never
contain Slack tokens. The non-secret allowed-user policy may be inherited from
fleet config.

## One Plane project per agent

A Plane "project" is the natural unit of work isolation. Mixing agents into a
shared project would conflate decisions and break filters. 1:1 also makes
archive-on-retire clean.

## Bloodbank wiring

Bloodbank command ingress is owned by one fleet-shared official Hermes gateway,
not by a consumer in every runtime. Each registry entry advertises:

```yaml
bloodbank:
  enabled: true        # default on; absent also means enabled; false quarantines
  gateway_scope: fleet
  target_agent_id: <agent-id>
```

The shared gateway subscribes once, resolves `data.target_agent_id` through the
fleet registry, and routes the turn into that Hermes profile. The host's
`gateway.platforms.bloodbank.enabled` stays `true`; the profile renderer pins
that transport flag to `false` in every named desk, including
`fleet-bloodbank-gateway`. This disables duplicate transport ownership, not
registry routing eligibility or `platform_toolsets.bloodbank`. Messaging
adapters and the Bloodbank lane all run inside `hermes-gateway.service`;
there is no per-profile NATS process, systemd consumer unit, or filesystem
inbox bridge.

No key means enabled. New roles render `bloodbank.enabled: true`, and an
ABSENT `bloodbank.enabled` in `role.yaml` or in the registry row also means
enabled: `80-registry.sh` projects it as `true`, flume's parity rules read it as
`true`, and the fleet gateway routes it. Only an explicit YAML `false`
quarantines an agent; provisioning preserves that explicit value. A present
value that is not a strict YAML boolean (`yes`, `"true"`, `1`) is invalid:
`80-registry.sh` refuses it without touching the registry and the gateway
treats the row as disabled and logs an ERROR. (Until 2026-09-22 an absent key
read as `false`; an accidental re-provision that dropped the key silently
disabled 33god-pm's grooming, which is why the default flipped.)

Each agent emits CloudEvents 1.0 envelopes with `actor.agent_id`,
`producer = hermes-agent:<id>`, `source = hermes://agent/<id>`. The naming
contract is owned by Bloodbank (`~/code/33GOD/bloodbank/docs/event-naming.md`).
Repo and agent identifiers belong in envelope data, actor, or source fields,
never in type or subject tokens.

The gateway uses the canonical lifecycle already defined by those schemas:

- `bloodbank.agent.invocation.queued`: the gateway durably claimed the command,
  before it waits for a slot. Carries the same `invocation_id` as the later
  facts, plus `issuer`, `command_service` and the command's `context`. Every
  `queued` closes with exactly one terminal invocation event. A command refused
  before any turn started closes with `bloodbank.agent.invocation.failed`
  (`error_code: rejected_pre_start`) and no `conversation.turn.*` facts.
- `bloodbank.conversation.turn.started`
- `bloodbank.agent.invocation.started` (the real start, after any wait for a slot)
- one terminal invocation event: `bloodbank.agent.invocation.completed` or
  `bloodbank.agent.invocation.failed`
- `bloodbank.conversation.turn.completed`

The type carries no version token. Schema revision is tracked out of band, in
`dataschema` / `schemaref`; a breaking payload change earns a new action or
entity, never a `v<n>` segment in the type or the subject.

There are no separate `received` or `accepted` lifecycle events (`queued` is the
claim fact). A JetStream
command is acknowledged only after Hermes processing completion and terminal
event publication.
