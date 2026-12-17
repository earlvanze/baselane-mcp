"""Paginated live transaction reads and cautious transfer reconciliation."""
from datetime import date
from decimal import Decimal

from baselane_mcp.operations import MIN_TRANSACTION_PAGE_SIZE, transactions_query, transfer_candidates, _date
from baselane_mcp.retag import ResponseTooLarge
from baselane_mcp.service import SNAPSHOT_LIMITATION, collect_transactions, InconsistentSnapshot, transaction_date as _transaction_date
from baselane_mcp.transfers import get_transfer_state, list_active_transfer_accounts
from baselane_mcp.workflows import _amount


def read_transactions(graphql, max_rows=None):
    """Fetch visible transactions and reject detectable pagination inconsistencies."""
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
    size = 500
    while True:
        try:
            return collect_transactions(page, page_size=size)
        except ResponseTooLarge:
            if size == MIN_TRANSACTION_PAGE_SIZE:
                raise
            # Page numbers depend on page size, so discard the partial snapshot.
            size = max(MIN_TRANSACTION_PAGE_SIZE, size // 2)


def search_transactions(graphql, *args, **kwargs):
    result = _search_transactions(lambda: read_transactions(graphql), *args, **kwargs)
    result['snapshot_note'] = SNAPSHOT_LIMITATION
    return result


def search_transaction_snapshot(rows, *args, **kwargs):
    """Search supplied rows without asserting snapshot freshness or completeness."""
    def checked_rows():
        if not isinstance(rows, list):
            raise InconsistentSnapshot('transaction snapshot must be an array')
        seen = set()
        for row in rows:
            if (not isinstance(row, dict) or type(row.get('id')) not in (str, int)
                    or not str(row['id']).strip() or str(row['id']) in seen):
                raise InconsistentSnapshot('transaction snapshot has missing, invalid or duplicate IDs')
            seen.add(str(row['id']))
        return rows
    result = _search_transactions(checked_rows, *args, **kwargs)
    result['source'] = 'caller-supplied snapshot; completeness and freshness are not verified'
    return result


def filter_transaction_snapshot_for_export(rows, **filters):
    """Apply the same validated search filters to every matching supplied row."""
    return search_transaction_snapshot(rows, _export_all=True, **filters)['transactions']


def _search_transactions(fetch_rows, start_date=None, end_date=None, account_id=None,
                        property_id=None, category_id=None, pending=None, limit=100, offset=0,
                        missing_property=False, missing_category=False, merchant=None,
                        min_amount=None, max_amount=None, reviewed=None, document_uploaded=None, text=None,
                        _export_all=False):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError('limit must be from 1 to 500')
    if pending is not None and not isinstance(pending, bool):
        raise ValueError('pending must be a boolean or null')
    if any(value is not None and type(value) is not bool for value in (reviewed, document_uploaded)):
        raise ValueError('reviewed and document_uploaded must be booleans or null')
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError('offset must be a nonnegative integer')
    if not isinstance(missing_property, bool) or not isinstance(missing_category, bool):
        raise ValueError('missing_property and missing_category must be booleans')
    if (missing_property and property_id is not None) or (missing_category and category_id is not None):
        raise ValueError('a missing-tag filter cannot be combined with its corresponding ID filter')
    for value in (account_id, property_id, category_id):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError('account, property and category filters must be nonempty strings or null')
    if merchant is not None and (not isinstance(merchant, str) or not merchant.strip()):
        raise ValueError('merchant must be a nonempty string or null')
    if text is not None and (not isinstance(text, str) or not text.strip()):
        raise ValueError('text must be a nonempty string or null')
    bounds = []
    for value in (min_amount, max_amount):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError('amount bounds must be decimal strings or null')
        bounds.append(_amount(value) if value is not None else None)
    minimum, maximum = bounds
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError('min_amount must not exceed max_amount')
    def parse(value):
        if not isinstance(value, str):
            raise ValueError('dates must use YYYY-MM-DD')
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError('dates must use YYYY-MM-DD')
        return parsed
    start = parse(start_date) if start_date is not None else None
    end = parse(end_date) if end_date is not None else None
    if start and end and start > end:
        raise ValueError('start_date must not follow end_date')
    def missing(value):
        return value is None or (isinstance(value, str) and not value.strip())
    rows = fetch_rows()
    matches = []
    for row in rows:
        for enabled, field in ((account_id is not None, 'bankAccountId'),
                               (missing_property or property_id is not None, 'propertyId'),
                               (missing_category or category_id is not None, 'tagId')):
            if enabled and (field not in row or (row[field] is not None and
                    (type(row[field]) not in (str, int)))):
                raise InconsistentSnapshot('transaction response lacks a valid requested identifier field')
        if pending is not None and type(row.get('pending')) is not bool:
            raise InconsistentSnapshot('transaction response lacks a valid pending status')
        for value, field in ((reviewed, 'isReviewedByUser'), (document_uploaded, 'isDocumentUploaded')):
            if value is not None and type(row.get(field)) is not bool:
                raise InconsistentSnapshot('transaction response lacks a valid requested review or document status')
        if merchant is not None and ('merchantName' not in row or not isinstance(row['merchantName'], (str, type(None)))):
            raise InconsistentSnapshot('transaction response lacks a valid merchant name')
        text_values = None
        if text is not None:
            fields = ('merchantName', 'description', 'name', 'note')
            if any(field not in row for field in fields):
                raise InconsistentSnapshot('transaction response lacks valid text fields')
            note = row['note']
            if isinstance(note, dict):
                note = note.get('text')
                if not isinstance(note, str):
                    raise InconsistentSnapshot('transaction response lacks valid text fields')
            text_values = [row['merchantName'], row['description'], row['name'], note]
            if any(not isinstance(value, (str, type(None))) for value in text_values):
                raise InconsistentSnapshot('transaction response lacks valid text fields')
        amount = None
        if minimum is not None or maximum is not None:
            try:
                amount = _amount(row.get('amount'))
            except ValueError as exc:
                raise InconsistentSnapshot('transaction response lacks a valid amount') from exc
        day = _transaction_date(row.get('date')) if start or end else None
        if (start and day < start) or (end and day > end):
            continue
        if any(value is not None and (row[field] is None or str(row[field]) != value)
               for field, value in [('bankAccountId', account_id), ('propertyId', property_id), ('tagId', category_id)]):
            continue
        if pending is not None and row.get('pending') is not pending:
            continue
        if reviewed is not None and row['isReviewedByUser'] is not reviewed:
            continue
        if document_uploaded is not None and row['isDocumentUploaded'] is not document_uploaded:
            continue
        if merchant is not None and merchant.casefold() not in (row['merchantName'] or '').casefold():
            continue
        if text is not None and not any(text.casefold() in (value or '').casefold() for value in text_values):
            continue
        if (minimum is not None and amount < minimum) or (maximum is not None and amount > maximum):
            continue
        if missing_property and not missing(row['propertyId']):
            continue
        if missing_category and not missing(row['tagId']):
            continue
        matches.append(row)
    return {'transactions': matches if _export_all else matches[offset:offset + limit],
            'matched': len(matches), 'offset': offset,
            'truncated': False if _export_all else len(matches) > offset + limit, 'snapshot_total': len(rows)}


def _validate_transfer_review(start_date, end_date, max_lag_days, include_pending, limit, offset):
    start, end = _date(start_date), _date(end_date)
    if start > end:
        raise ValueError('start_date must not follow end_date')
    if type(include_pending) is not bool:
        raise ValueError('include_pending must be a boolean')
    transfer_candidates([], max_lag_days, limit, offset)
    return start, end


def find_live_transfer_candidates(graphql, start_date, end_date, max_lag_days=5,
                                  include_pending=False, limit=100, offset=0):
    """Find possible transfer pairs from one visible transaction snapshot."""
    _validate_transfer_review(start_date, end_date, max_lag_days, include_pending, limit, offset)
    result = review_transfer_snapshot(read_transactions(graphql), start_date, end_date, max_lag_days,
                                      include_pending, limit, offset)
    result['snapshot_note'] = SNAPSHOT_LIMITATION
    return result


def review_transfer_snapshot(snapshot, start_date, end_date, max_lag_days=5,
                             include_pending=False, limit=100, offset=0):
    """Find possible pairs in supplied transaction rows without fetching data."""
    start, end = _validate_transfer_review(start_date, end_date, max_lag_days, include_pending, limit, offset)
    if not isinstance(snapshot, list):
        raise InconsistentSnapshot('transaction snapshot must be an array')
    rows = []
    no_account = 0
    seen = set()
    for row in snapshot:
        if (not isinstance(row, dict) or type(row.get('id')) not in (str, int)
                or not str(row['id']).strip() or str(row['id']) in seen):
            raise InconsistentSnapshot('transaction snapshot has missing, invalid or duplicate IDs')
        seen.add(str(row['id']))
        if any(field not in row for field in ('date', 'amount', 'bankAccountId', 'pending', 'isSplit', 'isDeleted')):
            raise InconsistentSnapshot('transaction response lacks required transfer review fields')
        if any(type(row[field]) is not bool for field in ('pending', 'isSplit', 'isDeleted')):
            raise InconsistentSnapshot('transaction response lacks valid transfer review status')
        if row['isDeleted'] or row['isSplit'] or (row['pending'] and not include_pending):
            continue
        day = _transaction_date(row['date'])
        if not start <= day <= end:
            continue
        account = row['bankAccountId']
        if account is None or (isinstance(account, str) and not account.strip()):
            no_account += 1
            continue
        if type(account) not in (str, int):
            raise InconsistentSnapshot('transaction response has an invalid bank account ID')
        rows.append({'id': str(row['id']), 'account': str(account), 'date': day.isoformat(), 'amount': row['amount']})
    result = transfer_candidates(rows, max_lag_days, limit, offset)
    result.update({'start_date': start_date, 'end_date': end_date, 'include_pending': include_pending,
                   'snapshot_total': len(snapshot), 'rows_reviewed': len(rows), 'rows_without_account': no_account,
                   'note': 'Possible pairs are not proof of transfer; verify account ownership and references independently.'})
    return result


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
    rows = read_transactions(graphql)
    no_account = 0
    for row in rows:
        if any(type(row.get(field)) is not bool for field in ('pending', 'isDeleted')):
            raise InconsistentSnapshot('transaction response lacks valid reconciliation status')
        if row['pending'] or row['isDeleted']:
            continue
        try:
            row_day = _transaction_date(row.get('date'))
        except ValueError as exc:
            raise InconsistentSnapshot('transaction response lacks a valid reconciliation date') from exc
        if abs((row_day - day).days) > max_lag_days:
            continue
        if 'bankAccountId' not in row:
            raise InconsistentSnapshot('transaction response lacks a reconciliation account ID')
        account = row['bankAccountId']
        if account is None or (isinstance(account, str) and not account.strip()):
            no_account += 1
            continue
        if type(account) not in (str, int):
            raise InconsistentSnapshot('transaction response has an invalid reconciliation account ID')
        account = str(account)
        if account not in (source, destination):
            continue
        try:
            row_amount = _amount(row.get('amount'))
        except ValueError as exc:
            raise InconsistentSnapshot('transaction response lacks a valid reconciliation amount') from exc
        if account == source and row_amount == -amount:
            legs['source'].append(row)
        elif account == destination and row_amount == amount:
            legs['destination'].append(row)
    return {'status': 'review_required', 'local_submission_status': state['status'],
            'source_candidates': legs['source'], 'destination_candidates': legs['destination'],
            'snapshot_total': len(rows), 'rows_without_account': no_account,
            'snapshot_note': SNAPSHOT_LIMITATION,
            'note': 'Candidates are not proof of settlement; verify transfer references independently.'}
