"""Copied CLI safety probes. No provider CAS is faked: recovery must refuse.

The stateful shim can simulate changes during reads, delayed human/worker writes,
lease theft/expiry and denied reads. Every non-read command is a rejecting spy.
"""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from test_launch_pass import Repo, ticket


STATEFUL = r'''#!__PY__
import json, os, sys, time
from pathlib import Path
state = Path(os.environ['PX_SHIM_STATE'])
args = sys.argv[1:]
with (state / 'calls.log').open('a') as f:
    f.write(json.dumps(args) + '\n')
if args[:2] not in (['task', 'list'], ['task', 'get'], ['link', 'list']):
    with (state / 'forbidden.log').open('a') as f:
        f.write(json.dumps(args) + '\n')
    sys.exit(97)
board = json.loads((state / 'board.json').read_text())
if args[:2] == ['task', 'list']:
    print(json.dumps({'ok': True, 'board': board['board'], 'issues': [
        {'sequence_id': t['seq'], 'state_group': t['state_group']} for t in board['tickets'] if not t.get('unlisted')]}))
    sys.exit(0)
if args[:2] == ['link', 'list']:
    if os.environ.get('DENY_RELATIONS'):
        print(json.dumps({'ok': False, 'relations': []})); sys.exit(1)
    print(json.dumps({'ok': True, 'relations': json.loads(os.environ.get('RELATIONS', '[]'))})); sys.exit(0)
count_path = state / 'get-count'
count = int(count_path.read_text()) + 1 if count_path.exists() else 1
count_path.write_text(str(count))
(state / 'entered-get').touch()
time.sleep(float(os.environ.get('GET_DELAY', '0')))
board = json.loads((state / 'board.json').read_text())
t = next(t for t in board['tickets'] if f"{board['board']}-{t['seq']}" == args[2])
if count == int(os.environ.get('RACE_AT', '0')):
    t['label_names'].append(os.environ['RACE_LABEL'])
    (state / 'board.json').write_text(json.dumps(board))
if os.environ.get('LEASE_ATTACK'):
    lock = Path(os.environ['ATTACK_LOCK'])
    lease = json.loads(lock.read_text())
    if os.environ['LEASE_ATTACK'] == 'theft': lease['owner'] = 'foreign-driver'
    else: lease['heartbeat_at'] = 0
    lock.write_text(json.dumps(lease))
if os.environ.get('DENY_GET'):
    print(json.dumps({'ok': False, 'ticket': t})); sys.exit(1)
print(json.dumps({'ok': True, 'ticket': t}))
'''


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


def receipts(r):
    return [json.loads(p.read_text()) for p in sorted((r.role / 'runtime' / 'launch-receipts').glob('*.json'))]


def recovery(op='resume', **changes):
    w = {'op': op, 'ref': 'EARS-2', 'reason': 'obsolete procedural hold',
         'evidence': 'fixture: approved replacement receipt',
         'expected': {'lane': 'In Progress', 'holds': ['lifecycle:blocked'],
                      'revision': '2026-11-17T12:00:00+00:00'}}
    if op == 'hold':
        w['hold'] = 'lifecycle:needs-input'
    else:
        w['remove_holds'] = ['lifecycle:blocked']
    return {**w, **changes}


@pytest.fixture
def safe(tmp_path, monkeypatch):
    t = ticket(2, 'In Progress', labels=['lifecycle:triaged', 'lifecycle:blocked', 'bug'])
    t['assignees'] = ['teammate']
    r = Repo(tmp_path, monkeypatch, tickets=[t])
    shimdir = Path(r.env['PATH'].split(os.pathsep)[0])
    (shimdir / 'px').write_text(STATEFUL.replace('__PY__', sys.executable))
    poison = "#!" + sys.executable + "\nimport os, pathlib, sys\npathlib.Path(os.environ['PX_SHIM_STATE'], 'external-effects').touch()\nsys.exit(98)\n"
    for name in ('pilot', 'curl', 'mc', 'flume', 'systemctl', 'docker', 'git', 'node'):
        p = shimdir / name
        p.write_text(poison)
        p.chmod(0o755)
    r.publisher.write_text(poison)
    (r.role / '.scripts' / 'launch-dashboard.py').write_text(
        "from pathlib import Path\nimport os\nPath(os.environ['PX_SHIM_STATE'], 'dashboard-loaded').touch()\nraise RuntimeError('DASHBOARD MUST NOT LOAD')\n")
    monitor = r.role / '.scripts' / 'launch-pass.repo-monitor'
    monitor.write_text(poison)
    monitor.chmod(0o755)
    for name in ('launch-pass.repo.md',):
        (r.role / '.scripts' / name).write_text('repo-owned includes stay byte-identical\n')
    for name in ('SOUL.md', 'AGENTS.md', 'config.yaml', 'identity.json'):
        (r.role / name).write_text('authored/protected\n')
    runtime = r.role / 'runtime'
    runtime.mkdir()
    for name in ('launch-dashboard.json', 'launch-dashboard-cards.json', 'launch-roadmap.md', 'runtime-state.json'):
        (runtime / name).write_text('protected runtime\n')
    product = r.root / 'product'
    product.mkdir()
    (product / 'device.spike').write_text('untouched\n')
    r.env.pop('HERMES_BOARD_LEASE_PATH', None)
    r.env.pop('HERMES_BOARD_LEASE_TTL', None)
    home = tmp_path / 'isolated-home'
    home.mkdir()
    for key in ('HOME', 'HERMES_HOME', 'XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME'):
        r.env[key] = str(home / key.lower())
    for key in list(r.env):
        if any(word in key for word in ('TOKEN', 'SECRET', 'API_KEY', 'PASSWORD', 'CREDENTIAL')):
            r.env.pop(key)
    yield r
    assert not (r.state / 'forbidden.log').exists()
    assert not (r.state / 'dashboard-loaded').exists()
    assert not (r.state / 'external-effects').exists()
    assert not (r.state / 'publish.log').exists()
    assert not any(p.name.endswith('.applied.json') and p.is_dir() for p in (r.role / 'runtime').iterdir())


def run_board(r, writes, **env):
    plan = r.plan({'writes': writes})
    return r.run('--apply', str(plan), '--board-only', **env)


def test_board_only_actual_cli_refuses_without_dashboard_or_product_writes(safe):
    before = snapshot(safe.root)
    out = run_board(safe, [recovery()])
    assert out.returncode == 4, out.stdout + out.stderr
    assert 'pilot_guarded_mutation_unavailable' in out.stdout
    receipt = receipts(safe)[0]
    assert receipt['outcome'] == 'refused' and receipt['lease_released'] is True
    assert receipt['actor'] == 'demo-pm' and len(receipt['source']['launch-pass.py']) == 64
    entry = receipt['results'][0]
    assert entry['mutation_attempted'] is False
    assert entry['observed']['EARS-2']['assignees'] == ['teammate']
    assert entry['observed']['EARS-2']['labels'] == ['lifecycle:triaged', 'lifecycle:blocked', 'bug']
    after = snapshot(safe.root)
    assert all(after[k] == v for k, v in before.items())
    assert all(k.startswith('agents/hermes/pm/runtime/') for k in after.keys() - before.keys())


@pytest.mark.parametrize('op', ['hold', 'clear-hold', 'resume'])
def test_every_recovery_op_is_constrained_not_unguarded(safe, op):
    out = run_board(safe, [recovery(op)])
    assert out.returncode == 4
    assert 'pilot_guarded_mutation_unavailable' in out.stdout or 'use guarded resume' in out.stdout


def test_empty_plan_no_dashboard_no_provider_reads(safe):
    assert run_board(safe, []).returncode == 0
    assert receipts(safe)[0]['outcome'] == 'skipped'
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('extra', [{'dashboard': [{'op': 'publish'}]}, {'roadmap': '# forbidden'},
                                  {'dashboard': {}}, {'dashboard': False}, {'roadmap': []}, {'typo': []}])
def test_incompatible_board_plan_has_zero_effects(safe, extra):
    plan = safe.plan({'writes': [recovery()], **extra})
    before = snapshot(safe.root)
    assert safe.run('--apply', str(plan), '--board-only').returncode == 2
    assert snapshot(safe.root) == before
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('args', [('--apply', '--board-only'), ('--board-only', '--apply', 'p'),
    ('--apply', '--board-only', 'p'), ('--apply', 'p', '--board-only', '--unknown'),
    ('--apply', 'p', 'extra'), ('--monitor', '--board-only'), ('--apply', 'p', '--repo', '.'),
    ('--apply', 'p', '--apply'), ('--apply', 'p', '--board-only', '--board-only'),
    ('--brief', 'p'), ('--check', '--bogus'), ('--repo', '.', '--repo', '.', '--monitor')])
def test_strict_parser_before_any_operation(safe, args):
    before = snapshot(safe.root)
    assert safe.run(*args).returncode == 2
    assert snapshot(safe.root) == before
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('race_at', ['1', '2'])
@pytest.mark.parametrize('label,needle', [('lifecycle:human', 'owner-held'), ('agent:working', 'live worker')])
def test_races_during_read_and_between_entries_fail_closed(safe, label, needle, race_at):
    out = run_board(safe, [recovery('hold'), recovery()], RACE_AT=race_at, RACE_LABEL=label)
    assert out.returncode == 4 and needle in out.stdout
    entries = receipts(safe)[0]['results']
    if race_at == '2':
        assert 'pilot_guarded_mutation_unavailable' in entries[0]['detail']
    else:
        assert needle in entries[0]['detail']
    assert needle in entries[1]['detail']
    assert not any(e['mutation_attempted'] for e in entries)


@pytest.mark.parametrize('attack', ['theft', 'expiry'])
def test_lease_loss_and_expiry_during_reads_stop_before_any_mutation(safe, attack):
    lock = safe.role / 'runtime' / 'wip-driver.lock'
    out = run_board(safe, [recovery(), recovery()], LEASE_ATTACK=attack, ATTACK_LOCK=str(lock))
    assert out.returncode == 4 and 'lease lost/expired' in out.stdout
    assert len(receipts(safe)[0]['results']) <= 3
    if attack == 'theft':
        assert json.loads(lock.read_text())['owner'] == 'foreign-driver'
        assert receipts(safe)[0]['lease_released'] is False
    else:
        assert not lock.exists()


@pytest.mark.parametrize('mutation,needle', [({'state_name': 'Done', 'state_group': 'completed'}, 'terminal'),
    ({'unlisted': True}, 'foreign board/scope'), ({'assignees': None}, 'incomplete'),
    ({'updated_at': ''}, 'incomplete'), ({'label_names': ['lifecycle:blocked', 'agent:failed']}, 'stale')])
def test_invalid_or_foreign_preconditions_refuse(safe, mutation, needle):
    board = json.loads((safe.state / 'board.json').read_text())
    board['tickets'][0].update(mutation)
    (safe.state / 'board.json').write_text(json.dumps(board))
    assert needle in run_board(safe, [recovery()]).stdout


def test_stale_expected_and_remaining_holds_and_blockers(safe):
    w = recovery(expected={'lane': 'In Progress', 'holds': ['lifecycle:blocked'], 'revision': 'stale'})
    assert 'stale expected' in run_board(safe, [w]).stdout
    board = json.loads((safe.state / 'board.json').read_text())
    board['tickets'][0]['label_names'].append('agent:failed')
    (safe.state / 'board.json').write_text(json.dumps(board))
    w = recovery(expected={'lane': 'In Progress', 'holds': ['lifecycle:blocked', 'agent:failed'], 'revision': '2026-11-17T12:00:00+00:00'})
    assert 'remaining holds' in run_board(safe, [w]).stdout
    w['remove_holds'].append('agent:failed')
    assert 'blocker resolution' in run_board(safe, [w], RELATIONS='[{"type":"blocked_by","ref":"EARS-3"}]').stdout


@pytest.mark.parametrize('env', [{'DENY_GET': '1'}, {'DENY_RELATIONS': '1'}])
def test_denied_reads_even_with_payload_fail_closed(safe, env):
    out = run_board(safe, [recovery()], **env)
    assert out.returncode == 4 and 'Pilot read refused' in out.stdout


@pytest.mark.parametrize('changes', [{'reason': ''}, {'evidence': None}, {'expected': {}},
    {'remove_holds': []}, {'remove_holds': ['lifecycle:human']}, {'remove_holds': ['agent:working']},
    {'remove_holds': ['lifecycle:blocked', 'lifecycle:blocked']}, {'unknown': 1},
    {'expected': {'lane': 'Todo', 'holds': [{}], 'revision': 'x'}}])
def test_malformed_recovery_never_reaches_provider(safe, changes):
    assert run_board(safe, [recovery(**changes)]).returncode == 4
    assert not (safe.state / 'calls.log').exists()


def test_archive_collision_retry_preserves_both_checkpoints_and_releases(safe):
    p = safe.plan({'writes': [recovery()]})
    assert safe.run('--apply', str(p), '--board-only').returncode == 4
    archive = next(p.parent.glob('launch-pass.*.applied.json'))
    original = archive.read_bytes()
    safe.plan({'writes': [recovery()]})
    out = safe.run('--apply', str(p), '--board-only')
    assert out.returncode == 4 and 'FileExistsError' in out.stdout
    assert p.exists() and archive.read_bytes() == original
    assert not (p.parent / 'wip-driver.lock').exists()
    assert len(receipts(safe)) == 2
    out = safe.run('--apply', str(archive), '--board-only')
    assert out.returncode == 4 and 'archived plans cannot be replayed' in out.stdout


def test_inherited_exact_owner_path_ttl_preserved(safe):
    lock = safe.role / 'runtime' / 'wrapper.lock'
    lease = safe.role / '.scripts' / 'board-lease.py'
    owner = 'wrapper:exact:turn-123'
    out = subprocess.run([sys.executable, str(lease), 'acquire', str(lock), owner, '--ttl', '900'], capture_output=True)
    assert out.returncode == 0
    p = safe.plan({'writes': [recovery()]})
    out = safe.run('--apply', str(p), '--board-only', HERMES_BOARD_LEASE_OWNER=owner,
                   HERMES_BOARD_LEASE_PATH=str(lock))
    assert out.returncode == 4
    receipt = receipts(safe)[0]
    assert receipt['owner'] == owner and receipt['lease_path'] == str(lock)
    assert receipt['lease_released'] is True
    assert not lock.exists()


def test_missing_or_expired_inherited_owner_is_not_resurrected(safe):
    out = run_board(safe, [recovery()], HERMES_BOARD_LEASE_OWNER='wrapper:missing')
    assert out.returncode == 4 and 'does not hold a fresh lease' in out.stdout
    assert not (safe.role / 'runtime' / 'wip-driver.lock').exists()


def test_same_desk_concurrent_calls_use_unique_owners_and_do_not_share_lease(safe):
    p = safe.plan({'writes': [recovery()]})
    cmd = [sys.executable, str(safe.role / '.scripts' / 'launch-pass.py'), '--apply', str(p), '--board-only']
    proc = subprocess.Popen(cmd, cwd=safe.root, env={**safe.env, 'GET_DELAY': '1'}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 10
        while not (safe.state / 'entered-get').exists() and time.monotonic() < deadline:
            time.sleep(.02)
        assert (safe.state / 'entered-get').exists()
        other = safe.role / 'runtime' / 'other-plan.json'
        other.write_text(json.dumps({'writes': [recovery('hold')]}))
        out = safe.run('--apply', str(other), '--board-only')
        assert out.returncode == 3 and other.exists()
        stdout, stderr = proc.communicate(timeout=15)
        assert proc.returncode == 4, stdout + stderr
        assert safe.run('--apply', str(other), '--board-only').returncode == 4
        owners = [r['owner'] for r in receipts(safe)]
        assert len(owners) == 3 and len(set(owners)) == 3
        assert sum(r['lease_released'] is True for r in receipts(safe)) == 2
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_refused_all_ops_cannot_claim_release_dispatch_or_edit_reserved_labels(safe):
    ops = [{'op': op, 'ref': 'EARS-2', 'text': 'x'} for op in ('claim', 'release', 'dispatch', 'label')]
    ops += [recovery('hold', hold='lifecycle:human'), recovery('hold', hold='agent:working')]
    out = run_board(safe, ops)
    assert out.returncode == 4
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('op', ['comment', 'move', 'close', 'cancel', 'rank', 'link', 'create'])
def test_existing_board_ops_cannot_bypass_conditional_boundary(safe, op):
    w = {'op': op, 'ref': 'EARS-2', 'text': 'evidence', 'lane': 'Todo', 'title': 'safe create', 'rank': 1}
    out = run_board(safe, [w])
    assert out.returncode == 4 and 'pilot_guarded_mutation_unavailable' in out.stdout


def test_recovery_without_board_only_refuses_before_legacy_publication(safe):
    p = safe.plan({'writes': [recovery()]})
    before = snapshot(safe.root)
    out = safe.run('--apply', str(p))
    assert out.returncode == 4 and 'recovery requires' in out.stdout
    assert snapshot(safe.root) == before
    assert not (safe.state / 'calls.log').exists()


def test_link_second_endpoint_fresh_human_guard(safe):
    board = json.loads((safe.state / 'board.json').read_text())
    t = ticket(3, 'Todo', labels=['lifecycle:human'])
    t['assignees'] = []
    board['tickets'].append(t)
    (safe.state / 'board.json').write_text(json.dumps(board))
    out = run_board(safe, [{'op': 'link', 'ref': 'EARS-2', 'other': 'EARS-3'}])
    assert out.returncode == 4 and 'EARS-3: lifecycle:human' in out.stdout
    assert receipts(safe)[0]['results'][0]['observed']['EARS-2']['lane'] == 'In Progress'


def test_low_level_refresh_cannot_resurrect_expired_exact_owner(safe):
    lock = safe.role / 'runtime' / 'expired.lock'
    lock.write_text(json.dumps({'owner': 'exact', 'heartbeat_at': 0, 'ttl': 1}))
    original = lock.read_bytes()
    out = subprocess.run([sys.executable, str(safe.role / '.scripts' / 'board-lease.py'),
                          'refresh', str(lock), 'exact'], capture_output=True, text=True)
    assert out.returncode == 1 and 'NOT FRESH OWNER' in out.stdout
    assert lock.read_bytes() == original


def test_inherited_ttl_is_not_shortened_on_archive_failure(safe):
    lock = safe.role / 'runtime' / 'long.lock'
    lease = safe.role / '.scripts' / 'board-lease.py'
    assert subprocess.run([sys.executable, str(lease), 'acquire', str(lock), 'exact', '--ttl', '900'],
                          capture_output=True).returncode == 0
    original = lease.read_text()
    lease.write_text(original.replace('def release(lockfile: str, owner: str) -> int:',
        "def release(lockfile: str, owner: str) -> int:\n    import pathlib\n    pathlib.Path(lockfile + '.released').write_text(pathlib.Path(lockfile).read_text())"))
    p = safe.plan({'writes': [recovery()]})
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    archive = p.with_name(f'{p.stem}.{digest}.applied.json')
    archive.write_text('retained checkpoint')
    out = safe.run('--apply', str(p), '--board-only', HERMES_BOARD_LEASE_OWNER='exact',
                   HERMES_BOARD_LEASE_PATH=str(lock), HERMES_BOARD_LEASE_TTL='30')
    assert out.returncode == 4 and 'FileExistsError' in out.stdout
    assert json.loads(Path(str(lock) + '.released').read_text())['ttl'] == 900
    assert p.exists() and archive.read_text() == 'retained checkpoint' and not lock.exists()


def test_receipt_io_failure_still_releases_lease(safe):
    receipt_dir = safe.role / 'runtime' / 'launch-receipts'
    receipt_dir.write_text('blocked output')
    out = run_board(safe, [recovery()])
    assert out.returncode == 1 and 'RECEIPT FAILED' in out.stderr
    assert not (safe.role / 'runtime' / 'wip-driver.lock').exists()


def test_changed_plan_during_lease_acquisition_is_retained_not_applied(safe):
    p = safe.plan({'writes': [recovery()]})
    lease = safe.role / '.scripts' / 'board-lease.py'
    text = lease.read_text()
    lease.write_text(text.replace('def acquire(lockfile: str, owner: str, ttl: int | None, steal: bool) -> int:',
        "def acquire(lockfile: str, owner: str, ttl: int | None, steal: bool) -> int:\n    import pathlib\n    pathlib.Path(os.environ['PLAN_RACE_PATH']).write_text('{\"writes\": [], \"note\": \"replacement\"}')"))
    out = safe.run('--apply', str(p), '--board-only', PLAN_RACE_PATH=str(p))
    assert out.returncode == 4 and 'plan changed since validation' in out.stdout
    assert p.exists() and json.loads(p.read_text())['note'] == 'replacement'
    assert not (p.parent / 'wip-driver.lock').exists()
    assert receipts(safe)[0]['archive'] is None
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('body', ['{broken', '[]', '{"writes":{}}'])
def test_unreadable_or_malformed_plan_zero_effects(safe, body):
    p = safe.plan({})
    p.write_text(body)
    before = snapshot(safe.root)
    assert safe.run('--apply', str(p), '--board-only').returncode == 1
    assert snapshot(safe.root) == before
    assert not (safe.state / 'calls.log').exists()
