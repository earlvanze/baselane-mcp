"""Paginated live transaction reads and cautious transfer reconciliation."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from baselane_mcp.operations import transactions_query
from baselane_mcp.service import collect_transactions, InconsistentSnapshot
from baselane_mcp.transfers import get_transfer_state, list_active_transfer_accounts


def _transaction_date(value):
    """Use the calendar date supplied by the ledger, without timezone conversion."""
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


def read_transactions(graphql, max_rows=None):
    """Fetch all visible transactions, or fail if the snapshot is incomplete."""
    if max_rows is not None and (isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1):
        raise ValueError('max_rows must be a positive integer or null')
    def page(number, size):
        response = graphql(transactions_query(number, size))
        if response.get('errors'):
            raise InconsistentSnapshot('transaction query returned errors')
        data = (response.get('data') or {}).get('transactions')
        if not isinstance(data, dict):
            raise InconsistentSnapshot('transaction response is incomplete')
        total = data.get('total')
        if max_rows is not None and isinstance(total, int) and not isinstance(total, bool) and total > max_rows:
            raise InconsistentSnapshot('transaction snapshot exceeds configured limit')
        return data.get('data'), total
    return collect_transactions(page, page_size=500)


def search_transactions(graphql, start_date=None, end_date=None, account_id=None,
                        property_id=None, category_id=None, pending=None, limit=100, offset=0,
                        missing_property=False, missing_category=False):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError('limit must be from 1 to 500')
    if pending is not None and not isinstance(pending, bool):
        raise ValueError('pending must be a boolean or null')
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError('offset must be a nonnegative integer')
    if not isinstance(missing_property, bool) or not isinstance(missing_category, bool):
        raise ValueError('missing_property and missing_category must be booleans')
    if (missing_property and property_id is not None) or (missing_category and category_id is not None):
        raise ValueError('a missing-tag filter cannot be combined with its corresponding ID filter')
    def parse(value):
        if not isinstance(value, str):
            raise ValueError('dates must use YYYY-MM-DD')
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError('dates must use YYYY-MM-DD')
        return parsed
    start = parse(start_date) if start_date else None
    end = parse(end_date) if end_date else None
    if start and end and start > end:
        raise ValueError('start_date must not follow end_date')
    def missing(value):
        return value is None or (isinstance(value, str) and not value.strip())
    rows = read_transactions(graphql)
    matches = []
    for row in rows:
        for enabled, field in ((missing_property, 'propertyId'), (missing_category, 'tagId')):
            if enabled and field not in row:
                raise InconsistentSnapshot('transaction response lacks a requested tag field')
        day = _transaction_date(row.get('date')) if start or end else None
        if (start and day < start) or (end and day > end):
            continue
        if any(value is not None and str(row.get(field)) != str(value)
               for field, value in [('bankAccountId', account_id), ('propertyId', property_id), ('tagId', category_id)]):
            continue
        if pending is not None and row.get('pending') is not pending:
            continue
        if missing_property and not missing(row['propertyId']):
            continue
        if missing_category and not missing(row['tagId']):
            continue
        matches.append(row)
    return {'transactions': matches[offset:offset + limit], 'matched': len(matches), 'offset': offset,
            'truncated': len(matches) > offset + limit, 'snapshot_total': len(rows)}


def reconcile_transfer(graphql, state_path, confirmation_token, max_lag_days=7):
    """Find candidate posted ledger legs; never change a transfer receipt."""
    if isinstance(max_lag_days, bool) or not isinstance(max_lag_days, int) or not 0 <= max_lag_days <= 31:
        raise ValueError('max_lag_days must be from 0 to 31')
    state = get_transfer_state(confirmation_token=confirmation_token, state_path=state_path)
    plan = state.get('plan')
    if not isinstance(plan, dict):
        raise ValueError('no local transfer plan is available for this token')
    accounts = list_active_transfer_accounts(graphql)
    def bank_id(transfer_id):
        candidates = [str(x['bank_account_id']) for x in accounts
                      if str(x.get('transfer_account_id')) == str(transfer_id) and x.get('bank_account_id') is not None]
        if len(candidates) != 1:
            raise ValueError('cannot uniquely map a transfer account to a bank account')
        return candidates[0]
    source = bank_id(plan['from_transfer_account_id'])
    destination = bank_id(plan['to_transfer_account_id'])
    if source == destination:
        raise ValueError('source and destination bank accounts must differ')
    amount = Decimal(plan['amount'])
    day = date.fromisoformat(plan['transfer_date'])
    legs = {'source': [], 'destination': []}
    for row in read_transactions(graphql):
        if row.get('pending') is not False or row.get('isDeleted') is not False:
            continue
        try:
            row_day = _transaction_date(row['date'])
            row_amount = Decimal(str(row['amount']))
        except (KeyError, TypeError, ValueError, InvalidOperation):
            continue
        if not row_amount.is_finite() or abs((row_day - day).days) > max_lag_days:
            continue
        account = str(row.get('bankAccountId'))
        if account == source and row_amount == -amount:
            legs['source'].append(row)
        elif account == destination and row_amount == amount:
            legs['destination'].append(row)
    return {'status': 'review_required', 'local_submission_status': state['status'],
            'source_candidates': legs['source'], 'destination_candidates': legs['destination'],
            'note': 'Candidates are not proof of settlement; verify transfer references independently.'}
