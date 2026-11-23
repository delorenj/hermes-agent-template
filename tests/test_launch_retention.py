"""FLUME-112 actual copied-CLI path and archive boundary regressions."""
import hashlib
import json
import os
import stat
from pathlib import Path

import pytest

from test_launch_board_only import safe, recovery, receipts  # noqa: F401 (shared isolated fixture)


def filesystem_snapshot(root):
    """Include aliases/metadata, not just bytes; exclude atime changed by reads."""
    result = {}
    for p in [root, *root.rglob('*')]:
        info = p.lstat()
        result[str(p.relative_to(root))] = (
            info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
            os.readlink(p) if p.is_symlink() else p.read_bytes() if stat.S_ISREG(info.st_mode) else None)
    return result


@pytest.mark.parametrize('target', ['runtime-state.json', 'launch-roadmap.md', 'launch-dashboard.json',
    'plan', 'identity', 'source', 'product', 'cross-role', 'external', 'wrapper.lock', 'invalid-lease'])
@pytest.mark.parametrize('inherited', [False, True])
def test_lease_path_contract_refuses_aliases_before_all_effects(safe, target, inherited):
    plan = safe.plan({'writes': [recovery()]})
    rt = plan.parent
    paths = {'plan': plan, 'identity': safe.role / 'identity.json',
             'source': safe.role / '.scripts' / 'launch-pass.repo.md',
             'product': safe.root / 'product' / 'device.spike',
             'cross-role': safe.role.parent / 'worker' / 'runtime' / 'wip-driver.lock',
             'external': safe.root.parent / 'external.lock',
             'invalid-lease': rt / 'wip-driver.lock'}
    victim = paths.get(target, rt / target)
    if not victim.exists():
        victim.parent.mkdir(parents=True, exist_ok=True)
        victim.write_text('{"protected": true}')
    env = {'HERMES_BOARD_LEASE_PATH': str(victim)}
    if inherited:
        env['HERMES_BOARD_LEASE_OWNER'] = 'attacker:exact'
    before = filesystem_snapshot(safe.root.parent)
    out = safe.run('--apply', str(plan), '--board-only', **env)
    assert out.returncode == 4 and 'PLAN PATH REFUSED' in out.stdout, out.stdout + out.stderr
    assert filesystem_snapshot(safe.root.parent) == before
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('target', ['external', 'cross-role', 'dashboard'])
def test_fresh_exact_owner_does_not_authorize_a_foreign_or_product_lease(safe, target):
    plan = safe.plan({'writes': [recovery()]})
    lock = {'external': safe.root.parent / 'external.lock',
            'cross-role': safe.role.parent / 'worker' / 'runtime' / 'wip-driver.lock',
            'dashboard': plan.parent / 'launch-dashboard.lock'}[target]
    lock.parent.mkdir(parents=True, exist_ok=True)
    import subprocess
    import sys
    assert subprocess.run([sys.executable, str(safe.role / '.scripts' / 'board-lease.py'),
                           'acquire', str(lock), 'exact'], capture_output=True).returncode == 0
    before = filesystem_snapshot(safe.root.parent)
    out = safe.run('--apply', str(plan), '--board-only', HERMES_BOARD_LEASE_OWNER='exact',
                   HERMES_BOARD_LEASE_PATH=str(lock))
    assert out.returncode == 4 and 'PLAN PATH REFUSED' in out.stdout
    assert filesystem_snapshot(safe.root.parent) == before
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('target', ['runtime-state.json', 'launch-roadmap.md', 'launch-dashboard.json',
    'launch-dashboard-cards.json', 'other-output.json', 'identity', 'source', 'product', 'cross-role'])
@pytest.mark.parametrize('writes', [[], [recovery()]])
def test_protected_plan_paths_are_not_consumed(safe, target, writes):
    paths = {'identity': safe.role / 'identity.json',
             'source': safe.role / '.scripts' / 'data.json',
             'product': safe.root / 'product' / 'data.json',
             'cross-role': safe.role.parent / 'worker' / 'runtime' / 'launch-pass.json'}
    plan = paths.get(target, safe.role / 'runtime' / target)
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(json.dumps({'writes': writes}))
    before = filesystem_snapshot(safe.root.parent)
    out = safe.run('--apply', str(plan), '--board-only')
    assert out.returncode == 4 and 'PLAN PATH REFUSED' in out.stdout
    assert filesystem_snapshot(safe.root.parent) == before
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('target', ['plan', 'lease', 'flock', 'receipts', 'ancestor'])
@pytest.mark.parametrize('alias', ['symlink', 'dangling', 'hardlink'])
def test_path_aliases_fail_before_effects(safe, target, alias):
    plan = safe.plan({'writes': [recovery()]})
    rt = plan.parent
    victim = safe.root.parent / 'protected.json'
    victim.write_text(json.dumps({'writes': []}))
    path = {'plan': plan, 'lease': rt / 'wip-driver.lock',
            'flock': rt / 'wip-driver.lock.flock', 'receipts': rt / 'launch-receipts',
            'ancestor': safe.root.parent / 'selected'}[target]
    if path.exists():
        path.unlink()
    if target == 'ancestor':
        if alias == 'hardlink':
            # Directory hardlinks are illegal; use a non-directory ancestor instead.
            os.link(victim, path)
        else:
            path.symlink_to(rt if alias == 'symlink' else rt / 'missing')
        plan = path / 'launch-pass.json'
    elif alias == 'hardlink':
        os.link(victim, path)
    else:
        path.symlink_to(victim if alias == 'symlink' else victim.with_name('missing'))
    before = filesystem_snapshot(safe.root.parent)
    out = safe.run('--apply', str(plan), '--board-only')
    assert out.returncode == 4 and 'PLAN PATH REFUSED' in out.stdout, out.stdout + out.stderr
    assert filesystem_snapshot(safe.root.parent) == before
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('external', [False, True])
@pytest.mark.parametrize('writes', [[], [recovery()]])
def test_selected_plan_and_explicit_own_fallback_lease_are_allowed(safe, external, writes):
    plan = safe.plan({'writes': writes})
    if external:
        selected = safe.root.parent / 'reviewed.json'
        selected.write_bytes(plan.read_bytes())
        plan = selected
    original = plan.read_bytes()
    before = filesystem_snapshot(safe.root)
    lock = safe.role / 'runtime' / 'wip-driver.lock'
    out = safe.run('--apply', str(plan), '--board-only', HERMES_BOARD_LEASE_PATH=str(lock))
    assert out.returncode == (4 if writes else 0), out.stdout + out.stderr
    receipt = receipts(safe)[0]
    archive = Path(receipt['archive'])
    assert plan.read_bytes() == archive.read_bytes() == original
    assert plan.stat().st_ino != archive.stat().st_ino
    assert archive.stat().st_nlink == 1 and archive.stat().st_mode & 0o777 == 0o400
    after = filesystem_snapshot(safe.root)
    assert all(after[k] == value for k, value in before.items()
               if not stat.S_ISDIR(value[2]))  # allowed new receipt directory changes parent nlink
    if not writes:
        assert not (safe.state / 'calls.log').exists()
    else:
        assert 'pilot_guarded_mutation_unavailable' in out.stdout
        assert receipt['lease_released'] is True and not lock.exists()


ARCHIVE_INJECTION = r'''import os
from pathlib import Path
original_open, original_chmod, original_link = os.open, os.fchmod, os.link
plan = Path(os.environ['ARCHIVE_ATTACK_PLAN'])
mode = os.environ['ARCHIVE_ATTACK_MODE']
held_fd = None
def attack():
    global held_fd
    replacement = b'{"writes": [], "note": "replacement at actual archive boundary"}'
    if mode == 'replace':
        swap = plan.with_name('replacement.json')
        swap.write_bytes(replacement)
        os.replace(swap, plan)
    elif mode == 'hardlink':
        alias = plan.with_name('late-alias.json')
        os.link(plan, alias)
        alias.write_bytes(replacement)
    else:
        held_fd = original_open(plan, os.O_WRONLY)
        os.ftruncate(held_fd, 0)
        os.write(held_fd, replacement)
    Path(os.environ['PX_SHIM_STATE'], 'archive-attack-ran').touch()
def open_archive(path, flags, *args, **kwargs):
    if str(path).endswith('.applied.json') and flags & os.O_EXCL and mode != 'descriptor-after-copy':
        attack()
    return original_open(path, flags, *args, **kwargs)
def chmod_archive(fd, mode_bits):
    if mode == 'descriptor-after-copy':
        attack()
    return original_chmod(fd, mode_bits)
def link_archive(src, dst, *args, **kwargs):
    if str(dst).endswith('.applied.json'):
        attack()  # also exercise the pre-fix archive boundary in regression attribution
    return original_link(src, dst, *args, **kwargs)
os.open, os.fchmod, os.link = open_archive, chmod_archive, link_archive
'''


@pytest.mark.parametrize('attack', ['replace', 'descriptor', 'hardlink', 'descriptor-after-copy'])
@pytest.mark.parametrize('board_only', [True, False])
def test_archive_boundary_captures_validated_bytes_not_mutable_path(safe, attack, board_only):
    # Ordinary apply reaches the same helper but must stop before its dashboard path.
    writes = [recovery()] if board_only else [{'op': 'comment', 'ref': 'EARS-2', 'text': 'never sent'}]
    plan = safe.plan({'writes': writes})
    original = plan.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    inject = safe.root.parent / 'inject'
    inject.mkdir()
    (inject / 'sitecustomize.py').write_text(ARCHIVE_INJECTION)
    args = ('--apply', str(plan), '--board-only') if board_only else ('--apply', str(plan))
    out = safe.run(*args, PYTHONPATH=str(inject), ARCHIVE_ATTACK_PLAN=str(plan), ARCHIVE_ATTACK_MODE=attack)
    assert out.returncode == (4 if board_only else 1), out.stdout + out.stderr
    assert (safe.state / 'archive-attack-ran').exists()  # prove the boundary actually ran
    assert 'plan changed since validation' in out.stdout
    archive = plan.with_name(f'{plan.stem}.{digest}.applied.json')
    assert archive.read_bytes() == original
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == digest
    assert archive.stat().st_ino != plan.stat().st_ino and archive.stat().st_nlink == 1
    assert json.loads(plan.read_bytes())['note'].startswith('replacement at actual')
    assert not (plan.parent / 'wip-driver.lock').exists()
    receipt = receipts(safe)[0]
    assert receipt['outcome'] == 'refused'
    if board_only:
        assert receipt['plan_sha256'] == digest and receipt['archive'] == str(archive)
    assert not (safe.state / 'calls.log').exists()


@pytest.mark.parametrize('mutation', ['descriptor', 'hardlink'])
def test_completed_archive_is_independent_of_input_descriptor_or_hardlink(safe, mutation):
    plan = safe.plan({'writes': []})
    original = plan.read_bytes()
    with plan.open('r+b') as held:
        assert safe.run('--apply', str(plan), '--board-only').returncode == 0
        archive = Path(receipts(safe)[0]['archive'])
        if mutation == 'descriptor':
            held.seek(0)
            held.truncate()
            held.write(b'changed via pre-existing descriptor')
            held.flush()
        else:
            alias = plan.with_name('late-alias.json')
            os.link(plan, alias)
            alias.write_bytes(b'changed via new hardlink')
        assert archive.read_bytes() == original
        assert archive.stat().st_nlink == 1
