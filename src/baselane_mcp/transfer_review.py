"""Advisory warnings for a prepared internal transfer. They never block or approve it."""
from datetime import date, timedelta
from decimal import Decimal

from baselane_mcp.operations import transactions_query
from baselane_mcp.scheduled import list_scheduled_payments
from baselane_mcp.service import transaction_date
from baselane_mcp.workflows import _amount

RECENT_DAYS = 7
PAGE_SIZE = 500


def _scheduled_shortfall(plan, eligibility, graphql):
    source = str(plan['from_transfer_account_id'])
    payments = [p for p in list_scheduled_payments(graphql)['payments'] if p['from_transfer_account_id'] == source]
    left = Decimal(eligibility['available_balance']) - Decimal(plan['amount'])
    total = sum((Decimal(p['amount']) for p in payments), Decimal(0))
    if total <= left:
        return None
    return {'warning': 'scheduled_payments_not_covered', 'balance_after_transfer': f'{left:.2f}',
            'scheduled_total': f'{total:.2f}', 'shortfall': f'{total - left:.2f}',
            'payments': [{k: p[k] for k in ('transfer_id', 'date', 'amount', 'payee')} for p in payments]}


def _recent_legs(graphql, bank_account_id, amount, since, everything=False):
    """Rows for one account with exactly this signed amount since a date, newest first: posted visible ones, or everything."""
    payload = transactions_query(1, PAGE_SIZE)
    payload['variables']['input']['sort'] = {'field': 'date', 'direction': 'DESC'}
    payload['variables']['input']['filter']['bankAccountId'] = str(bank_account_id)
    if everything:  # without these filters Baselane also returns hidden and deleted rows
        for name in ('isHidden', 'isDeleted'):
            del payload['variables']['input']['filter'][name]
    response = graphql(payload)
    data = (response.get('data') or {}).get('transactions') if isinstance(response, dict) and not response.get('errors') else None
    rows = data.get('data') if isinstance(data, dict) else None
    total = data.get('total') if isinstance(data, dict) else None
    if (not isinstance(rows, list) or type(total) is not int or total < len(rows)
            or (total > len(rows) and len(rows) != PAGE_SIZE)
            or any(str(row.get('bankAccountId')) != str(bank_account_id) or type(row.get('pending')) is not bool for row in rows)):
        raise ValueError('transaction response is incomplete')
    days = [transaction_date(row.get('date')) for row in rows]
    if total > len(rows) and min(days) >= since:
        raise ValueError('too many recent transactions to review')
    return [(day, str(row['id'])) for day, row in zip(days, rows)
            if day >= since and (everything or not row['pending']) and _amount(row.get('amount')) == amount]


def _recent_repeat(plan, eligibility, graphql):
    amount = Decimal(plan['amount'])
    # A future-dated plan must still be compared with what moved in the last few days.
    since = min(date.today(), date.fromisoformat(plan['transfer_date'])) - timedelta(days=RECENT_DAYS)
    out = _recent_legs(graphql, eligibility['source']['bank_account_id'], -amount, since)
    into = _recent_legs(graphql, eligibility['destination']['bank_account_id'], amount, since) if out else []
    if not out or not into:
        return None
    return {'warning': 'same_amount_recently_moved', 'amount': plan['amount'], 'since': since.isoformat(),
            'source_transaction_ids': [i for _, i in out], 'destination_transaction_ids': [i for _, i in into]}


def find_possible_matches(plan, eligibility, graphql, challenged_on):
    """IDs of anything that could be this transfer already made. Either side counts, and an incomplete read raises."""
    amount = Decimal(plan['amount'])
    since = min(challenged_on, date.fromisoformat(plan['transfer_date'])) - timedelta(days=1)
    found = [ident for side, signed in (('source', -amount), ('destination', amount))
             for _, ident in _recent_legs(graphql, eligibility[side]['bank_account_id'], signed, since, everything=True)]
    source, destination = str(plan['from_transfer_account_id']), str(plan['to_transfer_account_id'])
    scheduled = ['scheduled:' + p['transfer_id'] for p in list_scheduled_payments(graphql)['payments']
                 if p['from_transfer_account_id'] == source and p['to_transfer_account_id'] in (None, destination)
                 and Decimal(p['amount']) == amount]
    return found + scheduled


def review_transfer(plan, eligibility, graphql):
    """Warn about uncovered scheduled payments and a matching recent transfer."""
    warnings, unavailable = [], []
    for name, check in (('scheduled_payments', _scheduled_shortfall), ('recent_transfers', _recent_repeat)):
        try:
            found = check(plan, eligibility, graphql)
        except Exception:  # advisory only: say it was not checked rather than fail the eligibility result
            unavailable.append(name)
            continue
        if found:
            warnings.append(found)
    return {'warnings': warnings, 'not_checked': unavailable,
            'note': 'Advisory. No warning does not mean the transfer is safe; expected deposits and pending activity are ignored.'}
