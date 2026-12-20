"""TOLT-556: observable approval/attribution regression against the launch-pass shim."""
from test_launch_pass import Repo, ticket, comment


def entry(text, when, actor_id, actor_kind=None):
    return {**comment(text, when), "actor_id": actor_id, "actor_kind": actor_kind}


def test_agent_retraction_is_not_owner_approval(tmp_path, monkeypatch):
    comments = [
        entry("[px-agent:claude-code:abc] Jarad: please approve access. Reply yes.", "2026-11-16T10:00:00+00:00", "agent", "agent"),
        entry("[worker] no owner approval needed; agent-owned", "2026-11-16T11:00:00+00:00", "agent", "agent"),
    ]
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(2, "Todo", labels=["lifecycle:needs-input"], comments=comments)])
    r.plan({"writes": [{"op": "unhold", "ref": "EARS-2", "text": "approval handled"}]})
    result = r.run("--apply")
    assert result.returncode == 0
    assert r.writes() == []


def test_recorded_tolt541_disposition_current_baseline(tmp_path, monkeypatch):
    comments = [
        entry("[px-agent:claude-code:da4f4e0b] Jarad: three setup steps for real parent sign-in, one yes covers them. Reply yes, agents do all three or name ones to leave.", "2026-12-18T02:19:59+00:00", "3a91dfbd-e50b-46ed-a89a-91008cb374c9", "agent"),
        entry("You have my permission", "2026-12-20T02:21:37+00:00", "a95d7646-e557-437e-b453-ae82d7f78df7"),
        entry("[pm] Your permission answers all three setup requests: Apple sign-in capability and profiles, Google OAuth clients, and the discovery-owner pepper and audience configuration. These are now agent-owned; no further approval is needed for this setup. I am clearing the authorization hold and accepting the work into Todo; separate deployment, store-upload and publication holds remain in force. Nothing more for you to do on this request.", "2026-12-20T02:48:14+00:00", "14060f31-194c-4bc9-80fa-1afed114e087"),
    ]
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(2, "Todo", labels=["lifecycle:needs-input", "lifecycle:blocked"], comments=comments)])
    r.plan({"writes": [{"op": "unhold", "ref": "EARS-2", "text": "the setup approval was answered"}]})
    result = r.run("--apply")
    assert result.returncode == 0
    assert r.writes() == [["comment", "EARS-2", "-m", "[pm] Decided: the setup approval was answered"], ["label", "remove", "EARS-2", "lifecycle:needs-input"]]
