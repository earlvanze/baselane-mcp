"""Reviewable P&L from explicitly classified Baselane transaction rows."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from baselane_mcp.splitting import _money
from baselane_mcp.service import transaction_date


def _date(value: Any, *, row=False) -> str:
    if not isinstance(value, str):
        raise ValueError('dates must use YYYY-MM-DD')
    if row:
        return transaction_date(value).isoformat()
    text = value
    try:
        if date.fromisoformat(text).isoformat() != text:
            raise ValueError()
    except ValueError as exc:
        raise ValueError('dates must use YYYY-MM-DD') from exc
    return text


def _id(value: Any, *, nullable=False) -> str | None:
    if value is None and nullable:
        return None
    if type(value) not in (str, int) or not str(value).strip():
        raise ValueError('transaction identifiers must be nonempty strings or integers')
    return str(value)


def reconcile_live_split_parents(rows, read_parents):
    """Verify omitted split parents against their authoritative child lists."""
    by_id = {_id(row['id']): row for row in rows}
    if len(by_id) != len(rows):
        raise ValueError('duplicate transaction ID')
    groups = defaultdict(list)
    for row in rows:
        parent_id = _id(row.get('parentId'), nullable=True)
        if parent_id is not None and parent_id not in by_id and row.get('isDeleted') is False:
            groups[parent_id].append(row)
    parents = []
    parent_ids = list(groups)
    fetched = read_parents(parent_ids) if parent_ids else []
    if not isinstance(fetched, list) or len(fetched) != len(parent_ids):
        raise ValueError('split parent batch response is incomplete')
    for parent_id, parent in zip(parent_ids, fetched):
        children = groups[parent_id]
        if not isinstance(parent, dict) or _id(parent.get('id')) != parent_id:
            raise ValueError('split parent response does not match the requested transaction')
        remote_children = parent.get('splitTransactions')
        if not isinstance(remote_children, list) or any(not isinstance(child, dict) or type(child.get('isDeleted')) is not bool for child in remote_children):
            raise ValueError('split parent response has an incomplete child list')
        remote = {}
        for child in remote_children:
            if child['isDeleted']:
                continue
            child_id = _id(child.get('id'))
            if child_id in remote:
                raise ValueError('duplicate split child ID')
            remote[child_id] = child
        if set(remote) != {_id(child['id']) for child in children}:
            raise ValueError('split child list differs from the visible snapshot')
        for child in children:
            current = remote[_id(child['id'])]
            try:
                matches = (_money(current['amount']) == _money(child['amount'])
                           and _date(current['date'], row=True) == _date(child['date'], row=True)
                           and ('pending' not in current or
                                (type(current['pending']) is bool and current['pending'] == child['pending']))
                           and all(_id(current[field], nullable=True) == _id(child[field], nullable=True)
                                   for field in ('parentId', 'propertyId', 'tagId')))
            except KeyError as exc:
                raise ValueError('split child response is incomplete') from exc
            if not matches:
                raise ValueError('split child changed since the visible snapshot')
        parents.append(parent)
    return rows + parents


def report_snapshot(snapshot, read_parents, classifications, start_date, end_date, currency,
                    property_id=None, include_manual=True, include_pending=False):
    """Report splits touching a period, using a supplied parent reader."""
    profit_loss([], classifications, start_date, end_date, currency, property_id, include_manual, include_pending)
    if not isinstance(snapshot, list) or any(not isinstance(row, dict) for row in snapshot):
        raise ValueError('snapshot must be a list of transactions')
    in_period = [row for row in snapshot if start_date <= _date(row.get('date'), row=True) <= end_date]
    split_ids = {_id(row['parentId']) for row in in_period if row.get('parentId') is not None}
    split_ids.update(_id(row.get('id')) for row in in_period if row.get('isSplit') is True)
    rows = [row for row in snapshot if start_date <= _date(row.get('date'), row=True) <= end_date
            or _id(row.get('id')) in split_ids
            or (row.get('parentId') is not None and _id(row['parentId']) in split_ids)]
    original_rows = len(rows)
    rows = reconcile_live_split_parents(rows, read_parents)
    result = profit_loss(rows, classifications, start_date, end_date, currency, property_id, include_manual, include_pending)
    result['source_rows'] = len(snapshot)
    result['reconciled_parent_count'] = len(rows) - original_rows
    result['reconciled_parents_without_child_pending_status'] = sum(
        any(not child['isDeleted'] and 'pending' not in child for child in parent['splitTransactions'])
        for parent in rows[original_rows:]
    )
    outside_period = len(snapshot) - len(in_period)
    if outside_period:
        result['skipped_counts']['outside_period'] = outside_period
    return result


def report_saved_snapshot(ledger, classifications, start_date, end_date, currency,
                          property_id=None, include_manual=True, include_pending=False):
    """Report a saved export, requiring split parents where reconciliation needs them."""
    if not isinstance(ledger, dict) or not isinstance(ledger.get('transactions'), list):
        raise ValueError('ledger JSON must contain a transactions array')
    parents = ledger.get('split_parents', [])
    if not isinstance(parents, list) or any(not isinstance(parent, dict) for parent in parents):
        raise ValueError('split_parents must be an array of objects')
    indexed = {_id(parent.get('id')): parent for parent in parents}
    if len(indexed) != len(parents):
        raise ValueError('duplicate split parent ID')
    def read_parents(ids):
        if any(ident not in indexed for ident in ids):
            raise ValueError('snapshot lacks split parent data; save or export another snapshot with split parents')
        return [indexed[ident] for ident in ids]
    return report_snapshot(ledger['transactions'], read_parents, classifications, start_date, end_date,
                           currency, property_id, include_manual, include_pending)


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
    if not isinstance(rows, list):
        raise ValueError('rows must be a list of transactions')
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
            if row['pending'] != parent['pending']:
                raise ValueError('split child and parent differ in pending status')
            # Baselane can mark an allocation manual even when its source is a bank transaction.
            # The parent's source controls whether the split is a manual entry.
            row['manual'] = parent['manual']
            children[parent['id']].append(row)
    for row in normalized.values():
        if not row['deleted'] and row['split']:
            group = children[row['id']]
            if row['parent'] is not None or not group or sum((child['amount'] for child in group), Decimal(0)) != row['amount']:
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
