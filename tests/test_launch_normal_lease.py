"""Normal launch apply: real driver/lease subprocesses against a private fake board."""
import json
import subprocess
import sys
import time

import pytest

from test_launch_pass import Repo, ticket, comment


def fixture(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(2, 'Todo')])
    (r.role / '.scripts' / 'launch-dashboard.py').write_text('def run_apply(*args): return []\n')
    return r


def plan(r, name, text):
    runtime = r.role / 'runtime'
    runtime.mkdir(parents=True, exist_ok=True)
    path = r.state.parent / name
    path.write_text(json.dumps({'writes': [{'op': 'comment', 'ref': 'EARS-2', 'text': text}]}))
    return path


def acquire(r, path, owner):
    p = subprocess.run([sys.executable, str(r.role / '.scripts' / 'board-lease.py'), 'acquire', str(path), owner, '--ttl', '900'], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


def receipt(r):
    paths = list((r.role / 'runtime' / 'launch-receipts').glob('*.json'))
    return [json.loads(p.read_text()) for p in paths]


def test_normal_apply_inherits_exact_custom_lease_without_releasing(tmp_path, monkeypatch):
    r = fixture(tmp_path, monkeypatch)
    p = plan(r, 'custom.json', 'custom')
    custom, default = r.role / 'runtime' / 'wrapper.lock', r.role / 'runtime' / 'wip-driver.lock'
    acquire(r, custom, 'wrapper:mine')
    acquire(r, default, 'sibling:default')
    out = r.run('--apply', str(p), HERMES_BOARD_LEASE_OWNER='wrapper:mine', HERMES_BOARD_LEASE_PATH=str(custom))
    assert out.returncode == 0, out.stdout + out.stderr
    assert r.writes() == [['comment', 'EARS-2', '-m', '[pm] custom']]
    assert receipt(r)[0]['results'][0]['status'] == 'ok'
    assert json.loads(custom.read_text())['owner'] == 'wrapper:mine'
    assert json.loads(default.read_text())['owner'] == 'sibling:default'
    assert p.exists()


@pytest.mark.parametrize('mode', ['missing', 'foreign'])
def test_invalid_inherited_lease_retains_plan_and_writes_nothing(tmp_path, monkeypatch, mode):
    r = fixture(tmp_path, monkeypatch)
    p = plan(r, 'invalid.json', 'invalid')
    lock = r.role / 'runtime' / 'wrapper.lock'
    if mode == 'foreign': acquire(r, lock, 'sibling:other')
    out = r.run('--apply', str(p), HERMES_BOARD_LEASE_OWNER='wrapper:mine', HERMES_BOARD_LEASE_PATH=str(lock))
    assert out.returncode != 0
    assert p.exists() and r.writes() == []
    assert not list(p.parent.glob('*.applied.json'))
    if mode == 'foreign': assert json.loads(lock.read_text())['owner'] == 'sibling:other'


def test_normal_overlapping_applies_exclude_contender_then_apply_sequentially(tmp_path, monkeypatch):
    r = fixture(tmp_path, monkeypatch)
    first, second = plan(r, 'first.json', 'first'), plan(r, 'second.json', 'second')
    shim = r.state.parent / 'bin' / 'px'
    shim.write_text(shim.read_text().replace('if args[:2] == ["task", "list"]:',
        'if args[:2] == ["task", "get"] and not os.path.exists(state + "/proceed"):\n    import time\n    open(state + "/entered", "w").close()\n    while not os.path.exists(state + "/proceed"): time.sleep(.01)\nif args[:2] == ["task", "list"]:'))
    cmd = [sys.executable, str(r.role / '.scripts' / 'launch-pass.py'), '--apply']
    child = subprocess.Popen(cmd + [str(first)], cwd=r.root, env=r.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 10
        while not (r.state / 'entered').exists() and time.monotonic() < deadline: time.sleep(.02)
        assert (r.state / 'entered').exists()
        lock = r.role / 'runtime' / 'wip-driver.lock'
        owner = json.loads(lock.read_text())['owner']
        contender = subprocess.run(cmd + [str(second)], cwd=r.root, env=r.env, capture_output=True, text=True, timeout=8)
        assert contender.returncode == 3, contender.stdout + contender.stderr
        assert second.exists() and r.writes() == []
        assert json.loads(lock.read_text())['owner'] == owner
        assert not list(second.parent.glob('second.*.applied.json'))
        (r.state / 'proceed').touch()
        out, err = child.communicate(timeout=30)
        assert child.returncode == 0, out + err
        assert r.run('--apply', str(second)).returncode == 0
        assert r.writes() == [['comment', 'EARS-2', '-m', '[pm] first'], ['comment', 'EARS-2', '-m', '[pm] second']]
        records = receipt(r)
        assert len(records) == 2 and all(x['results'][0]['status'] == 'ok' for x in records)
        assert len({x['owner'] for x in records}) == 2
        assert first.exists() and second.exists()
    finally:
        (r.state / 'proceed').touch()
        if child.poll() is None:
            child.kill(); child.wait()


def test_normal_apply_lease_loss_preserves_plan_and_stops(tmp_path, monkeypatch):
    r = fixture(tmp_path, monkeypatch)
    p = plan(r, 'loss.json', 'never send')
    shim = r.state.parent / 'bin' / 'px'
    shim.write_text(shim.read_text().replace('if args[:2] == ["task", "list"]:',
        'if args[:2] == ["task", "get"]:\n    lock = os.environ["TEST_LOCK"]\n    data = json.load(open(lock)); data["owner"] = "foreign"\n    open(lock, "w").write(json.dumps(data))\nif args[:2] == ["task", "list"]:'))
    lock = r.role / 'runtime' / 'wip-driver.lock'
    out = r.run('--apply', str(p), TEST_LOCK=str(lock))
    assert out.returncode != 0, out.stdout + out.stderr
    assert p.exists() and r.writes() == []
    assert json.loads(lock.read_text())['owner'] == 'foreign'
    assert any('lease lost' in e['detail'].lower() for e in receipt(r)[0]['results'])
    assert receipt(r)[0]['outcome'] == 'refused'


def test_unhold_loss_after_comment_reports_partial_and_retains_checkpoint(tmp_path, monkeypatch):
    r = Repo(tmp_path, monkeypatch, tickets=[ticket(2, 'Todo', labels=['lifecycle:needs-input'],
        comments=[comment('[worker] which colour?', '2026-11-16T10:00:00+00:00')])])
    shim = r.state.parent / 'bin' / 'px'
    shim.write_text(shim.read_text().replace('else:\n    with open(state + "/writes.log", "a") as f:',
        'else:\n    if args[0] == "comment":\n        lock = os.environ["TEST_LOCK"]\n        data = json.load(open(lock)); data["owner"] = "foreign"\n        open(lock, "w").write(json.dumps(data))\n    with open(state + "/writes.log", "a") as f:'))
    p = r.plan({'writes': [{'op': 'unhold', 'ref': 'EARS-2', 'text': 'teal'}]})
    out = r.run('--apply', TEST_LOCK=str(r.role / 'runtime' / 'wip-driver.lock'))
    assert out.returncode == 1, out.stdout + out.stderr
    assert r.writes() == [['comment', 'EARS-2', '-m', '[pm] Decided: teal']]
    assert p.exists()
    checkpoints = list(p.parent.glob(f'{p.stem}.*.applied.json'))
    assert len(checkpoints) == 1 and checkpoints[0].read_bytes() == p.read_bytes()
    result = receipt(r)[0]
    assert result['outcome'] == 'partial'
    assert any(e['op'] == 'unhold' and 'lease lost' in e['detail'].lower() for e in result['results'])
    assert result['constituent_writes'] == [{'i': 1, 'op': 'unhold', 'ref': 'EARS-2',
                                             'command': 'comment', 'status': 'ok'}]


def test_loss_after_unsuccessful_subprocess_reports_uncertain(tmp_path, monkeypatch):
    r = fixture(tmp_path, monkeypatch)
    shim = r.state.parent / 'bin' / 'px'
    shim.write_text(shim.read_text().replace('else:\n    with open(state + "/writes.log", "a") as f:',
        'else:\n    if args[0] == "comment":\n        lock = os.environ["TEST_LOCK"]\n        data = json.load(open(lock)); data["owner"] = "foreign"\n        open(lock, "w").write(json.dumps(data))\n        sys.exit(1)\n    with open(state + "/writes.log", "a") as f:'))
    p = r.plan({'writes': [{'op': 'comment', 'ref': 'EARS-2', 'text': 'first'},
                            {'op': 'comment', 'ref': 'EARS-2', 'text': 'second'}]})
    out = r.run('--apply', TEST_LOCK=str(r.role / 'runtime' / 'wip-driver.lock'))
    assert out.returncode == 1 and p.exists() and r.writes() == []
    result = receipt(r)[0]
    assert result['outcome'] == 'uncertain'
    assert result['constituent_writes'] == [{'i': 1, 'op': 'comment', 'ref': 'EARS-2',
                                             'command': 'comment', 'status': 'unknown'}]
