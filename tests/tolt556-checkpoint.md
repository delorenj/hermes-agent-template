# TOLT-556 candidate checkpoint — independent review required

Base: `b077d56565be2eefaf9ccd4cfaa34d5a11e1e48b`; branch `fix/tolt-556-answered-approval`. This is a source candidate, not a deployment.

## Evidence and reproduction

TOLT runtime receipt `agents/hermes/pm/runtime/launch-receipts/20261220T024853Z.json` records an `unhold` skip after a PM comment. The driver may have held a stale board snapshot within that apply; do not assume it observed the first write. The baseline regex also misses `no further approval`. The scoped positive variant and arbitrary-agent-retraction regressions on base: `uv run --with pytest python -m pytest -q tests/test_tolt556_approval_repro.py` exited 1 with 9 failed, 4 passed (the then-current 13-test version).

An earlier test of the first exact PM disposition passed on base because `agent-owned` accidentally matched the broad retraction rule. It did not validate attribution or prove the real receipt's precise causal sequence.

## Candidate and verification

The canonical launch pass uses Flume's active adopted native PM identity and board/scope receipt, a chronological operationally attributable explicit owner answer, and an attributable scoped PM disposition. This follows Flume's PM role's operational untagged/own-words/date policy, not authenticated-human proof. Unknown identity, human hold, ambiguous multiple asks, later restrictions and mixed answers hold closed. Only the needs-input label is removed; separate blocked/release restrictions persist. The legacy GET/PATCH path is not atomic and the guarded board-only path remains refusal-only.

```
uv run --with pytest python -m pytest -q tests/test_tolt556_approval_repro.py tests/test_launch_pass.py::test_apply_unhold_answers_a_parked_question_and_clears_only_needs_input tests/test_launch_dashboard.py::test_an_agent_requirement_records_a_held_ticket_as_agent_work_without_relabelling
# exit 0: 23 passed
```

A read-only actual TOLT-541 comment probe with the real Flume resolver returned `identity_resolved True`, `answered_owner_ask True`; a fake board using those comments simulated only the comment and needs-input removal. A fake dashboard render verified the waiting gap disappears after simulated label removal while setup remains open. No Plane writes, deployment, publication, or TOLT-541 work occurred. The live ticket was already unheld and being worked; setup and provider verification remain separate.

## Review limits

Scope and restriction text matching is heuristic: it can falsely reject valid statements or fail to recognize an unstated restriction or a misleading disposition. Request adversarial independent review of ambiguous scopes, later restrictions and partial dispositions before landing. The code cannot prove another unstated reason for the shared needs-input label does not exist. A simulated result is not a deployed or provider-verification proof. No main landing or script propagation was performed; narrow scripts-only propagation is a separate follow-up after independent review.
