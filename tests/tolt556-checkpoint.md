# TOLT-556 checkpoint — incomplete, do not land as a fix

Base: hermes-agent-template `b077d56565be2eefaf9ccd4cfaa34d5a11e1e48b`.
Worktree branch: `fix/tolt-556-answered-approval`. No Plane writes or deployed-script changes.

## Measured reproduction

Run `uv run --with pytest python -m pytest -q tests/test_tolt556_approval_repro.py`.
At base this exits 1: one test fails, one passes. The failing test shows an arbitrary
agent comment saying `no owner approval needed; agent-owned` causes the existing
`unhold` branch to post a comment and remove `lifecycle:needs-input` despite no
owner answer. The passing test shows that the supplied TOLT-541 chronological
request/answer/disposition, with the hold simulated, already passes the old regex:
the PM text contains `agent-owned`. This is not a positive reproduction of a
refusal on those specific comments. Fixtures shorten the request but preserve its
canonical `[px-agent:...] Jarad:` shape and carry the actual disposition text.
The tests use the existing PATH-local fake px and do not touch Plane.

`uv run --with pytest python -m pytest -q tests/test_launch_pass.py::test_apply_unhold_answers_a_parked_question_and_clears_only_needs_input`
exits 0 (one passed). Its `EARS-4` fixture currently accepts an unattributed
`[pm]` retraction with no owner answer; it needs revision in any real fix.

## Attribution blocker

Pilot `src/commands/show.js` emits `actor_kind: agent` when a leading agent stamp
is present, but `actor_kind: null` only means that stamp was not found: it is not
human authentication. `tools/owner-desk/classify.mjs` explicitly warns all Plane
writes historically used the owner's account and author identity alone is not
proof. Therefore a matching operator actor UUID, display name, untagged comment,
or ordinary approval phrase cannot by itself prove an attributable owner grant.
The task explicitly prohibits inventing relaxed attribution. The owner answer in
TOLT-541 was supplied to us as an owner answer but the observed Plane read does
not encode sufficient general-case authorship provenance to establish that fact.

A read-only `flume comment verify-plane TOLT-541 --comment tolt-pm:abffdb4d-ec53-4f38-9894-24e658ed8d3d --json`
exits 1 overall because it requires two distinct employees, but identifies this
particular PM disposition as `native-verified` against the adopted Tolt PM actor.
Flume's employee-access contract requires native IDs, not tags or names. It does
not authenticate the operator's untagged historical message. Which existing
trusted owner provenance/attestation contract can safely distinguish a human
answer from an untagged agent write remains unresolved. Do not turn the provided
example identity into a broad inference.

## Current live state and separate boundaries

A read-only `px --workspace 33god --board eb302959-0eac-48da-8fd5-ae1666bd500f show TOLT-541 --json`
returns In Progress, `agent:working`, no `lifecycle:needs-input`; the triage
requires the actual three setup steps and real-provider verification. Separate
deployment, store-upload and publication restrictions remain. This checkpoint
has not executed, removed, approved, or changed any of that work. The dashboard
reports waiting from labels; it cannot prove a stale hold resolved from text
alone. The ordinary `unhold` path is legacy GET/PATCH, not the guarded
`--board-only` protocol, which explicitly refuses its mutations; neither
concurrency safety nor a live gap-removal proof was established here.

## Next action

Identify or provide the authoritative owner-answer provenance and corresponding
PM disposition contract, then implement and independently review a fail-closed
repair, update obsolete fixtures, and run targeted regressions including human
holds, newer asks/revocations, scoped dispositions, and unrelated restrictions.
Only after candidate acceptance use the supported narrow scripts-only propagation;
no broad backfill or publication is authorized in this wave.
