"""Read-only duplicate-candidate review of transaction snapshots."""
from collections import defaultdict

from baselane_mcp.service import InconsistentSnapshot, transaction_date
from baselane_mcp.tag_review import _arguments
from baselane_mcp.workflows import _amount


def review_duplicates(rows, start_date, end_date, include_pending=False, limit=100, offset=0):
    start, end = _arguments(start_date, end_date, include_pending, limit, offset)
    if not isinstance(rows, list):
        raise ValueError('rows must be a list of transactions')
    groups = defaultdict(list)
    seen = set()
    for row in rows:
        fields = ('id', 'date', 'amount', 'merchantName', 'bankAccountId', 'pending', 'isSplit', 'isDeleted')
        if (not isinstance(row, dict) or any(field not in row for field in fields)
                or any(type(row[field]) is not bool for field in ('pending', 'isSplit', 'isDeleted'))):
            raise InconsistentSnapshot('transaction response lacks required duplicate review fields')
        ident = row['id']
        if type(ident) not in (str, int) or not str(ident).strip() or str(ident) in seen:
            raise InconsistentSnapshot('missing, invalid or duplicate transaction ID')
        seen.add(str(ident))
        if row['isDeleted'] or row['isSplit'] or (row['pending'] and not include_pending):
            continue
        day = transaction_date(row['date'])
        if not start <= day <= end:
            continue
        merchant, account = row['merchantName'], row['bankAccountId']
        if merchant is not None and not isinstance(merchant, str):
            raise InconsistentSnapshot('invalid merchant name')
        if account is not None and type(account) not in (str, int):
            raise InconsistentSnapshot('invalid account ID')
        merchant = ' '.join((merchant or '').split()).casefold()
        if not merchant:
            continue
        account = str(account).strip() if account is not None else ''
        try:
            amount = _amount(row['amount'])
        except ValueError as exc:
            raise InconsistentSnapshot('invalid transaction amount') from exc
        groups[(day, merchant, account, amount)].append(row)
    matches = [sorted(group, key=lambda row: str(row['id']))
               for group in groups.values() if len(group) > 1]
    matches.sort(key=lambda group: tuple(str(row['id']) for row in group))
    return {'start_date': start_date, 'end_date': end_date, 'include_pending': include_pending,
            'matched_groups': len(matches), 'offset': offset, 'truncated': offset + limit < len(matches),
            'groups': [{'transactions': group} for group in matches[offset:offset + limit]],
            'source_rows': len(rows), 'note': 'Matching rows are candidates, not proof of duplicates. '
            'Missing account IDs are grouped together and may represent different accounts.'}
