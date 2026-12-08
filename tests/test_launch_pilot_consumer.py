"""Real copied CLI -> frozen Pilot Board API; fixture-only, never a sender."""
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from test_launch_board_only import safe, recovery, receipts, run_board, snapshot  # noqa: F401
from test_launch_pass import SCRIPTS

PILOT_COMMIT = 'b0f9dea8aa78bf0548f239af7f178f383748d722'
PILOT_OWNER = Path('/home/delorenj/code/33GOD/pilot/.worktrees/px35-launch-guard-local')
NODE = shutil.which('node')
assert NODE is not None, 'real Node >=22 is required for the owner API tests'


@pytest.fixture(scope='session')
def pilot_export(tmp_path_factory):
    # No installed CLI, working-tree bytes or owner modifications are used.
    root = tmp_path_factory.mktemp('pilot-owner-export')
    raw = subprocess.check_output(['git', '-C', str(PILOT_OWNER), 'archive', PILOT_COMMIT])
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        archive.extractall(root, filter='data')
    return root


@pytest.fixture
def consumer(safe, pilot_export):
    r = safe
    scripts = r.role / '.scripts'
    shutil.copyfile(SCRIPTS / 'launch-pilot-refusal.mjs', scripts / 'launch-pilot-refusal.mjs')
    shim = Path(r.env['PATH'].split(os.pathsep)[0]) / 'node'
    shim.unlink()
    shim.symlink_to(NODE)
    trap = r.state / 'no-http.mjs'
    trap.write_text("""import http from 'node:http'; import https from 'node:https';
import net from 'node:net'; import tls from 'node:tls'; import fs from 'node:fs';
function deny() { fs.appendFileSync(process.env.PX_SHIM_STATE + '/transport-trap', 'attempt\\n'); throw Error('NO TRANSPORT'); }
globalThis.fetch = deny;
for (const mod of [http, https]) { mod.request = deny; mod.get = deny; }
net.connect = deny; net.createConnection = deny; tls.connect = deny;
""")
    r.env['NODE_OPTIONS'] = '--import=' + str(trap)
    r.env['LAUNCH_PILOT_SOURCE'] = str(pilot_export)
    tmp = r.state / 'tmp'; tmp.mkdir()
    r.env['TMPDIR'] = str(tmp)
    for key in ('PLANE_BASE', 'PLANE_BOARD', 'PLANE_WORKSPACE', 'PILOT_CONFIG_DIR', 'KREBS_MANIFESTS'):
        r.env.pop(key, None)
    class HostileEndpoint(BaseHTTPRequestHandler):
        def do_GET(self):
            (r.state / 'http-reached').touch()
            self.send_response(502); self.end_headers()
        do_POST = do_PATCH = do_DELETE = do_GET
        def log_message(self, format, *args): pass
    server = HTTPServer(('127.0.0.1', 0), HostileEndpoint)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
    thread.start()
    # Positively exercise the private endpoint sentinel, then reset only that
    # fixture marker. Protected consumer runs must never reach it again.
    from urllib.request import urlopen
    from urllib.error import HTTPError
    with pytest.raises(HTTPError): urlopen(f'http://127.0.0.1:{server.server_port}/sentinel', timeout=2)
    assert (r.state / 'http-reached').exists()
    (r.state / 'http-reached').unlink()
    pj = {'ticket_provider': {'identifier': 'EARS', 'type': 'plane', 'base': f'http://127.0.0.1:{server.server_port}',
                             'workspace': 'fixture', 'board_id': 'fixture-board', 'scope_label': None,
                             'supported': True, 'execution': 'supported'}}
    (r.root / '.project.json').write_text(json.dumps(pj))
    try:
        yield r
    finally:
        server.shutdown(); thread.join(); server.server_close()
    assert not (r.state / 'transport-trap').exists()
    assert not (r.state / 'http-reached').exists()


def proposal(r, op='resume'):
    board = json.loads((r.state / 'board.json').read_text())
    t = board['tickets'][0]
    t.update(id='fixture-ticket', project='fixture-board', revision='opaque-fixture-revision',
             state={'id': 'fixture-started', 'name': t['state_name'], 'group': t['state_group']},
             labels=[{'id': 'fixture-label-' + str(i), 'name': n} for i, n in enumerate(t['label_names'])])
    (r.state / 'board.json').write_text(json.dumps(board))
    w = recovery(op)
    w['expected']['lane'] = t['state_name']
    payload = {'comment': w['reason'] + '\n' + w['evidence']}
    if op == 'resume': payload['state'] = {'id': 'fixture-todo', 'name': 'Todo'}
    else: payload['labels'] = {'add': [{'id': 'fixture-new-hold', 'name': w['hold']}], 'remove': []}
    w['protected_proposal'] = {
        'operation_id': 'fixture-operation/' + op, 'constituent': 'launch_' + op,
        'actor': {'id': 'fixture-actor-unverified'},
        'target': {'workspace': 'fixture', 'board_id': 'fixture-board', 'scope_label': None, 'ticket_id': t['id']},
        'payload': payload,
        'guards': {'expected_revision': t['revision'], 'human_hold_absent': True,
                   'live_worker_absent': True, 'nonterminal': True,
                   'expected': {'state': t['state'], 'labels': t['labels'], 'assignments': t['assignees']}}}
    return w


@pytest.mark.parametrize('op,extra', [('hold', 'atomic_hold_delta'), ('resume', 'verified_resume_readback')])
def test_actual_cli_real_pilot_exact_missing_guarantees(consumer, op, extra):
    w = proposal(consumer, op)
    out = run_board(consumer, [w])
    assert out.returncode == 4, out.stdout + out.stderr
    result = receipts(consumer)[0]['results'][0]
    report = result['pilot']; receipt = report['receipt']
    assert report['source']['commit'] == PILOT_COMMIT
    assert receipt['code'] == 'protected_pm_unavailable'
    common = ['atomic_expected_revision', 'atomic_human_hold_absence', 'atomic_state_labels_comment',
              'bound_operation_identity', 'lost_response_reconciliation', 'atomic_actor_scope',
              'atomic_expected_state', 'atomic_expected_labels', 'atomic_expected_assignments',
              'atomic_comment_guard', 'atomic_live_worker_absence', 'atomic_nonterminal']
    assert receipt['required_capabilities'] == common + [extra]
    assert receipt['missing_capabilities'] == [{'name': n, 'status': 'unknown'} for n in common + [extra]]
    assert all(v == 'unknown' for v in report['capabilities']['guarantees'].values())
    assert all(v == 'unsupported' for v in report['capabilities']['audited_deployments'][0]['guarantees'].values())
    assert receipt['prior_outcome'] == 'unknown' and receipt['effects_scope'] == 'this_invocation_only'
    assert receipt['attempts'] == [] and result['mutation_attempted'] is False
    assert receipts(consumer)[0]['lease_released'] is True


@pytest.mark.parametrize('missing', ['revision', 'labels', 'state', 'assignees', 'id'])
def test_incomplete_native_data_never_inferred_as_empty(consumer, missing):
    w = proposal(consumer)
    board = json.loads((consumer.state / 'board.json').read_text())
    board['tickets'][0].pop(missing)
    (consumer.state / 'board.json').write_text(json.dumps(board))
    out = run_board(consumer, [w]); assert out.returncode == 4
    entry = receipts(consumer)[0]['results'][0]
    assert entry.get('pilot', {}).get('receipt') is None
    assert 'incomplete' in entry['detail']


def test_timestamp_is_not_native_revision_and_clear_has_no_final_mapping(consumer):
    w = proposal(consumer)
    board = json.loads((consumer.state / 'board.json').read_text())
    board['tickets'][0]['revision'] = w['expected']['revision']
    w['protected_proposal']['guards']['expected_revision'] = w['expected']['revision']
    (consumer.state / 'board.json').write_text(json.dumps(board))
    assert run_board(consumer, [w]).returncode == 4
    assert 'pilot' not in receipts(consumer)[0]['results'][0]
    w = recovery('clear-hold', expected={'lane': 'Backlog', 'holds': ['lifecycle:blocked'],
                                        'revision': w['expected']['revision']})
    board['tickets'][0].update(state_name='Backlog', state_group='backlog')
    (consumer.state / 'board.json').write_text(json.dumps(board))
    assert run_board(consumer, [w]).returncode == 4
    entry = receipts(consumer)[-1]['results'][0]
    assert 'pilot' not in entry and 'no safe Pilot constituent mapping' in entry['detail']


def test_recreated_cli_duplicates_do_not_adopt_prior_uncertain_effect(consumer):
    w = proposal(consumer)
    # Execute an actual ordinary Board move with fixture transport: apply then lose
    # response; deny its separate comment. No protected success is manufactured.
    script = consumer.state / 'prior.mjs'
    script.write_text("""import { openBoard } from '""" + (Path(consumer.env['LAUNCH_PILOT_SOURCE']) / 'src/providers/index.js').as_uri() + """';
import fs from 'node:fs';
const path = process.env.PX_SHIM_STATE + '/board.json';
class Partial { patch(_url, fields) { const b=JSON.parse(fs.readFileSync(path)); b.tickets[0].ordinary_state=fields.state; fs.writeFileSync(path,JSON.stringify(b)); throw Error('applied then 502'); }
boardUrl() { return '/fixture'; } comment() { throw Error('denied comment'); } }
const board=openBoard({base:'http://127.0.0.1:9',workspace:'fixture',board:'fixture-board'},Partial);
try { await board.move({id:'fixture-ticket'},{id:'fixture-todo'}); } catch(e) { if(e.message!=='applied then 502') throw e; }
try { await board.comment({id:'fixture-ticket'},'prior'); } catch(e) { if(e.message!=='denied comment') throw e; }
""")
    p = subprocess.run([NODE, str(script)], env=consumer.env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    before = (consumer.state / 'board.json').read_bytes()
    assert json.loads(before)['tickets'][0]['ordinary_state'] == 'fixture-todo'
    hashes = []
    for n in range(2):
        plan = consumer.role / 'runtime' / f'duplicate{n}-plan.json'
        plan.write_text(json.dumps({'writes': [w], 'note': str(n)}))
        assert consumer.run('--apply', str(plan), '--board-only').returncode == 4
        rec = receipts(consumer)[-1]['results'][0]['pilot']['receipt']
        assert rec['prior_outcome'] == 'unknown' and rec['outcome'] == 'not_attempted'
        hashes.append(rec['operation']['request_fingerprint'])
    assert hashes[0] == hashes[1]
    assert (consumer.state / 'board.json').read_bytes() == before


def test_source_tampering_is_uncertain_without_validated_owner_refusal(consumer, tmp_path):
    root = tmp_path / 'tampered'; shutil.copytree(consumer.env['LAUNCH_PILOT_SOURCE'], root)
    (root / 'src/providers/protected-pm.js').write_text("throw Error('must never import');")
    w = proposal(consumer)
    out = run_board(consumer, [w, w], LAUNCH_PILOT_SOURCE=str(root))
    assert out.returncode == 4
    rec = receipts(consumer)[0]
    assert rec['outcome'] == 'uncertain' and len(rec['results']) == 1
    entry = rec['results'][0]
    assert entry['mutation_attempted'] is None and entry['effects'] == 'unknown'
    assert 'identity mismatch' in entry['pilot_stderr'] and 'pilot' not in entry
    assert 'must never import' not in entry['pilot_stderr']


@pytest.mark.parametrize('mode', ['drift', 'root-symlink', 'ancestor-symlink', 'module-symlink', 'module-hardlink'])
def test_source_preimport_failures_remain_uncertain(consumer, tmp_path, mode):
    w = proposal(consumer)
    root = tmp_path / 'source'; shutil.copytree(consumer.env['LAUNCH_PILOT_SOURCE'], root)
    source = root
    module = root / 'src/providers/protected-pm.js'
    if mode == 'drift': module.write_text(module.read_text() + '\n// private drift\n')
    elif mode == 'root-symlink':
        source = tmp_path / 'alias'; source.symlink_to(root, target_is_directory=True)
    elif mode == 'ancestor-symlink':
        alias = tmp_path / 'alias'; alias.symlink_to(tmp_path, target_is_directory=True); source = alias / 'source'
    else:
        original = tmp_path / 'module.js'; module.rename(original)
        if mode == 'module-symlink': module.symlink_to(original)
        else: module.hardlink_to(original)
    assert run_board(consumer, [w, w], LAUNCH_PILOT_SOURCE=str(source)).returncode == 4
    rec = receipts(consumer)[0]
    assert rec['outcome'] == 'uncertain' and len(rec['results']) == 1
    entry = rec['results'][0]
    assert entry['effects'] == 'unknown' and entry['mutation_attempted'] is None
    assert entry['pilot_returncode'] != 0 and entry['pilot_stderr']


@pytest.mark.parametrize('mode', ['effect-empty-exit1', 'stderr-applied', 'signal', 'timeout',
                                 'empty-exit0', 'invalid-json', 'oversized-stderr', 'invalid-utf8',
                                 'null-receipt', 'refusal-with-stderr'])
def test_every_unverified_child_outcome_is_uncertain_and_stops(consumer, mode):
    w = proposal(consumer)
    helper = consumer.role / '.scripts/launch-pilot-refusal.mjs'
    prefix = "import fs from 'node:fs'; const state=process.env.PX_SHIM_STATE; fs.appendFileSync(state+'/helper-calls','called\\n');\n"
    bodies = {
        'effect-empty-exit1': "const p=state+'/board.json'; const b=JSON.parse(fs.readFileSync(p)); b.tickets[0].fixture_effect='applied'; fs.writeFileSync(p,JSON.stringify(b)); process.exitCode=1;",
        'stderr-applied': "console.error(JSON.stringify({ok:true,attempted:true,outcome:'applied'})); process.exitCode=1;",
        'signal': "process.kill(process.pid,'SIGTERM');",
        'timeout': "console.log('partial stdout'); console.error('partial stderr'); setInterval(()=>{},1000);",
        'empty-exit0': '', 'invalid-json': "console.log('{truncated');",
        'oversized-stderr': "console.error('x'.repeat(70000));",
        'invalid-utf8': "process.stdout.write(Buffer.from([0xff,0xfe]));",
        'null-receipt': helper.read_text().replace('capabilities, receipt }', 'capabilities, receipt: null }'),
        'refusal-with-stderr': helper.read_text() + "\nconsole.error('unexpected attempted:true applied');",
    }
    # Avoid duplicate fs imports in the real helper variants.
    if mode in ('null-receipt', 'refusal-with-stderr'):
        prefix = prefix.replace('import fs from', 'import markerfs from').replace('fs.appendFileSync', 'markerfs.appendFileSync')
    helper.write_text(prefix + bodies[mode])
    out = run_board(consumer, [w, w], LAUNCH_PASS_MAX='2')
    assert out.returncode == 4, out.stdout + out.stderr
    rec = receipts(consumer)[0]
    assert rec['outcome'] == 'uncertain' and rec['lease_released'] is True
    assert len(rec['results']) == 1
    entry = rec['results'][0]
    assert entry['mutation_attempted'] is None and entry['effects'] == 'unknown'
    assert (consumer.state / 'helper-calls').read_text() == 'called\n'
    assert 'all board writes refused' not in rec['atomicity']
    assert len(entry['pilot_stdout']) <= 65536 and len(entry['pilot_stderr']) <= 65536
    if mode == 'effect-empty-exit1':
        assert json.loads((consumer.state / 'board.json').read_text())['tickets'][0]['fixture_effect'] == 'applied'
        assert entry['pilot_returncode'] == 1 and entry['pilot_stdout'] == ''
    elif mode == 'stderr-applied':
        assert json.loads(entry['pilot_stderr'])['outcome'] == 'applied' and entry['pilot_returncode'] == 1
    elif mode == 'signal': assert entry['pilot_returncode'] == -15
    elif mode == 'timeout':
        assert entry['pilot_timed_out'] is True and entry['pilot_returncode'] == -9
        assert 'partial stdout' in entry['pilot_stdout'] and 'partial stderr' in entry['pilot_stderr']
    elif mode == 'oversized-stderr': assert entry['pilot_stderr_truncated'] is True
    elif mode == 'empty-exit0': assert entry['pilot_returncode'] == 0 and entry['pilot_stdout'] == ''
    elif mode == 'invalid-utf8': assert '\ufffd' in entry['pilot_stdout']
    elif mode == 'refusal-with-stderr': assert entry['pilot']['receipt']['attempted'] is False


def test_spawn_failure_is_pre_call_refusal(consumer):
    w = proposal(consumer)
    shim = Path(consumer.env['PATH'].split(os.pathsep)[0]) / 'node'
    shim.unlink()
    shim.write_text('#!/no/such/fixture-interpreter\n')
    shim.chmod(0o755)
    assert run_board(consumer, [w], PATH=str(shim.parent)).returncode == 4
    entry = receipts(consumer)[0]['results'][0]
    assert entry['mutation_attempted'] is False and entry['effects'] == 'none'
    assert entry['pilot_spawn_error'] == 'FileNotFoundError' and 'pilot_returncode' not in entry


@pytest.mark.parametrize('missing', ['revision', 'labels'])
def test_incomplete_observation_stops_before_child(consumer, missing):
    w = proposal(consumer)
    board = json.loads((consumer.state / 'board.json').read_text())
    board['tickets'][0].pop(missing)
    (consumer.state / 'board.json').write_text(json.dumps(board))
    (consumer.role / '.scripts/launch-pilot-refusal.mjs').write_text("throw Error('child must not start');")
    assert run_board(consumer, [w]).returncode == 4
    entry = receipts(consumer)[0]['results'][0]
    assert entry['mutation_attempted'] is False and 'pilot_returncode' not in entry


@pytest.mark.parametrize('field,bad', [
    ('guarantees', []), ('launch_guarantees', None), ('guarantees', 'malformed'),
    ('guarantees', {}), ('launch_guarantees', {}), ('schema', 'wrong-schema'),
])
@pytest.mark.parametrize('applied', [False, True])
def test_malformed_capability_report_is_uncertain_and_stops(consumer, field, bad, applied):
    w = proposal(consumer)
    helper = consumer.role / '.scripts/launch-pilot-refusal.mjs'
    helper.write_text(helper.read_text().replace(
        'capabilities, receipt }',
        'capabilities: {...capabilities, ' + field + ': ' + json.dumps(bad) + '}, receipt: ' +
        ("{...receipt, ok:true, attempted:true, outcome:'applied'}" if applied else 'receipt') + ' }') +
        "\nimport fs from 'node:fs'; fs.appendFileSync(process.env.PX_SHIM_STATE + '/helper-calls', 'called\\n');\n")
    out = run_board(consumer, [w, w], LAUNCH_PASS_MAX='2')
    assert out.returncode == 4, out.stdout + out.stderr
    rec = receipts(consumer)[0]
    assert rec['outcome'] == 'uncertain' and rec['lease_released'] is True
    assert len(rec['results']) == 1
    entry = rec['results'][0]
    assert entry['status'] == 'uncertain' and entry['mutation_attempted'] is None
    assert entry['effects'] == 'unknown' and entry['prior_outcome'] == 'unknown'
    assert entry['pilot']['source']['commit'] == PILOT_COMMIT
    assert entry['pilot']['capabilities'][field] == bad
    assert entry['pilot']['receipt']['ok'] is applied
    assert json.loads(entry['pilot_stdout']) == entry['pilot']
    assert (consumer.state / 'helper-calls').read_text() == 'called\n'
    assert 'effects unknown' in rec['atomicity'] and 'all board writes refused' not in rec['atomicity']
    assert 'precondition refused' not in entry['detail']


@pytest.mark.parametrize('expression', [
    "({...capabilities, guarantees: undefined})",
    "({...capabilities, guarantees: {...capabilities.guarantees, unexpected: 'unknown'}})",
    "({...capabilities, launch_guarantees: Object.fromEntries(Object.entries(capabilities.launch_guarantees).slice(1))})",
])
def test_missing_or_unexpected_capability_names_stop(consumer, expression):
    w = proposal(consumer)
    helper = consumer.role / '.scripts/launch-pilot-refusal.mjs'
    helper.write_text(helper.read_text().replace('capabilities, receipt }', f'capabilities: {expression}, receipt }}'))
    assert run_board(consumer, [w, w]).returncode == 4
    rec = receipts(consumer)[0]
    assert rec['outcome'] == 'uncertain' and len(rec['results']) == 1
    assert rec['results'][0]['effects'] == 'unknown'
    assert rec['results'][0]['pilot']['source']['commit'] == PILOT_COMMIT


@pytest.mark.parametrize('mode', ['invalid-json', 'nonobject', 'nonzero-report', 'bad-receipt-schema'])
def test_post_helper_parse_or_validation_failure_never_becomes_precondition_refusal(consumer, mode):
    w = proposal(consumer)
    helper = consumer.role / '.scripts/launch-pilot-refusal.mjs'
    text = helper.read_text()
    if mode == 'invalid-json': text = "console.log('{invalid json');"
    elif mode == 'nonobject': text = 'console.log(JSON.stringify([]));'
    elif mode == 'nonzero-report': text += '\nprocess.exitCode = 1;\n'
    else: text = text.replace('capabilities, receipt }', "capabilities, receipt: {...receipt, schema: []} }")
    helper.write_text(text + "\nimport fs from 'node:fs'; fs.appendFileSync(process.env.PX_SHIM_STATE + '/helper-calls', 'called\\n');\n")
    assert run_board(consumer, [w, w]).returncode == 4
    rec = receipts(consumer)[0]
    assert rec['outcome'] == 'uncertain' and len(rec['results']) == 1
    entry = rec['results'][0]
    assert entry['effects'] == 'unknown' and entry['mutation_attempted'] is None
    assert entry['pilot_stdout']
    if mode == 'nonobject': assert entry['pilot'] == []
    elif mode != 'invalid-json': assert entry['pilot']['source']['commit'] == PILOT_COMMIT
    assert (consumer.state / 'helper-calls').read_text() == 'called\n'


@pytest.mark.parametrize('mode', ['supported', 'applied'])
def test_spoofed_applied_helper_cannot_enable_success(consumer, mode):
    w = proposal(consumer)
    helper = consumer.role / '.scripts/launch-pilot-refusal.mjs'
    if mode == 'supported':
        helper.write_text("console.log(JSON.stringify({capabilities:{execution:'supported'},receipt:{ok:true,attempted:true,outcome:'applied'}}));")
    else:
        # Retain the real capabilities and identity, but inject an unsafe result
        # after the actual owner refusal. This must not become verified success.
        helper.write_text(helper.read_text().replace(
            'capabilities, receipt }', "capabilities, receipt: {...receipt, ok:true, attempted:true, outcome:'applied'} }"))
    out = run_board(consumer, [w], PROTECTED_PM_SUPPORTED='true')
    assert out.returncode == 4
    rec = receipts(consumer)[0]
    assert rec['outcome'] == 'uncertain'
    assert rec['results'][0]['status'] == 'uncertain' and rec['results'][0]['mutation_attempted'] is None


def test_transport_trap_is_exercised_and_no_http_sent(consumer):
    trap = consumer.state / 'transport-trap'
    for expression in ("fetch('http://127.0.0.1:9')", "(await import('node:http')).default.request('http://127.0.0.1:9')"):
        out = subprocess.run([NODE, '--input-type=module', '-e', expression], env=consumer.env, capture_output=True)
        assert out.returncode != 0 and trap.exists()
        trap.unlink()
    assert run_board(consumer, [proposal(consumer)]).returncode == 4


@pytest.mark.parametrize('case', ['malformed-flag', 'malformed-plan', 'stale', 'blocker', 'remaining-hold'])
def test_real_consumer_preflight_refuses_before_owner_import(consumer, case):
    w = proposal(consumer)
    # If the bridge is accidentally reached, it fails and identifies itself.
    helper = consumer.role / '.scripts/launch-pilot-refusal.mjs'
    helper.write_text("import fs from 'node:fs'; fs.writeFileSync(process.env.PX_SHIM_STATE+'/bridge-entered','bad'); process.exit(99);")
    if case == 'malformed-flag':
        out = consumer.run('--apply', 'missing', '--board-only', '--force')
        assert out.returncode == 2
    elif case == 'malformed-plan':
        p = consumer.plan({'writes': [w], 'dashboard': [{'op': 'publish'}]})
        out = consumer.run('--apply', str(p), '--board-only')
        assert out.returncode == 2
    else:
        env = {}
        if case == 'stale': w['expected']['revision'] = 'old'
        if case == 'blocker': env['RELATIONS'] = '[{"type":"blocked_by","ref":"EARS-3"}]'
        if case == 'remaining-hold':
            board = json.loads((consumer.state / 'board.json').read_text())
            board['tickets'][0]['label_names'].append('agent:failed')
            w['expected']['holds'].append('agent:failed')
            (consumer.state / 'board.json').write_text(json.dumps(board))
        assert run_board(consumer, [w], **env).returncode == 4
    assert not (consumer.state / 'bridge-entered').exists()


def test_no_unhold_follows_refused_resume(consumer):
    w = proposal(consumer)
    assert run_board(consumer, [w]).returncode == 4
    entry = receipts(consumer)[0]['results'][0]
    assert entry['pilot']['receipt']['constituent'] == 'launch_resume'
    assert 'resume_readback' not in entry
    assert 'resume_readback' not in entry['pilot']['receipt']
    assert len(receipts(consumer)[0]['results']) == 1
    board = json.loads((consumer.state / 'board.json').read_text())
    assert board['tickets'][0]['state_name'] == 'In Progress'
    assert 'lifecycle:blocked' in board['tickets'][0]['label_names']


@pytest.mark.parametrize('mode', ['comment', 'lease', 'incomplete', 'invalid-grammar'])
def test_owner_api_comment_lease_and_invalid_grammar(consumer, mode):
    w = proposal(consumer)
    if mode == 'comment':
        p = w['protected_proposal']
        p.update(constituent='launch_comment', payload={'comment': 'reviewed fixture comment'})
        w = {'op': 'comment', 'ref': w['ref'], 'text': 'reviewed fixture comment', 'protected_proposal': p}
    elif mode == 'lease':
        w['protected_proposal']['guards']['lease_fence'] = {'authority': 'fixture-owner', 'scope': 'fixture-scope', 'epoch': '9'}
    elif mode == 'incomplete':
        w.pop('protected_proposal')
    else:
        w['protected_proposal']['actor']['unexpected'] = 'invalid'
    out = run_board(consumer, [w]); assert out.returncode == 4
    entry = receipts(consumer)[0]['results'][0]
    if mode == 'incomplete':
        assert 'pilot' not in entry and entry['mutation_attempted'] is False
        return
    rec = entry['pilot']['receipt']
    if mode == 'invalid-grammar':
        assert rec['code'] == 'protected_pm_invalid_request' and rec['operation'] is None
        assert rec['required_capabilities'] == []
    else:
        assert rec['code'] == 'protected_pm_unavailable'
        assert ('commit_time_lease_fencing' in rec['required_capabilities']) == (mode == 'lease')
        if mode == 'comment': assert rec['constituent'] == 'launch_comment'


@pytest.mark.parametrize('label', ['lifecycle:human', 'agent:working'])
def test_real_consumer_never_called_for_known_race(consumer, label):
    w = proposal(consumer)
    out = run_board(consumer, [w], RACE_AT='1', RACE_LABEL=label)
    assert out.returncode == 4 and 'pilot' not in receipts(consumer)[0]['results'][0]
