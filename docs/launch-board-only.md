# Launch writer: board-only boundary (FLUME-112)

**Source-only partial delivery, not recovery readiness.** The no-publication path is
implemented. Every board-only mutation is refused because the inspected Pilot surface
has no provider-enforced conditional mutation seam. No switch, environment variable,
custom executable or fixture capability can enable unguarded recovery. Ordinary apply
is not a fallback: it still renders/publishes and uses legacy GET/PATCH writes.

## Invocation and effects

Strict grammar (flags cannot be abbreviated, duplicated or moved):

```text
python3 <desk>/.scripts/launch-pass.py [--repo REPO] --monitor|--brief|--check
python3 <desk>/.scripts/launch-pass.py [--repo REPO] --apply [PLAN]
python3 <desk>/.scripts/launch-pass.py [--repo REPO] --apply PLAN --board-only
```

Board-only requires an explicit plan. Unknown/misplaced arguments fail before repo
reads, hooks, leases, archives or subprocesses. Unknown top-level plan fields and
nonempty `dashboard`/`roadmap` requests fail before effects; omit both fields. Empty
`dashboard: []` and `roadmap: ""` (or null) are accepted but never visited.

For an active launch declaration, board-only may read the declared board scopes and
write only its own local lease, no-clobber plan archive and receipt. It never loads
`launch-dashboard.py`, calls the renderer/publisher, updates dashboard data/cards,
writes a roadmap, runs `launch-pass.repo-monitor`, or touches product/runtime services.
Empty plans have a skipped receipt and no provider call. All mutation requests end in
refusal or uncertainty, never authorized sending. An unverified child execution cannot
establish that ticket data is unchanged. Non-launch modes remain inert. Receipts contain
private evidence; do not publish them by default.

Exit codes: 0 = skipped/no board mutation; 1 = unreadable plan or receipt IO failure;
2 = usage/incompatible plan; 3 = foreign lease contention (plan kept);
4 = board-only precondition/dependency/archive refusal **or uncertain child outcome**.
A zero exit never proves recovery.
Normal apply retains its historical exit behavior; its `ok` entry means subprocess
exit only, and the overall receipt says legacy-unverified, partial or uncertain.

## Reserved recovery request shape — not an enabled operation

```json
{
  "writes": [{
    "op": "resume",
    "ref": "BOARD-12",
    "reason": "obsolete procedural hold",
    "evidence": "<current approval and replacement proof>",
    "expected": {
      "lane": "In Progress",
      "holds": ["lifecycle:blocked"],
      "revision": "<exact updated_at from current Pilot read>"
    },
    "remove_holds": ["lifecycle:blocked"]
  }]
}
```

`hold` takes one `hold`; `clear-hold` and `resume` take explicit distinct
`remove_holds`. The allowlist is `lifecycle:needs-input`, `lifecycle:blocked`,
`agent:failed`; never human/working, triage, review, assignments or arbitrary labels.
Reason, evidence and exact expected lane/hold-set/revision are mandatory. Unreadable,
incomplete, terminal, archived, human-held, live-worker, stale, foreign board/scope
requests refuse. Reads are fresh per entry; second endpoints are checked too.
`clear-hold` refuses removing the last hold outside Backlog; guarded resume must be
used to expose ready work. Remaining holds refuse resume. This revision conservatively
refuses any relation-bearing resume rather than guessing blocker status; even an
otherwise eligible request is refused. This checkpoint consumes the real PX-35 Board
API where explicit complete native proposal data exists; it does not invent a sender.

## Pilot-owned dependency and future acceptance

Read-only inspection of the original base found ordinary unconditional PATCH in
`pilot/src/providers/plane.js` (`move`, `edit`), read/delta/PATCH in
`src/commands/label.js` and `src/plane.js`, and no public expected-revision guard in
`src/surface.js`. The internal `provider-helper.js` checks content before unconditional
PATCH/comment; this is not a provider transaction and is not a launch-writer API.
No Pilot endpoint or CAS capability has been invented here.

Pilot must own and document a conditional mutation seam covering:

- provider-enforced expected revision, lane, holds, human/working status, scope and
  relation endpoint preconditions at each constituent mutation's commit point;
- comment/state/label deltas preserving triage, unrelated labels and assignments;
- non-replayed operation identity, immediate readback and explicit partial/uncertain
  receipts when the provider result cannot be proven;
- ordering resume to Todo **while the removable hold remains**, verified before
  clearing the exact final hold; failure must preserve a safe held state without
  overwriting a concurrent human/worker change;
- relation/blocker observations and safe conflict behavior, including changes between
  constituent mutations and immediately after the final preflight GET.

A fresh GET, extra readback or advisory lease cannot close the GET/PATCH race.
After Infrastructure supplies an implemented provider protocol (INFR-165's completed
assessment is **not** that implementation), evolve the refusal-only consumer only following
independent specification review, then run stateful copied-CLI success, within-compound
race, partial-failure/retry and provider-commit-point tests. Those success tests cannot
honestly pass today. No source PASS is deployed readiness.

## Real Pilot consumer: bounded local evidence only

The adjacent `launch-pilot-refusal.mjs` calls **the actual**
`openBoard(cfg, NoTransport).protectedPM.capabilities()` / `mutate()` API, not a
reimplementation of its capability engine. It uses the owner's existing injected
Plane-client test seam; even an accidental ordinary Board call throws. It never
resolves credentials, discovers installed configuration or runs the installed CLI.
The private-fixture `LAUNCH_PILOT_SOURCE` selector locates an offline export only,
not an enable flag. No runtime configuration is changed or recommended.

Pilot identity is `b0f9dea8aa78bf0548f239af7f178f383748d722` (PX-35).
Before import, all 70 files under `src/`, `schemas/` and `package.json` are checked:
SHA256 of sorted `path + NUL + file-SHA256 + LF` records must be
`f8d034c127fe615659550e96c4d19345a5bbfa5bdcbec4e7bef1a838410260b2`.
Symlink/multilink exports fail before owner import. The writer nevertheless records
these child failures as **uncertain**: an exit code is not authenticated no-effects
proof. This pins local source identity, not deployment attestation, and is not a defense
against a malicious filesystem owner racing imports.
No Pilot source is copied into the template or changed.

For reviewed **private fixtures only**, optional per-write `protected_proposal` carries
the owner's full launch proposal schema. Hold/resume/comment are representable only
when they match the fresh explicit native ticket ID, board, state, complete labels
and assignments, and a separate opaque native `revision`. Missing arrays do not mean
empty; ordinary `updated_at` is only a stale-plan comparator, never provider CAS.
Actor IDs and eligibility assertions remain unverified proposal data. No native ID,
actor, revision or complete snapshot is derived from a name or plan expectation.
The ordinary Pilot read surface does not supply all that metadata today: incomplete
plans refuse **before spawning the helper**, with zero invocation effects and no invented
owner report. After a helper starts, only its positively validated, identity-pinned
refusal receipt can establish this invocation's no-effects result. Nonzero/empty exits,
signals, timeouts, truncated/invalid output, stderr-only reports or conflicting stderr
remain uncertain (`mutation_attempted: null`, `effects: unknown`) and stop the pass before
the next request. Receipts preserve stdout/stderr (each capped at 65,536 bytes with
truncation flags), exit/signal status and timeout status. Spawn failure alone may refuse
before execution. No diagnostic or retry heuristic enables sending.

Only `launch_hold`, `launch_resume` and `launch_comment` are integrated as refusal
proposals. Other operations have **no safe mapping** here. In particular generic
`clear-hold` is not `launch_final_unhold`; a refused resume cannot supply its required
verified readback/relation revision. No final-unhold, relation or enabled sequence
is synthesized. No preparatory comment, lookup, retry, rollback or fallback is sent.

Receipts retain the exact owner capability report and proposal receipt, including
individually named required/missing capabilities. Runtime guarantees are **unknown**;
Plane's historical image audit reports its separately inspected shared guarantees
**unsupported**, not current runtime support. Effects-none is invocation-only, prior
outcome remains unknown even after an ordinary applied-then-error call or duplicate
CLI invocation. Spoofed supported/applied reports stop the pass as **uncertain unsafe**,
never success; all board mutation requests still refuse and exit nonzero.

`tests/test_launch_pilot_consumer.py` exports the exact owner Git checkpoint read-only,
runs the copied canonical CLI with sanitized HOME/HERMES_HOME/XDG/TMPDIR, traps HTTP
and ordinary transports, and checks granular refusal, incomplete data, schema mismatch,
drift, duplicate/prior uncertainty, source tampering and hostile helper reports.
The five existing retention/board-only/pass/dashboard/heartbeat suites remain required.
A fixture-native revision is test data, not evidence that Plane implements that revision.

### Acceptance remains partial

- CAP-1: **blocked** — safe actual hold/clear/resume requires Infrastructure's provider
  transaction/native-human protocol plus owner readback/reconciliation implementation.
  PX-35 DONE supplies grammar/refusal, INFR-165 DONE supplies read-only assessment;
  neither enables writes or proves recovery.
- CAP-2: source isolation/refusal evidence only — dashboard never imported on this path;
  ordinary publication-authorized behavior remains separate. No deployed-byte proof.
- CAP-3: local leases, retention and truthful owner refusal/uncertainty are exercised;
  applied/partial provider receipts, atomic native races and successful recovery absent.

Independent spec and distinct quality review of the exact frozen commit are still
parent gates. The next consumer pin/scaffold/publication/rollout steps below are
**unapplied**, separately authorized work, not implied by this source PASS.

## Local retention

Fallback lease owners are unique per execution. Lease paths must be the canonical
same desk's `runtime/wip-driver.lock`; an inherited exact owner may instead name a
same-runtime `*.lock` (not `launch-dashboard.lock`) containing a valid, fresh board
lease. External, cross-role, output, symlink, hardlink/inode and flock aliases refuse
**before local effects**, including for empty plans. Fresh ownership is checked without
reacquiring or shortening its TTL. Refresh checks freshness under the lease's local
flock; expired ownership is never resurrected. Every constituent legacy Pilot subprocess
checks/refreshes the lease. The lease still coordinates only cooperating drivers, not
human/Krebs/provider writers.

Plans are regular, single-link JSON inputs with real directory ancestors. In the desk's
runtime use `launch-pass.json`, `plan.json`, `*-plan.json` or `*.plan.json`; arbitrary
runtime outputs are not inputs. A user-selected reviewed JSON file outside repositories
and desks is also accepted. Repository product/source files, other desks, identities,
configuration, dashboard/roadmap/runtime outputs and aliases are refused before effects.
This is a location contract, not an assertion that arbitrary JSON content is safe to consume.

The plan archive is `<stem>.<sha256>.applied.json`, created exclusively from the captured
validated bytes, digest-verified and made read-only; it never hardlinks the mutable input.
**The submitted input is retained**, even on success, because portable compare-and-unlink
cannot safely delete it in the presence of pathname replacement. Identity/content changes
before or at archival refuse the apply and retain both the input and any captured checkpoint.
An identical checkpoint or archived filename refuses replay; changed reviewed content may
reuse the default plan filename. Archive failures release the acquired lease; receipt
filenames use timestamp plus execution entropy and exclusive creation. Receipts record
actor, exact owner/path, source-file SHA256s, submitted evidence/expected preconditions,
fresh observations, no-mutation disposition and release result. The archive is independent
of later writes through input aliases/descriptors, not immutable against its filesystem owner.
Reconcile current provider evidence into a **new reviewed plan** instead of deleting a
checkpoint to retry. Ordinary apply shares the retention helper; it also honors a human hold
on its final read, but this does not close its pre-existing provider commit-point race.

## Unapplied consumer rollout plan

1. Obtain independent spec and distinct quality reviews for the exact canonical
   revision. Keep FLUME-112's existing relation to FLUME-73 (then FLUME-105); do not
   change those tickets' closure gates. Resolve Pilot dependency before recovery readiness.
2. Separately authorize canonical publication/landing and a Flume gitlink update.
   This source slice changes neither Flume's gitlink nor any installed/deployed copy.
   Reconcile other canonical work (including FLUME-111) before choosing the consumer pin.
3. Run Flume's existing FLUME-97/104/33GOD-114 script-scaffold preservation tests
   against that accepted pin in an isolated consumer lane. Verify the installed CLI
   version and actual pinned template before preparing a remediation preview.
   Read-only source inspection confirms `parity/rules.ts:templateFiles` recursively
   enumerates `.scripts/**`; its migrate loop copies every non-excluded managed file,
   so `launch-pilot-refusal.mjs` needs no separate copy allowlist. The observer's
   `org/scaffold.ts` derives all template blobs from the committed gitlink, and
   `scaffold/compare.ts` excludes repo-owned launch includes. These are inspected
   preservation seams, **not** an executed remediation/scaffold acceptance test.
   Do not install/configure a Pilot source selector as part of rollout; a future
   supported protocol and accepted source identity require a new reviewed change.
4. Only with authority for the exact target, preview:
   `flume remediate hermes.pm-scaffold <verified-GIB-repo> --agent green-in-between-pm --scripts-only --dry-run --json`.
   Review the whole script bundle; refuse modified/foreign drift. Preserve
   `launch-pass.repo.md`, `launch-pass.repo-monitor`, authored personas, local includes,
   identity/config/credentials, runtime data, device `.spike`, Play app and approved key.
5. Apply only the separately approved diff; verify deployed bytes by hash, protected
   byte snapshots and repeat-preview no-op. No restart, schedule, publication, hiring,
   credentials/permissions change or product action follows implicitly.
6. After Pilot's accepted guarded seam and deployed-byte proof, the future recovery
   invocation is `python3 <verified-GIB-desk>/.scripts/launch-pass.py --apply <reviewed-plan.json> --board-only`.
   At **this revision** that command is supported only for isolation/refusal, not recovery.
   GIB PM reconciles current POOL evidence before choosing disposition; only Krebs
   dispatches implementation. Do not reuse the superseded separate-package/signing diagnosis.
