"""Read-side consistency checks adapted from lofty-cpai-core.

The caller supplies the transport. This module never opens a browser or writes to
Baselane. Transaction records can contain sensitive data; do not log them.
"""
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any

SNAPSHOT_LIMITATION = ('Pagination checks cannot guarantee a complete point-in-time snapshot; '
                       'concurrent ledger changes may go undetected.')


class InconsistentSnapshot(ValueError):
    """A detectable pagination or transaction inconsistency was found."""


def transaction_date(value: Any) -> date:
    """Parse a ledger date or timestamp using its stated calendar date."""
    if not isinstance(value, str):
        raise ValueError('invalid transaction date')
    try:
        if len(value) == 10:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                raise ValueError()
            return parsed
        if len(value) > 10 and value[10] in ('T', ' '):
            if date.fromisoformat(value[:10]).isoformat() != value[:10]:
                raise ValueError()
            return datetime.fromisoformat(value.replace('Z', '+00:00')).date()
    except ValueError as exc:
        raise ValueError('invalid transaction date') from exc
    raise ValueError('invalid transaction date')


def collect_transactions(fetch_page: Callable[[int, int], tuple[list[dict[str, Any]], int]],
                         page_size: int = 500) -> list[dict[str, Any]]:
    """Collect a paginated snapshot, rejecting changed totals and invalid IDs."""
    if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1:
        raise ValueError('page_size must be a positive integer')
    rows: list[dict[str, Any]] = []
    total = None
    page = 1
    while True:
        batch, reported = fetch_page(page, page_size)
        if isinstance(reported, bool) or not isinstance(reported, int) or reported < 0:
            raise InconsistentSnapshot('invalid pagination total')
        if not isinstance(batch, list) or len(batch) > page_size:
            raise InconsistentSnapshot('invalid pagination page')
        if total is None:
            total = reported
        elif reported != total:
            raise InconsistentSnapshot('pagination total changed during read')
        rows.extend(batch)
        if len(rows) > total or (len(rows) < total and len(batch) != page_size):
            raise InconsistentSnapshot('pagination is incomplete or exceeds total')
        if len(rows) == total:
            break
        page += 1
    ids = []
    for row in rows:
        if not isinstance(row, Mapping) or type(row.get('id')) not in (str, int) or not str(row['id']).strip():
            raise InconsistentSnapshot('missing or invalid transaction ID')
        ids.append(str(row['id']))
    if len(set(ids)) != len(ids):
        raise InconsistentSnapshot('duplicate transaction ID')
    return rows
