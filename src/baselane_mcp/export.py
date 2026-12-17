"""Private, lossless export of the visible live transaction snapshot."""
import json
import csv
import os
from datetime import datetime, timezone
from pathlib import Path

from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.live_reads import read_transactions
from baselane_mcp.service import SNAPSHOT_LIMITATION


def _spreadsheet_text(value):
    # Guard leading whitespace and control characters as well as direct formulas.
    if value.startswith(('\t', '\r', '\n')) or value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def snapshot_to_csv(rows, path: Path) -> int:
    """Export supplied snapshot rows to a new private spreadsheet-oriented CSV."""
    from baselane_mcp.live_reads import search_transaction_snapshot
    from baselane_mcp.workflows import _amount
    if not isinstance(path, Path) or not path.is_absolute():
        raise ValueError('export path must be absolute')
    # Validate row IDs without relying on or asserting snapshot completeness.
    search_transaction_snapshot(rows, limit=1)
    keys = {key for row in rows for key in row}
    if any(not isinstance(key, str) or not key for key in keys):
        raise ValueError('transaction field names must be nonempty strings')
    fields = sorted(keys)
    headers = [_spreadsheet_text(field) for field in fields]
    if len(set(headers)) != len(headers):
        raise ValueError('transaction field names collide after spreadsheet escaping')
    _state_directory(path.parent)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(path)
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as handle:
            fd = -1
            writer = csv.writer(handle)
            writer.writerow(headers)
            for row in rows:
                values = []
                for field in fields:
                    value = row.get(field)
                    if value is None:
                        cell = ''
                    elif field == 'amount':
                        cell = str(_amount(value))
                    elif isinstance(value, str):
                        cell = _spreadsheet_text(value)
                    else:
                        cell = _spreadsheet_text(json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False))
                    values.append(cell)
                writer.writerow(values)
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
    return len(rows)


def export_transactions(graphql, path: Path, read_parents=None, read_workspace=None) -> int:
    """Write one pagination-checked snapshot to a new private JSON file."""
    if not isinstance(path, Path) or not path.is_absolute():
        raise ValueError('export path must be absolute')
    _state_directory(path.parent)
    if os.path.lexists(path):
        raise FileExistsError('export file already exists')
    started_at = datetime.now(timezone.utc).isoformat()
    workspace_id = str(read_workspace(graphql)['workspace']['id']) if read_workspace else None
    rows = read_transactions(graphql)
    payload = {'source': 'visible non-deleted Baselane transactions', 'snapshot_note': SNAPSHOT_LIMITATION,
               'transactions': rows}
    if read_parents is not None:
        from baselane_mcp.profit_loss import _id
        ids = {_id(row['id']) for row in rows}
        if len(ids) != len(rows):
            raise ValueError('duplicate transaction ID')
        missing = sorted({_id(row['parentId']) for row in rows
                          if row.get('parentId') is not None and _id(row['parentId']) not in ids})
        parents = read_parents(missing) if missing else []
        if (not isinstance(parents, list) or len(parents) != len(missing)
                or any(not isinstance(parent, dict) or _id(parent.get('id')) != ident
                       for ident, parent in zip(missing, parents))):
            raise ValueError('split parent export response is incomplete')
        payload['split_parents'] = parents
    if read_workspace:
        if str(read_workspace(graphql)['workspace']['id']) != workspace_id:
            raise ValueError('workspace changed during transaction capture')
        payload['workspace_id'] = workspace_id
    payload['capture_started_at'] = started_at
    payload['capture_finished_at'] = datetime.now(timezone.utc).isoformat()
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(path)
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            fd = -1
            json.dump(payload, handle, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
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
    return len(rows)
