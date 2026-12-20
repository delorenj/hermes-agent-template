"""Answered-approval regression through the real launch driver and a fake board."""
import json
import sys

import pytest

from test_launch_pass import Repo, ticket, comment


ASK = "[px-agent:claude-code:run] Jarad: three setup steps for real parent sign-in: Apple capability, Google OAuth and discovery configuration. Reply yes, agents do all three."
ANSWER = "You have my permission"
DISPOSITION = "[pm] Your permission answers all three setup requests: Apple, Google and discovery configuration. These are now agent-owned; no further approval is needed for this setup. I am clearing the authorization hold. Separate deployment, store-upload and publication holds remain in force."
LATER_DISPOSITION = "[pm] Approved: Jarad's reply grants the three requested Apple, Google and discovery sign-in setup steps. The existing PM authorization record makes this agent-owned work; no owner approval is needed. Clear only the answered authorization hold. Verify setup within existing deployment, store-upload and publication restrictions."


def entry(text, when, actor_id, actor_kind=None):
    return {**comment(text, f"2026-12-20T0{when}:00:00+00:00"), "actor_id": actor_id, "actor_kind": actor_kind}


def setup(tmp_path, monkeypatch, comments, labels=("lifecycle:needs-input",)):
    t = ticket(2, "Todo", labels=["repo:fixture", *labels], comments=comments)
    t.update(project="board-fixture")
    r = Repo(tmp_path, monkeypatch, tickets=[t], project={"ticket_provider": {"identifier": "EARS", "board_id": "board-fixture", "workspace": "fixture"}})
    (r.role / "role.yaml").write_text('agent_id: "demo-pm"\nboard_scope: ["repo:fixture"]\nticket_provider:\n  board_id: "board-fixture"\n  workspace: "fixture"\n')
    with (r.state.parent / "bin" / "px").open("a") as px:
        px.write("\n# launcher /fixture/pilot/bin/pilot.js\n")
    node = r.state.parent / "bin" / "node"
    node.write_text(f'#!{sys.executable}\nimport json\nprint(json.dumps({{"id": "owner", "workspace": "fixture", "board": "board-fixture"}}))\n')
    node.chmod(0o755)
    identity = {"ok": True, "employee": "demo-pm", "identity": {"status": "active", "bindings": {"plane": {"principal": "pm-native", "native_actor_id": "pm-native", "attribution_mode": "native", "instance": "https://plane.example/fixture"}}}, "credentials": {"plane": {"verified": True, "evidence": "provider", "boards": ["EARS"]}}}
    f = r.state.parent / "bin" / "flume"
    f.write_text(f'#!{sys.executable}\nimport json\nprint(json.dumps({identity!r}))\n')
    f.chmod(0o755)
    r.plan({"writes": [{"op": "unhold", "ref": "EARS-2", "text": "the setup approval was answered"}]})
    return r


def comments(disposition=DISPOSITION):
    return [entry(ASK, 1, "agent", "agent"), entry(ANSWER, 2, "owner"), entry(disposition, 3, "pm-native")]


def test_latest_attributed_disposition_handles_answer(tmp_path, monkeypatch):
    # The existing NOTHING_NEEDED pattern does not match "no further approval".
    r = setup(tmp_path, monkeypatch, comments("[pm] Your permission answers all three setup requests: Apple, Google and discovery. No further approval is needed for this setup. Separate deployment, store-upload and publication holds remain in force."))
    result = r.run("--apply")
    assert result.returncode == 0
    assert r.writes() == [["comment", "EARS-2", "-m", "[pm] Decided: the setup approval was answered"], ["label", "remove", "EARS-2", "lifecycle:needs-input"]]


@pytest.mark.parametrize("disposition", [DISPOSITION, LATER_DISPOSITION])
def test_real_record_dispositions_clear_only_authorization(tmp_path, monkeypatch, disposition):
    r = setup(tmp_path, monkeypatch, comments(disposition), labels=("lifecycle:needs-input", "lifecycle:blocked"))
    assert r.run("--apply").returncode == 0
    assert [w for w in r.writes() if w[0] == "label"] == [["label", "remove", "EARS-2", "lifecycle:needs-input"]]


def test_dashboard_owner_gap_after_simulated_label_removal(tmp_path, monkeypatch):
    from test_launch_dashboard import full_data, publish_item, render
    r = setup(tmp_path, monkeypatch, comments())
    board_path = r.state / "board.json"
    board = json.loads(board_path.read_text())
    board["tickets"][0]["label_names"].append("launch-critical")
    board_path.write_text(json.dumps(board))
    data = full_data()
    data["items"] = [publish_item(refs=[], recommend="Release when ready.")]
    _, held = render(r, data, tmp_path)
    assert any(g["kind"] == "waiting" and g["id"] == "EARS-2" for g in held["gaps"])
    r.run("--apply")
    assert [w for w in r.writes() if w[0] == "label"] == [["label", "remove", "EARS-2", "lifecycle:needs-input"]]
    board["tickets"][0]["label_names"].remove("lifecycle:needs-input")
    board_path.write_text(json.dumps(board))
    # Fresh render avoids a stale board-card cache; setup remains an open agent ticket.
    cache = r.role / "runtime" / "launch-dashboard-cards.json"
    cache.unlink(missing_ok=True)
    _, cleared = render(r, data, tmp_path)
    assert not any(g["kind"] == "waiting" and g["id"] == "EARS-2" for g in cleared["gaps"])
    assert any(t["ref"] == "EARS-2" for t in cleared["agent_work"])


def test_recorded_thread_with_later_pm_record(tmp_path, monkeypatch):
    cs = comments() + [
        entry("[pm] Accept the authorized real-provider sign-in setup as launch-critical work. Required setup read-backs and real-provider verification remain outstanding. Preserve all separate deployment and publication restrictions.", 4, "pm-native"),
        entry(LATER_DISPOSITION, 5, "pm-native"),
    ]
    r = setup(tmp_path, monkeypatch, cs)
    assert r.run("--apply").returncode == 0
    assert [w for w in r.writes() if w[0] == "label"] == [["label", "remove", "EARS-2", "lifecycle:needs-input"]]


@pytest.mark.parametrize("text,location", [
    ("[pm] Your permission answers all three setup requests: Apple and Google approved, discovery is not approved.", "disposition"),
    ("I no longer approve Google OAuth.", "later"),
    ("I do not approve Google OAuth.", "later"),
    ("I haven't approved Google OAuth.", "later"),
    ("I haven’t approved Google OAuth.", "later"),
    ("I never approved Google OAuth.", "later"),
    ("I rescinded my permission for Google OAuth.", "later"),
    ("Google OAuth approval is withdrawn.", "later"),
    ("[pm] Your permission answers all three setup requests: Apple, Google and discovery, except discovery.", "disposition"),
    ("[pm] Your permission answers all three setup requests: Apple, Google and discovery, but discovery hasn't been approved.", "disposition"),
])
def test_negated_approval_remains_held(tmp_path, monkeypatch, text, location):
    cs = comments()
    if location == "disposition":
        cs[2]["text"] = text
    else:
        cs.append(entry(text, 4, "owner"))
    r = setup(tmp_path, monkeypatch, cs)
    assert r.run("--apply").returncode == 0
    assert r.writes() == []
    receipt = json.loads(next((r.role / "runtime" / "launch-receipts").glob("*.json")).read_text())
    assert receipt["results"][0]["status"] == "skip"


@pytest.mark.parametrize("disposition", [DISPOSITION, LATER_DISPOSITION])
def test_numbered_owner_request_and_receipt(tmp_path, monkeypatch, disposition):
    cs = comments(disposition)
    cs[0]["text"] = "[px-agent:run] [worker] Jarad: three setup steps: 1. Apple Developer: configure app. 2. Google Cloud: configure OAuth. 3. Discovery server: configure pepper. Reply yes."
    r = setup(tmp_path, monkeypatch, cs)
    assert r.run("--apply").returncode == 0
    receipt = json.loads(next((r.role / "runtime" / "launch-receipts").glob("*.json")).read_text())
    assert receipt["results"][0]["status"] == "ok"
    assert [w for w in r.writes() if w[0] == "label"] == [["label", "remove", "EARS-2", "lifecycle:needs-input"]]


def test_owner_resolver_unavailable_holds(tmp_path, monkeypatch):
    r = setup(tmp_path, monkeypatch, comments())
    (r.state.parent / "bin" / "node").unlink()
    assert r.run("--apply").returncode == 0
    assert r.writes() == []


@pytest.mark.parametrize("case", ["partial_all", "other_actor", "description_hold", "later_restriction", "later_cannot_authorize", "earlier_restriction", "incomplete_prior_ask", "two_answered", "baseline_unhold"])
def test_independent_review_entrypoint(tmp_path, monkeypatch, case):
    cs = comments()
    if case == "partial_all": cs[2]["text"] = "[pm] Your permission answers all three setup requests: Apple and Google setup only."
    if case == "other_actor": cs[1]["actor_id"] = "unrelated-native-user"
    if case == "later_restriction": cs.append(entry("Please keep discovery configuration on hold.", 4, "owner"))
    if case == "later_cannot_authorize": cs.append(entry("Actually, I cannot authorize Google OAuth until security review.", 4, "owner"))
    if case == "earlier_restriction": cs.insert(0, entry("Do not proceed with Google OAuth until security review.", 0, "owner"))
    if case == "incomplete_prior_ask": cs.insert(0, entry("[agent] Jarad: approve Apple setup?", 0, "agent", "agent"))
    if case == "baseline_unhold": cs = [entry("[worker] Which colour?", 1, "agent", "agent")]
    if case == "two_answered": cs = [entry("[agent] Jarad: approve Apple setup?", 1, "agent", "agent"), entry(ANSWER, 2, "owner"), entry("[pm] Your permission approves the Apple setup.", 3, "pm-native"), entry(ASK, 4, "agent", "agent"), entry(ANSWER, 5, "owner"), entry(DISPOSITION, 6, "pm-native")]
    r = setup(tmp_path, monkeypatch, cs)
    if case == "description_hold":
        path = r.state / "board.json"
        board = json.loads(path.read_text())
        board["tickets"][0]["description_text"] = "Owner hold: do not proceed with Google OAuth until I approve the security review."
        path.write_text(json.dumps(board))
    result = r.run("--apply")
    assert result.returncode == 0
    receipt = json.loads(next((r.role / "runtime" / "launch-receipts").glob("*.json")).read_text())
    if case in ("two_answered", "baseline_unhold"):
        assert [w for w in r.writes() if w[0] == "label"] == [["label", "remove", "EARS-2", "lifecycle:needs-input"]]
        assert receipt["results"][0]["status"] == "ok", receipt
    else:
        assert r.writes() == []
        assert receipt["results"][0]["status"] == "skip"


@pytest.mark.parametrize("case", ["agent_retraction", "no_answer", "agent_answer", "tagged_answer", "old_answer", "name_only_pm", "unrelated_disposition", "new_ask", "revoked", "human", "remaining_input", "mixed_answer", "wrong_scope", "wrong_board", "partial_disposition", "hold_in_disposition"])
def test_unverified_or_superseded_approval_stays_held(tmp_path, monkeypatch, case):
    cs = comments()
    labels = ("lifecycle:needs-input",)
    if case == "agent_retraction": cs = [cs[0], entry("[worker] no owner approval needed; agent-owned", 3, "agent", "agent")]
    if case == "no_answer": cs.pop(1)
    if case == "agent_answer": cs[1]["actor_kind"] = "agent"
    if case == "tagged_answer": cs[1]["text"] = "[worker] You have my permission"
    if case == "old_answer": cs[1]["created_at"] = "2026-11-28T02:00:00+00:00"
    if case == "name_only_pm": cs[2]["actor_id"] = "not-pm"; cs[2]["actor_name"] = "Tolt PM"
    if case == "unrelated_disposition": cs[2]["text"] = "[pm] unrelated build is agent-owned; no owner approval needed"
    if case == "new_ask": cs.append(entry("[worker] Jarad: approve the deployment too?", 4, "agent", "agent"))
    if case == "revoked": cs.append(entry("I withdraw my permission; hold this setup.", 4, "owner"))
    if case == "human": labels += ("lifecycle:human",)
    if case == "remaining_input": cs[2]["text"] += " You must approve deployment separately."
    if case == "mixed_answer": cs[1]["text"] = "I approve the setup but not the deployment."
    if case == "partial_disposition": cs[2]["text"] = "[pm] Your permission answers the Apple and Google setup requests."
    if case == "hold_in_disposition": cs[2]["text"] += " Hold discovery setup within existing deployment restrictions."
    r = setup(tmp_path, monkeypatch, cs, labels)
    if case in ("wrong_scope", "wrong_board"):
        path = r.state / "board.json"
        board = json.loads(path.read_text())
        if case == "wrong_scope": board["tickets"][0]["label_names"].append("repo:other")
        else: board["tickets"][0]["project"] = "another-board"
        path.write_text(json.dumps(board))
    assert r.run("--apply").returncode == 0
    assert r.writes() == []
