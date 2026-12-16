"""Private named invoice captures for stable offline review."""
from datetime import datetime, timezone
import json
import os
from baselane_mcp.baselane_views import invoices_by_due_date, invoices_by_payment_date
from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.rent_review import review_due_dates, review_payment_dates
from baselane_mcp.saved_snapshots import _name, _snapshots, list_snapshots, delete_snapshot


def _rent_state(state):
    _state_directory(state)
    return state / 'rent-invoices'


def _reviewer(date_type):
    if date_type == 'DUE_DATE':
        return review_due_dates
    if date_type == 'PAYMENT_DATE':
        return review_payment_dates
    raise ValueError('date_type must be DUE_DATE or PAYMENT_DATE')


def save(state, name, request, date_type, start_date, end_date, lease_id=None, state_filter=None):
    name = _name(name)
    reviewer = _reviewer(date_type)
    reviewer([], start_date, end_date)
    for label, value in (('lease_id', lease_id), ('state', state_filter)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f'{label} must be a nonempty string')
    with _snapshots(_rent_state(state)) as directory:
        path = directory / (name + '.json')
        if os.path.lexists(path):
            raise FileExistsError('invoice snapshot already exists')
        started = datetime.now(timezone.utc).isoformat()
        collector = invoices_by_due_date if date_type == 'DUE_DATE' else invoices_by_payment_date
        source = collector(request, start_date, end_date, lease_id, state_filter)
        # Check the data again before creating a durable file.
        reviewer(source['invoices'], start_date, end_date)
        if source['count'] != len(source['invoices']):
            raise ValueError('invoice count does not match returned records')
        capture = {'version': 1, 'date_type': date_type, 'start_date': start_date, 'end_date': end_date,
                   'lease_id': lease_id, 'state_filter': state_filter, 'windows_read': source['windows_read'],
                   'capture_started_at': started, 'capture_finished_at': datetime.now(timezone.utc).isoformat(),
                   'invoices': source['invoices']}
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
    return {'name': name, 'date_type': date_type, 'invoices': len(source['invoices']),
            'windows_read': source['windows_read'], 'note': 'Private invoice data saved locally; capture may become stale.'}


def review(state, name, limit=100, offset=0, property_id=None, include_amounts=False):
    name = _name(name)
    with _snapshots(_rent_state(state)) as directory:
        path = directory / (name + '.json')
        _private_file(path)
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, encoding='utf-8') as handle:
            capture = json.load(handle)
    if not isinstance(capture, dict) or capture.get('version') != 1:
        raise ValueError('invalid saved invoice snapshot')
    reviewer = _reviewer(capture.get('date_type'))
    result = reviewer(capture.get('invoices'), capture.get('start_date'), capture.get('end_date'),
                      limit, offset, property_id, include_amounts)
    result.update({'snapshot_name': name, 'date_type': capture['date_type'],
                   'lease_id': capture.get('lease_id'), 'baselane_filter_state': capture.get('state_filter'),
                   'windows_read': capture.get('windows_read'), 'capture_started_at': capture.get('capture_started_at'),
                   'capture_finished_at': capture.get('capture_finished_at')})
    result['note'] += ' Saved local capture may be stale; concurrent changes during capture may go undetected.'
    return result


def list_saved(state, limit=100, offset=0):
    return list_snapshots(_rent_state(state), limit, offset)


def delete(state, name, confirm=False):
    return delete_snapshot(_rent_state(state), name, confirm)
