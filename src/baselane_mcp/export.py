"""Private, lossless export of the visible live transaction snapshot."""
import json
import os
from pathlib import Path

from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.live_reads import read_transactions


def export_transactions(graphql, path: Path, read_parents=None) -> int:
    """Write one complete checked snapshot to a new private JSON file."""
    if not isinstance(path, Path) or not path.is_absolute():
        raise ValueError('export path must be absolute')
    _state_directory(path.parent)
    if os.path.lexists(path):
        raise FileExistsError('export file already exists')
    rows = read_transactions(graphql)
    payload = {'source': 'visible non-deleted Baselane transactions', 'transactions': rows}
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
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(path)
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            fd = -1
            json.dump(payload, handle, ensure_ascii=True, separators=(',', ':'))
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
