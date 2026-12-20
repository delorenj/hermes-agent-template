# TOLT-556 checkpoint — independent bounded review passed

## Final review and landing check

Independent SPEC/QUALITY bounded re-review passed exact source candidate `3ed4b60be006db6afe6005bec9e89603470ea94b`; no unresolved blocker within that scope. Reviewer ran the targeted command below with bytecode and pytest cache disabled: exit 0, 45 passed in 17.02s. The reviewer also ran a three-case scope probe (exit 0) and a private entrypoint fixture using the live historical TOLT-541 thread (exit 0); with the later separate access request present, the fixture held without writes. The live ticket read was read-only. This is not proof of live identity resolution or provider setup. Restriction parsing remains heuristic.

Landing worker reran that targeted command with bytecode and pytest cache disabled after `git pull --no-rebase origin main`: exit 0, 45 passed in 17.28s. `git diff --check b077d565..3ed4b60` exited 0. Review applies to the exact candidate, not subsequent substantive edits.

## Re-review of f11e5b2 and bounded follow-up

Independent re-review **failed** `f11e5b2679d20420bcff3a4060ca6a72f43ea872`: a PM disposition explicitly saying one item is not approved and a later owner statement `no longer approve` both improperly removed the simulated needs-input hold. The reviewer evidence is `/home/delorenj/.hermes/profiles/tolt-pm/cache/scratch/tolt556-rereview-f11e5b2.md` and `tolt556_rereview_scope_probe.py`.

At that commit, the newly asserting CLI-entrypoint regression and existing numbered-positive receipt test produced **5 failed, 4 passed** (exit 1):

```
uv run --with pytest python -m pytest -q tests/test_tolt556_approval_repro.py::test_negated_approval_remains_held tests/test_tolt556_approval_repro.py::test_numbered_owner_request_and_receipt
```

The follow-up extends the existing restriction matcher to fail closed on negation and retraction language, including typographic apostrophes, while retaining the existing independent-release exception and positive receipt checks. On the candidate, the targeted command below exits 0 with **45 passed**, including no-write and skip-receipt assertions for the reviewer's two examples, `do not approve`, `haven't approved`, withdrawn approval, and a partial `except` disposition. Positive numbered disposition tests assert an `ok` receipt and only the needs-input removal.

```
uv run --with pytest python -m pytest -q tests/test_tolt556_approval_repro.py tests/test_launch_pass.py::test_apply_unhold_answers_a_parked_question_and_clears_only_needs_input tests/test_launch_dashboard.py::test_an_agent_requirement_records_a_held_ticket_as_agent_work_without_relabelling
```

A subsequent read-only live TOLT-541 check returned `answered_owner_ask False`: an additional PM comment since the earlier probe reports unresolved Apple/Google account access and separate deployment restrictions. This is not a live mutation or a claim that setup was completed. The negative returned by the broader matcher needs independent assessment alongside the live thread; do not treat the earlier positive probe as current.

This is an unreviewed repair candidate. Heuristic parsing, source identity integration, provider atomicity and live authorization remain review limitations. No board write, main landing, deployed propagation, deployment or publication was performed.

## Historical review of 6a89d80

Base `b077d56565be2eefaf9ccd4cfaa34d5a11e1e48b`; branch `fix/tolt-556-answered-approval`. Independent review **failed** candidate `6a89d80379c01f92bc67f025bbd6561225e3492c`. This subsequent commit is an unreviewed repair candidate, not a deployment.

## Red and green evidence

The reviewer's real-entrypoint probe is `/home/delorenj/.hermes/profiles/tolt-pm/cache/scratch/tolt556_review_probe.py`. Its cases were converted into assertions in `tests/test_tolt556_approval_repro.py`. Before this repair:

```
uv run --with pytest python -m pytest -q tests/test_tolt556_approval_repro.py::test_independent_review_entrypoint
# exit 1: 6 failed, 1 passed
```

Failures: another native actor's answer accepted, a partial `only` disposition accepted, description restriction ignored, later `cannot authorize` ignored, an already answered earlier ask blocked the later ask, and ordinary no-ask unhold produced an error receipt after writes. The positive answered-ask path shared the same NameError. The explicit later `on hold` case already passed before this repair.

After the repair:

```
uv run --with pytest python -m pytest -q tests/test_tolt556_approval_repro.py tests/test_launch_pass.py::test_apply_unhold_answers_a_parked_question_and_clears_only_needs_input tests/test_launch_dashboard.py::test_an_agent_requirement_records_a_held_ticket_as_agent_work_without_relabelling
# exit 0: 35 passed
```

Positive numbered-ask and no-ask tests assert the real driver's receipt row is `ok`, not merely exit zero or issued writes. Other cases test unrelated actor, partial disposition, missing resolver, conflicting descriptions and comments, earlier unresolved asks and restrictions, human hold and separate release constraints.

## Implementation and boundaries

For the owner actor the candidate asks Pilot's existing shared-owner credential contract and Plane `users/me` via Pilot's installed modules, with base/workspace/board cross-checked against Flume's PM binding and the project. No identity UUID or display name is hardcoded. Missing or unsupported Pilot launcher/module/identity resolution fails closed. Flume resolves the PM actor separately. The operational attribution is not a cryptographic human-authorship guarantee.

The driver checks each ordered ask/answer/PM-disposition segment; an unresolved previous ask stays held. A numbered or explicitly enumerated multi-item ask requires every extracted item name in the disposition and rejects `only`, `except`, `excluding`, and `other than` in its approval sentence. Description and earlier/later restrictions are checked; the literal historical description wording `so they wait for Jarad` is treated as an answered approval wait, while other restriction wording remains blocking. The local NameError was removed; each mutation renews the lease via the established writer.

A read-only real TOLT-541 probe including its current description and nine comments, using live owner and PM identity resolution, reported both identities resolved, item names Apple/Google/Discovery and `answered_owner_ask True`. No live label was added or removed. Earlier TOLT runtime receipt `agents/hermes/pm/runtime/launch-receipts/20261220T024853Z.json` recorded an unhold skip; its exact causal sequence is not established, and the older baseline accidentally accepted one exact disposition via `agent-owned`.

## Re-review risks

The item extraction and restriction detection remain bounded text heuristics, not a semantic authorization engine. They can fail closed on legitimate wording, or miss a contradiction written in an unrecognized way. Description restrictions lack timestamps: the narrow historical wait exemption cannot prove an unrelated unstated hold does not exist. The resolver uses Pilot internal modules and expects its generated launcher format; compatibility and owner-credential assumptions need independent review. Legacy GET/PATCH unhold is not provider-atomic, and board-only guarded mutation remains unavailable. Simulated receipt/dashboard results do not prove deployment or provider setup.

No board write, deployed script propagation, main landing, TOLT-541 work, store upload, or site/publication action was performed. Separate release restrictions and setup/verification remain in force. Parent must obtain an independent re-review before deciding any landing or narrow scripts-only propagation.
