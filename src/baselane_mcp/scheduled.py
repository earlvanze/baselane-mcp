"""Read-only list of scheduled payments, with a per-account funding check."""
from datetime import date
from decimal import Decimal, InvalidOperation

from baselane_mcp.transfers import list_active_transfer_accounts

# Payee account and routing numbers are available from this query and deliberately not requested.
SCHEDULED_PAYMENTS_QUERY = """
query GetScheduledPayments($input: TransferQueryOption) {
  scheduledPayments(input: $input) {
    transferId
    recurringPaymentId
    name
    amount
    transferDate
    transferType
    totalNumberOfPayments
    totalProcessedTransfers
    invitationPending
    recurrencePattern { type interval }
    paymentMethodType
    toTransferAccountId
  }
}
"""

SCHEDULED_PAYMENT_SOURCE_QUERY = """
query scheduledOneTimePaymentDetails($transferId: ID) {
  scheduledOneTimePaymentDetails(transferId: $transferId) {
    id
    status
    amount
    transferDate
    fromTransferAccountId
    fromTransferAccount { id name }
  }
}
"""

NOTE = ('Read-only. A recurring payment shows only its next occurrence. The funding check subtracts scheduled payments '
        'from the current available balance and ignores expected deposits, other pending activity and fees.')


class IncompleteScheduledPayments(RuntimeError):
    pass


def _data(graphql, operation, query, variables, field):
    response = graphql({'operationName': operation, 'variables': variables, 'query': query})
    if not isinstance(response, dict) or response.get('errors'):
        raise IncompleteScheduledPayments(f'{operation} returned errors')
    value = (response.get('data') or {}).get(field)
    if value is None:
        raise IncompleteScheduledPayments(f'{operation} returned no {field}')
    return value


def _money(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        amount = None
    if isinstance(value, bool) or amount is None or not amount.is_finite():
        raise IncompleteScheduledPayments('a scheduled payment or balance has an invalid amount')
    return amount


def _day(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise IncompleteScheduledPayments('a scheduled payment has an invalid date') from None


def list_scheduled_payments(graphql, through_date=None):
    """List scheduled payments and flag paying accounts that cannot cover them."""
    end = None
    if through_date is not None:
        if not isinstance(through_date, str):
            raise ValueError('through_date must use YYYY-MM-DD')
        end = date.fromisoformat(through_date)
        if end.isoformat() != through_date:
            raise ValueError('through_date must use YYYY-MM-DD')
    rows = _data(graphql, 'GetScheduledPayments', SCHEDULED_PAYMENTS_QUERY,
                 {'input': {'filter': {'includeInvitationPending': True}}}, 'scheduledPayments')
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise IncompleteScheduledPayments('scheduled payment response is incomplete')
    payments, seen = [], set()
    for row in rows:
        day = _day(row.get('transferDate'))
        if end and day > end:
            continue
        transfer_id = str(row.get('transferId') or '')
        if not transfer_id or transfer_id in seen:
            raise IncompleteScheduledPayments('a scheduled payment has a missing or duplicate ID')
        seen.add(transfer_id)
        amount = _money(row.get('amount'))
        detail = _data(graphql, 'scheduledOneTimePaymentDetails', SCHEDULED_PAYMENT_SOURCE_QUERY,
                       {'transferId': transfer_id}, 'scheduledOneTimePaymentDetails')
        source = detail.get('fromTransferAccount') or {}
        source_id = detail.get('fromTransferAccountId') or source.get('id')
        if (str(detail.get('id')) != transfer_id or _money(detail.get('amount')) != amount
                or _day(detail.get('transferDate')) != day or not source_id):
            raise IncompleteScheduledPayments('scheduled payment details do not match the list; try again')
        recurring = row.get('recurringPaymentId') is not None
        payments.append({
            'transfer_id': transfer_id, 'date': day.isoformat(), 'amount': f'{amount:.2f}', 'payee': row.get('name'),
            'status': detail.get('status'), 'method': row.get('paymentMethodType'),
            'from_transfer_account_id': str(source_id), 'from_account': source.get('name'),
            'to_transfer_account_id': str(row['toTransferAccountId']) if row.get('toTransferAccountId') else None,
            'recurring_payment_id': str(row['recurringPaymentId']) if recurring else None,
            'recurrence': row.get('recurrencePattern') if recurring else None,
            'payments_processed': row.get('totalProcessedTransfers') if recurring else None,
            'payments_total': (row.get('totalNumberOfPayments') or None) if recurring else None,
            'invitation_pending': bool(row.get('invitationPending'))})
    payments.sort(key=lambda item: (item['date'], int(item['transfer_id']) if item['transfer_id'].isdigit() else 0))
    paying = {item['from_transfer_account_id'] for item in payments}
    balances = {str(a['transfer_account_id']): _money(a['available_balance'])
                for a in (list_active_transfer_accounts(graphql) if paying else [])
                if str(a['transfer_account_id']) in paying and a.get('available_balance') is not None}
    funding = {}
    for item in payments:
        key = item['from_transfer_account_id']
        entry = funding.setdefault(key, {'from_transfer_account_id': key, 'from_account': item['from_account'],
                                         'total': Decimal(0), 'first_short_date': None})
        entry['total'] += Decimal(item['amount'])
        available = balances.get(key)
        if available is not None and entry['total'] > available and entry['first_short_date'] is None:
            entry['first_short_date'] = item['date']
    accounts = []
    for key, entry in funding.items():
        available, total = balances.get(key), entry.pop('total')
        accounts.append({**entry, 'available_balance': None if available is None else f'{available:.2f}',
                         'scheduled_total': f'{total:.2f}',
                         'shortfall': None if available is None else f'{max(total - available, Decimal(0)):.2f}'})
    return {'through_date': through_date, 'count': len(payments), 'payments': payments, 'accounts': accounts, 'note': NOTE}
