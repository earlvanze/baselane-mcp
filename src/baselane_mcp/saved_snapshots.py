"""Private named snapshots for stable, paginated MCP searches."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import hashlib
import hmac
import os
import re

from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.baselane_views import current_workspace
from baselane_mcp.export import export_transactions
from baselane_mcp.live_reads import search_transaction_snapshot
from baselane_mcp.platform_support import locked


def _name(name):
    reserved = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{prefix}{i}' for prefix in ('COM', 'LPT') for i in range(1, 10)}
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', name) or name.upper() in reserved:
        raise ValueError('snapshot name must contain 1 to 100 letters, digits, underscores or hyphens and not be a reserved filename')
    return name


@contextmanager
def _snapshots(state):
    _state_directory(state)
    directory = state / 'snapshots'
    _state_directory(directory)
    lock_path = state / 'snapshots.lock'
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(lock_path)
        with locked(fd):
            yield directory
    finally:
        os.close(fd)


def save_snapshot(state, name, request, read_parents=None):
    name = _name(name)
    with _snapshots(state) as directory:
        count = export_transactions(request, directory / (name + '.json'), read_parents, current_workspace)
    return {'name': name, 'transactions': count, 'source': 'visible non-deleted Baselane transactions',
            'note': 'The saved snapshot contains private financial data and may become stale.'}


def _read_ledger(directory, name):
    path = directory / (_name(name) + '.json')
    _private_file(path)
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, 'r', encoding='utf-8') as handle:
        ledger = json.load(handle)
    if not isinstance(ledger, dict) or not isinstance(ledger.get('transactions'), list):
        raise ValueError('invalid saved transaction snapshot')
    return ledger


def load_snapshot_ledger(state, name):
    """Read the complete named snapshot under the private snapshot lock."""
    name = _name(name)
    with _snapshots(state) as directory:
        return _read_ledger(directory, name)


def fingerprint_snapshot(state, name, kind, expected_sha256=None):
    """Hash the exact local file under its snapshot lock, without returning its contents."""
    name = _name(name)
    if kind not in ('transactions', 'rent_invoices', 'leases'):
        raise ValueError('kind must be transactions, rent_invoices or leases')
    if expected_sha256 is not None and (not isinstance(expected_sha256, str) or
                                         not re.fullmatch(r'[0-9a-f]{64}', expected_sha256)):
        raise ValueError('expected_sha256 must be a lowercase SHA-256 digest or null')
    if kind == 'rent_invoices':
        from baselane_mcp.saved_rent import _rent_state
        state = _rent_state(state)
    elif kind == 'leases':
        from baselane_mcp.saved_leases import _lease_state
        state = _lease_state(state)
    with _snapshots(state) as directory:
        path = directory / (name + '.json')
        _private_file(path)
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as handle:
            digest = hashlib.sha256()
            size = 0
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
                size += len(chunk)
    sha256 = digest.hexdigest()
    return {'name': name, 'kind': kind, 'sha256': sha256, 'bytes': size,
            'matches_expected': None if expected_sha256 is None else hmac.compare_digest(sha256, expected_sha256),
            'note': 'Fingerprint covers exact local file bytes; it does not prove authenticity, freshness or completeness.'}


def load_snapshots(state, *names):
    """Read named snapshots under the same lock without returning their paths."""
    names = [_name(name) for name in names]
    with _snapshots(state) as directory:
        return [_read_ledger(directory, name)['transactions'] for name in names]


def compare_saved(state, before_name, after_name, limit=100, offset=0, allow_unverified_workspace=False):
    """Compare named snapshots under one lock, verifying their recorded workspace when available."""
    from baselane_mcp.snapshot_diff import compare_snapshots
    if type(allow_unverified_workspace) is not bool:
        raise ValueError('allow_unverified_workspace must be a boolean')
    compare_snapshots([], [], limit, offset)
    with _snapshots(state) as directory:
        before, after = _read_ledger(directory, before_name), _read_ledger(directory, after_name)
    for capture in (before, after):
        if 'workspace_id' in capture and (not isinstance(capture['workspace_id'], str) or not capture['workspace_id'].strip()):
            raise ValueError('invalid saved transaction snapshot workspace')
    verified = 'workspace_id' in before and 'workspace_id' in after
    if verified and before['workspace_id'] != after['workspace_id']:
        raise ValueError('transaction snapshots belong to different workspaces')
    if not verified and not allow_unverified_workspace:
        raise ValueError('workspace identity is unavailable for an older transaction snapshot; pass allow_unverified_workspace=True only after checking its origin')
    result = compare_snapshots(before['transactions'], after['transactions'], limit, offset)
    result.update({'before_name': before_name, 'after_name': after_name, 'workspace_verified': verified,
                   'source': 'saved local snapshots; freshness and completeness are not independently verified'})
    return result


def inspect_snapshot(state, name):
    """Summarize snapshot contents without returning financial transaction data."""
    ledger = load_snapshot_ledger(state, name)
    parents = ledger.get('split_parents')
    if 'split_parents' in ledger and (not isinstance(parents, list) or
                                      any(not isinstance(parent, dict) for parent in parents)):
        raise ValueError('split_parents must be an array of objects')
    times = []
    for field in ('capture_started_at', 'capture_finished_at'):
        value = ledger.get(field)
        if value is not None:
            try:
                parsed = datetime.fromisoformat(value)
                if parsed.utcoffset() != timezone.utc.utcoffset(None):
                    raise ValueError()
            except (TypeError, ValueError) as exc:
                raise ValueError('invalid snapshot capture time') from exc
        times.append(value)
    return {'name': name, 'transaction_count': len(ledger['transactions']),
            'split_parents_captured': 'split_parents' in ledger,
            'split_parent_count': len(parents) if parents is not None else None,
            'capture_started_at': times[0], 'capture_finished_at': times[1],
            'source': 'saved local snapshot; freshness and completeness are not independently verified'}


def search_saved_snapshot(state, name, **filters):
    rows, = load_snapshots(state, name)
    result = search_transaction_snapshot(rows, **filters)
    result['source'] = 'saved local snapshot; freshness and completeness are not independently verified'
    result['snapshot_name'] = name
    return result


def delete_snapshot(state, name, confirm=False):
    """Delete one named private snapshot after explicit confirmation."""
    name = _name(name)
    if confirm is not True:
        raise ValueError('confirm must be true to delete the named snapshot')
    with _snapshots(state) as directory:
        path = directory / (name + '.json')
        _private_file(path)
        path.unlink()
    return {'name': name, 'deleted': True}


def list_snapshots(state, limit=100, offset=0):
    if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 500 and offset must be nonnegative')
    with _snapshots(state) as directory:
        names = []
        for path in directory.iterdir():
            if path.suffix != '.json' or path.is_symlink() or not path.is_file():
                continue
            try:
                names.append(_name(path.stem))
            except ValueError:
                continue
    names.sort()
    return {'snapshots': names[offset:offset + limit], 'total': len(names), 'offset': offset,
            'truncated': offset + limit < len(names)}
