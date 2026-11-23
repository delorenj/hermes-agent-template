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
refusal, leaving ticket holds, triage, labels and assignments unchanged. Non-launch
modes remain inert. Receipts contain private evidence; do not publish them by default.

Exit codes: 0 = skipped/no board mutation; 1 = unreadable plan or receipt IO failure;
2 = usage/incompatible plan; 3 = foreign lease contention (plan kept);
4 = board-only precondition/dependency/archive refusal. A zero exit never proves recovery.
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
otherwise eligible request is refused by `PilotGuardedAdapter`.

## Pilot-owned dependency and future acceptance

Read-only inspection found ordinary unconditional PATCH in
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
After the owner supplies this seam, replace the refusing Adapter only following
independent specification review, then run stateful copied-CLI success, within-compound
race, partial-failure/retry and provider-commit-point tests. Those success tests cannot
honestly pass today. No source PASS is deployed readiness.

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
