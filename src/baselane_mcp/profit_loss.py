"""Reviewable P&L from explicitly classified Baselane transaction rows."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from baselane_mcp.splitting import _money


def _date(value: Any, *, row=False) -> str:
    if not isinstance(value, str):
        raise ValueError('dates must use YYYY-MM-DD')
    text = value[:10] if row else value
    try:
        if date.fromisoformat(text).isoformat() != text:
            raise ValueError()
    except ValueError as exc:
        raise ValueError('dates must use YYYY-MM-DD') from exc
    if row and len(value) > 10 and value[10] not in ('T', ' '):
        raise ValueError('invalid transaction date')
    return text


def _id(value: Any, *, nullable=False) -> str | None:
    if value is None and nullable:
        return None
    if type(value) not in (str, int) or not str(value).strip():
        raise ValueError('transaction identifiers must be nonempty strings or integers')
    return str(value)


def profit_loss(rows: list[dict[str, Any]], classifications: dict[str, str], start_date: str, end_date: str,
                currency: str, property_id: str | None = None, include_manual: bool = True,
                include_pending: bool = False) -> dict[str, Any]:
    """Build a report from signed amounts; classification is an explicit user decision."""
    start, end = _date(start_date), _date(end_date)
    if start > end:
        raise ValueError('start_date must not follow end_date')
    if (not isinstance(currency, str) or len(currency) != 3 or not currency.isascii()
            or not currency.isalpha() or currency != currency.upper()):
        raise ValueError('currency must be an uppercase three-letter code')
    if type(include_manual) is not bool or type(include_pending) is not bool:
        raise ValueError('include flags must be booleans')
    if property_id is not None and (not isinstance(property_id, str) or not property_id.strip()):
        raise ValueError('property_id must be a nonempty string or null')
    if not isinstance(classifications, dict) or any(
        not isinstance(key, str) or not key.strip() or value not in ('income', 'expense', 'exclude')
        for key, value in classifications.items()
    ):
        raise ValueError('classifications must map category IDs to income, expense, or exclude')
    if not isinstance(rows, list) or len(rows) > 5000:
        raise ValueError('rows must be a list of at most 5000 transactions')
    normalized = {}
    fields = ('id', 'amount', 'date', 'propertyId', 'tagId', 'pending', 'isDeleted', 'isManual', 'isSplit', 'parentId')
    for row in rows:
        if not isinstance(row, dict) or any(field not in row for field in fields):
            raise ValueError('each transaction must include all reporting and split fields')
        ident = _id(row['id'])
        if ident in normalized:
            raise ValueError('duplicate transaction ID')
        if any(type(row[field]) is not bool for field in ('pending', 'isDeleted', 'isManual', 'isSplit')):
            raise ValueError('transaction status and split flags must be booleans')
        normalized[ident] = {'id': ident, 'amount': _money(row['amount']), 'date': _date(row['date'], row=True),
                             'property': _id(row['propertyId'], nullable=True), 'category': _id(row['tagId'], nullable=True),
                             'pending': row['pending'], 'deleted': row['isDeleted'], 'manual': row['isManual'],
                             'split': row['isSplit'], 'parent': _id(row['parentId'], nullable=True)}
    children = defaultdict(list)
    for row in normalized.values():
        if row['deleted']:
            continue
        if row['parent'] is not None:
            parent = normalized.get(row['parent'])
            if not parent or parent['deleted'] or not parent['split'] or parent['parent'] is not None or row['split']:
                raise ValueError('incomplete or invalid split relationship; reconcile the source ledger')
            if row['date'] != parent['date'] or row['pending'] != parent['pending'] or row['manual'] != parent['manual']:
                raise ValueError('split child and parent differ in date or status')
            children[parent['id']].append(row)
    for row in normalized.values():
        if not row['deleted'] and row['split']:
            group = children[row['id']]
            if row['parent'] is not None or len(group) < 2 or sum((child['amount'] for child in group), Decimal(0)) != row['amount']:
                raise ValueError('split children are missing or do not sum to the parent')
    groups = {}
    counts = defaultdict(int)
    for row in normalized.values():
        if row['deleted']:
            counts['deleted'] += 1
            continue
        if row['split']:
            counts['split_parents'] += 1
            continue
        if not start <= row['date'] <= end:
            counts['outside_period'] += 1
            continue
        if property_id is not None and row['property'] != property_id:
            counts['outside_property'] += 1
            continue
        if row['pending'] and not include_pending:
            counts['pending'] += 1
            continue
        if row['manual'] and not include_manual:
            counts['manual'] += 1
            continue
        classification = classifications.get(row['category'], 'unclassified')
        key = (row['property'], row['category'], classification)
        group = groups.setdefault(key, {'property_id': row['property'], 'category_id': row['category'],
                                        'classification': classification, 'amount': Decimal(0), 'transaction_ids': []})
        group['amount'] += row['amount']
        group['transaction_ids'].append(row['id'])
    totals = {kind: sum((g['amount'] for g in groups.values() if g['classification'] == kind), Decimal(0))
              for kind in ('income', 'expense', 'exclude', 'unclassified')}
    unclassified_count = sum(len(g['transaction_ids']) for g in groups.values() if g['classification'] == 'unclassified')
    lines = sorted(groups.values(), key=lambda g: (g['property_id'] or '', g['classification'], g['category_id'] or ''))
    for line in lines:
        line['amount'] = format(line['amount'], '.2f')
    return {'status': 'review_required' if unclassified_count else 'classified', 'start_date': start, 'end_date': end,
            'currency': currency, 'property_id': property_id, 'include_manual': include_manual,
            'include_pending': include_pending, 'income': format(totals['income'], '.2f'),
            'expenses_signed': format(totals['expense'], '.2f'),
            'classified_net': format(totals['income'] + totals['expense'], '.2f'),
            'excluded_signed': format(totals['exclude'], '.2f'),
            'unclassified_signed': format(totals['unclassified'], '.2f'), 'unclassified_count': unclassified_count,
            'lines': lines, 'skipped_counts': dict(counts), 'source_rows': len(rows),
            'note': 'Classifications and single-currency assumption are caller supplied; review completeness, transfers, and accounting treatment.'}
