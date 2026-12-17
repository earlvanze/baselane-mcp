"""Private named invoice captures for stable offline review."""
from datetime import datetime, timezone
import json
import os
from baselane_mcp.baselane_views import current_workspace, invoices_by_due_date, invoices_by_payment_date
from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.operations import _date
from baselane_mcp.rent_review import review_due_dates, review_payment_dates, review_invoice_aging
from baselane_mcp.saved_snapshots import _name, _snapshots, list_snapshots, delete_snapshot
from baselane_mcp.snapshot_diff import compare_snapshots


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
        workspace_id = str(current_workspace(request)['workspace']['id'])
        source = collector(request, start_date, end_date, lease_id, state_filter)
        if str(current_workspace(request)['workspace']['id']) != workspace_id:
            raise ValueError('workspace changed during invoice capture')
        # Check the data again before creating a durable file.
        reviewer(source['invoices'], start_date, end_date)
        if source['count'] != len(source['invoices']):
            raise ValueError('invoice count does not match returned records')
        capture = {'version': 2, 'workspace_id': workspace_id, 'date_type': date_type, 'start_date': start_date, 'end_date': end_date,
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


def _read_capture(directory, name):
    path = directory / (name + '.json')
    _private_file(path)
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    with os.fdopen(fd, encoding='utf-8') as handle:
        capture = json.load(handle)
    if (not isinstance(capture, dict) or capture.get('version') not in (1, 2)
            or (capture.get('version') == 2 and (not isinstance(capture.get('workspace_id'), str)
                                                  or not capture['workspace_id'].strip()))):
        raise ValueError('invalid saved invoice snapshot')
    return capture


def _load(state, name):
    name = _name(name)
    with _snapshots(_rent_state(state)) as directory:
        return _read_capture(directory, name)


def compare(state, before_name, after_name, limit=100, offset=0, allow_unverified_workspace=False):
    if type(allow_unverified_workspace) is not bool:
        raise ValueError('allow_unverified_workspace must be a boolean')
    compare_snapshots([], [], limit, offset)
    before_name, after_name = _name(before_name), _name(after_name)
    with _snapshots(_rent_state(state)) as directory:
        before = _read_capture(directory, before_name)
        after = _read_capture(directory, after_name)
    scope_keys = ('date_type', 'start_date', 'end_date', 'lease_id', 'state_filter')
    if any(key not in before or key not in after or before[key] != after[key] for key in scope_keys):
        raise ValueError('invoice snapshot scopes must match')
    verified = before.get('version') == 2 and after.get('version') == 2
    if verified and before['workspace_id'] != after['workspace_id']:
        raise ValueError('invoice snapshots belong to different workspaces')
    if not verified and not allow_unverified_workspace:
        raise ValueError('workspace identity is unavailable for an older invoice snapshot; pass allow_unverified_workspace=True only after checking its origin')
    for capture in (before, after):
        _reviewer(capture['date_type'])(capture.get('invoices'), capture['start_date'], capture['end_date'])
    result = compare_snapshots(before['invoices'], after['invoices'], limit, offset)
    for change in result['changes']:
        if 'transaction' in change:
            change['invoice'] = change.pop('transaction')
    result.update({'before_name': before_name, 'after_name': after_name,
                   'scope': {key: before[key] for key in scope_keys},
                   'workspace_verified': verified,
                   'before_capture_finished_at': before.get('capture_finished_at'),
                   'after_capture_finished_at': after.get('capture_finished_at'),
                   'note': 'Captures may be incomplete or stale and can change during collection. '
                           'A missing invoice does not prove deletion or payment.'})
    return result


def _capture_context(result, name, capture):
    result.update({'snapshot_name': name, 'date_type': capture['date_type'],
                   'lease_id': capture.get('lease_id'), 'baselane_filter_state': capture.get('state_filter'),
                   'windows_read': capture.get('windows_read'), 'capture_started_at': capture.get('capture_started_at'),
                   'capture_finished_at': capture.get('capture_finished_at')})
    result['note'] += ' Saved local capture may be stale; concurrent changes during capture may go undetected.'
    return result


def review(state, name, limit=100, offset=0, property_id=None, include_amounts=False, unit_id=None):
    capture = _load(state, name)
    reviewer = _reviewer(capture.get('date_type'))
    result = reviewer(capture.get('invoices'), capture.get('start_date'), capture.get('end_date'),
                      limit, offset, property_id, include_amounts, unit_id)
    return _capture_context(result, name, capture)


def inspect(state, name):
    """Describe a named capture without exposing invoice records."""
    capture = _load(state, name)
    reviewer = _reviewer(capture.get('date_type'))
    result = reviewer(capture.get('invoices'), capture.get('start_date'), capture.get('end_date'), limit=1)
    return {'name': name, 'date_type': capture['date_type'],
            'start_date': capture['start_date'], 'end_date': capture['end_date'],
            'lease_id': capture.get('lease_id'), 'baselane_filter_state': capture.get('state_filter'),
            'invoice_count': result['source_rows'], 'windows_read': capture.get('windows_read'),
            'capture_started_at': capture.get('capture_started_at'),
            'capture_finished_at': capture.get('capture_finished_at'),
            'note': 'Private local capture may be stale or incomplete; collection is not point-in-time.'}


def export_csv(state, name, output_path):
    """Export all captured invoices to a new private spreadsheet file offline."""
    from baselane_mcp.export import snapshot_to_csv
    from pathlib import Path
    if not isinstance(output_path, str) or not Path(output_path).is_absolute():
        raise ValueError('output_path must be an absolute path')
    capture = _load(state, name)
    _reviewer(capture.get('date_type'))(capture.get('invoices'), capture.get('start_date'), capture.get('end_date'), limit=1)
    # Keep the original JSON cells and add the scalar fields users commonly
    # filter on. Reject collisions even when they occur on different rows.
    groups = {
        'propertyUnit': ('unitId', 'unitName', 'propertyId', 'propertyName', 'propertyAddress'),
        'invoiceCharge': ('status', 'paymentDate', 'payoutStatus', 'paymentTriggerType'),
        'lateFeeDetails': ('lateFeeAmount', 'lateFeeCharged'),
    }
    reserved = {f'{group}.{field}' for group, fields in groups.items() for field in fields}
    if any(reserved.intersection(row) for row in capture['invoices']):
        raise ValueError('invoice fields collide with spreadsheet columns')
    rows = []
    for invoice in capture['invoices']:
        row = dict(invoice)
        for group, fields in groups.items():
            nested = invoice.get(group)
            if nested is not None and not isinstance(nested, dict):
                raise ValueError('invoice nested fields must be objects or null')
            if nested is not None:
                for field in fields:
                    if field in nested:
                        row[f'{group}.{field}'] = nested[field]
        rows.append(row)
    count = snapshot_to_csv(rows, Path(output_path))
    return {'snapshot_name': name, 'invoices': count, 'path': output_path,
            'note': 'Private local capture may be stale or incomplete; CSV is not a lossless backup.'}


def review_aging(state, name, as_of_date, states, limit=100, offset=0, property_id=None, include_amounts=False, unit_id=None):
    # Validate request arguments before accessing the capture.
    review_invoice_aging([], as_of_date, states, limit, offset, property_id, include_amounts, unit_id)
    capture = _load(state, name)
    if capture.get('date_type') != 'DUE_DATE':
        raise ValueError('aging requires a due-date invoice snapshot')
    start, end, as_of = _date(capture.get('start_date')), _date(capture.get('end_date')), _date(as_of_date)
    if not start <= as_of <= end:
        raise ValueError('as_of_date must fall within the captured due-date range')
    # Verify the capture still consists of valid, unique invoices within its recorded range.
    review_due_dates(capture.get('invoices'), capture['start_date'], capture['end_date'])
    result = review_invoice_aging(capture['invoices'], as_of_date, states, limit, offset, property_id, include_amounts, unit_id)
    result['due_date_start'] = capture['start_date']
    result['due_date_end'] = capture['end_date']
    result['note'] += ' Invoices due before due_date_start and those without due dates are excluded.'
    return _capture_context(result, name, capture)


def list_saved(state, limit=100, offset=0):
    return list_snapshots(_rent_state(state), limit, offset)


def delete(state, name, confirm=False):
    return delete_snapshot(_rent_state(state), name, confirm)
