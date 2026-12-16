"""Read-only review of missing property and category tags."""
from datetime import date
from typing import Any

from baselane_mcp.service import InconsistentSnapshot, transaction_date


def _arguments(start_date: str, end_date: str, include_pending: bool, limit: int, offset: int) -> tuple[date, date]:
    def parse(value: str) -> date:
        if not isinstance(value, str):
            raise ValueError('dates must use YYYY-MM-DD')
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                raise ValueError()
            return parsed
        except ValueError as exc:
            raise ValueError('dates must use YYYY-MM-DD') from exc

    start, end = parse(start_date), parse(end_date)
    if start > end:
        raise ValueError('start_date must not follow end_date')
    if type(include_pending) is not bool:
        raise ValueError('include_pending must be a boolean')
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('limit must be from 1 to 500')
    if type(offset) is not int or offset < 0:
        raise ValueError('offset must be a nonnegative integer')
    return start, end


def review_tags(rows: list[dict[str, Any]], start_date: str, end_date: str,
                include_pending: bool = False, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Find missing tags on visible transactions, excluding split parents."""
    start, end = _arguments(start_date, end_date, include_pending, limit, offset)
    if not isinstance(rows, list):
        raise ValueError('rows must be a list of transactions')
    candidates = []
    seen = set()
    counts = {'missing_property': 0, 'missing_category': 0, 'missing_both': 0}
    for row in rows:
        if (not isinstance(row, dict) or any(field not in row for field in
                ('id', 'date', 'propertyId', 'tagId', 'pending', 'isSplit', 'isDeleted'))
                or any(type(row[field]) is not bool for field in ('pending', 'isSplit', 'isDeleted'))):
            raise InconsistentSnapshot('transaction response lacks required review fields')
        identifier = row['id']
        if type(identifier) not in (str, int) or not str(identifier).strip() or str(identifier) in seen:
            raise InconsistentSnapshot('missing, invalid or duplicate transaction ID')
        seen.add(str(identifier))
        if row['isDeleted'] or row['isSplit'] or (row['pending'] and not include_pending):
            continue
        day = transaction_date(row['date'])
        if not start <= day <= end:
            continue
        def missing(value: Any) -> bool:
            if value is None:
                return True
            if type(value) not in (str, int):
                raise InconsistentSnapshot('invalid transaction tag identifier')
            return not str(value).strip()
        property_missing = missing(row['propertyId'])
        category_missing = missing(row['tagId'])
        if not (property_missing or category_missing):
            continue
        counts['missing_property'] += property_missing
        counts['missing_category'] += category_missing
        counts['missing_both'] += property_missing and category_missing
        candidates.append({'transaction': row, 'missing_property': property_missing,
                           'missing_category': category_missing})
    candidates.sort(key=lambda item: str(item['transaction']['id']))
    return {'start_date': start_date, 'end_date': end_date, 'include_pending': include_pending,
            'counts': counts, 'matched': len(candidates), 'offset': offset,
            'truncated': offset + limit < len(candidates), 'candidates': candidates[offset:offset + limit],
            'source_rows': len(rows),
            'note': 'Deleted rows and split parents excluded. Missing tags are review candidates, not necessarily errors.'}
