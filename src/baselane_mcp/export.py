"""Private, lossless export of the visible live transaction snapshot."""
import json
import os
from pathlib import Path

from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.live_reads import read_transactions


def export_transactions(graphql, path: Path) -> int:
    """Write one complete checked snapshot to a new private JSON file."""
    if not isinstance(path, Path) or not path.is_absolute():
        raise ValueError('export path must be absolute')
    _state_directory(path.parent)
    if os.path.lexists(path):
        raise FileExistsError('export file already exists')
    rows = read_transactions(graphql)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(path)
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            fd = -1
            json.dump({'source': 'visible non-deleted Baselane transactions', 'transactions': rows},
                      handle, ensure_ascii=True, separators=(',', ':'))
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
