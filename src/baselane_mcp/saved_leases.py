"""Private named lease captures for stable reviews and change tracking."""
from datetime import datetime, timezone
import json
import os

from baselane_mcp.baselane_views import all_leases, current_workspace
from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.rent_review import review_lease_expirations, review_unit_leases
from baselane_mcp.saved_snapshots import _name, _snapshots, delete_snapshot, list_snapshots
from baselane_mcp.snapshot_diff import compare_snapshots


def _lease_state(state):
    _state_directory(state)
    return state / 'leases'


def save(state, name, request, states, page_size=100, tenant_profile_id=None):
    name = _name(name)
    # Validate scope before opening a file or making a request.
    if (not isinstance(states, list) or not states or any(
            not isinstance(value, str) or not value.strip() for value in states)):
        raise ValueError('states must be a nonempty list of lease states')
    states = sorted(set(states))
    with _snapshots(_lease_state(state)) as directory:
        path = directory / (name + '.json')
        if os.path.lexists(path):
            raise FileExistsError('lease snapshot already exists')
        started = datetime.now(timezone.utc).isoformat()
        workspace_id = str(current_workspace(request)['workspace']['id'])
        source = all_leases(request, states, page_size, tenant_profile_id)
        if str(current_workspace(request)['workspace']['id']) != workspace_id:
            raise ValueError('workspace changed during lease capture')
        rows = source['leases']
        compare_snapshots([], rows, limit=1)  # Check IDs and JSON before persisting.
        if source['total_count'] != len(rows):
            raise ValueError('lease count does not match returned records')
        capture = {'version': 2, 'workspace_id': workspace_id, 'states': states, 'tenant_profile_id': tenant_profile_id,
                   'pages_read': source['pages_read'], 'page_size': source['page_size'],
                   'capture_started_at': started, 'capture_finished_at': datetime.now(timezone.utc).isoformat(),
                   'leases': rows}
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            _private_file(path)
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
                fd = -1
                json.dump(capture, handle, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
                handle.write('\n')
                handle.flush()
                os.fsync(handle.fileno())
        except BaseException:
            if fd != -1:
                os.close(fd)
            try:
                path.unlink()
            except OSError:
                pass
            raise
    return {'name': name, 'leases': len(rows), 'states': states, 'tenant_profile_id': tenant_profile_id,
            'note': 'Private lease data saved locally; capture may become stale or change during collection.'}


def _read(directory, name):
    path = directory / (_name(name) + '.json')
    _private_file(path)
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, encoding='utf-8') as handle:
        capture = json.load(handle)
    if (not isinstance(capture, dict) or capture.get('version') not in (1, 2)
            or not isinstance(capture.get('states'), list) or not capture['states']
            or 'tenant_profile_id' not in capture
            or (capture.get('version') == 2 and (not isinstance(capture.get('workspace_id'), str)
                                                  or not capture['workspace_id'].strip()))):
        raise ValueError('invalid saved lease snapshot')
    compare_snapshots([], capture.get('leases'), limit=1)
    return capture


def _load(state, name):
    with _snapshots(_lease_state(state)) as directory:
        return _read(directory, name)


def _context(result, name, capture):
    result.update({'snapshot_name': name, 'requested_states': capture['states'],
                   'tenant_profile_id': capture['tenant_profile_id'],
                   'capture_started_at': capture.get('capture_started_at'),
                   'capture_finished_at': capture.get('capture_finished_at')})
    result['note'] += ' This private capture may be stale and is not a point-in-time snapshot.'
    return result


def review_expirations(state, name, start_date, end_date, limit=100, offset=0):
    capture = _load(state, name)
    return _context(review_lease_expirations(capture['leases'], start_date, end_date, limit, offset), name, capture)


def review_unit(state, name, unit_id, limit=100, offset=0):
    capture = _load(state, name)
    return _context(review_unit_leases(capture['leases'], unit_id, limit, offset), name, capture)


def inspect(state, name):
    """Describe a named lease capture without returning its records."""
    capture = _load(state, name)
    return {'name': name, 'requested_states': capture['states'],
            'tenant_profile_id': capture['tenant_profile_id'], 'lease_count': len(capture['leases']),
            'pages_read': capture.get('pages_read'), 'page_size': capture.get('page_size'),
            'capture_started_at': capture.get('capture_started_at'),
            'capture_finished_at': capture.get('capture_finished_at'),
            'workspace_recorded': capture.get('version') == 2,
            'note': 'Private local capture may be stale or incomplete; collection is not point-in-time.'}


def export_csv(state, name, output_path):
    """Export every captured lease to a new private spreadsheet file offline."""
    from pathlib import Path
    from baselane_mcp.export import snapshot_to_csv

    if not isinstance(output_path, str) or not Path(output_path).is_absolute():
        raise ValueError('output_path must be an absolute path')
    capture = _load(state, name)
    count = snapshot_to_csv(capture['leases'], Path(output_path))
    return {'snapshot_name': name, 'leases': count, 'path': output_path,
            'note': 'Private local capture may be stale or incomplete; CSV is not a lossless backup.'}


def compare(state, before_name, after_name, limit=100, offset=0, allow_unverified_workspace=False):
    if type(allow_unverified_workspace) is not bool:
        raise ValueError('allow_unverified_workspace must be a boolean')
    compare_snapshots([], [], limit, offset)
    with _snapshots(_lease_state(state)) as directory:
        before, after = _read(directory, before_name), _read(directory, after_name)
    if any(before[key] != after[key] for key in ('states', 'tenant_profile_id')):
        raise ValueError('lease snapshot scopes must match')
    before_workspace, after_workspace = before.get('workspace_id'), after.get('workspace_id')
    verified = before.get('version') == 2 and after.get('version') == 2
    if verified and before_workspace != after_workspace:
        raise ValueError('lease snapshots belong to different workspaces')
    if not verified and not allow_unverified_workspace:
        raise ValueError('workspace identity is unavailable for an older lease snapshot; pass allow_unverified_workspace=True only after checking its origin')
    result = compare_snapshots(before['leases'], after['leases'], limit, offset)
    for change in result['changes']:
        if 'transaction' in change:
            change['lease'] = change.pop('transaction')
    result.update({'before_name': before_name, 'after_name': after_name,
                   'states': before['states'], 'tenant_profile_id': before['tenant_profile_id'],
                   'before_capture_finished_at': before.get('capture_finished_at'),
                   'after_capture_finished_at': after.get('capture_finished_at'),
                   'workspace_verified': verified,
                   'note': 'Captures may be incomplete, stale, or change during collection. A missing lease does not prove deletion or termination.'})
    return result


def list_saved(state, limit=100, offset=0):
    return list_snapshots(_lease_state(state), limit, offset)


def delete(state, name, confirm=False):
    return delete_snapshot(_lease_state(state), name, confirm)
