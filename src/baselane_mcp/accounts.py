"""Read current bank-account balances without exposing full account numbers."""
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from baselane_mcp.retag import RetagError

_QUERY = ('query BankBalances { bankAccounts { id accountName nickName accountNumber '
          'institutionName currentBalance availableBalance } }')


def list_bank_balances(request: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    response = request({'operationName': 'BankBalances', 'variables': {}, 'query': _QUERY})
    if not isinstance(response, dict) or response.get('errors') or not isinstance(response.get('data'), dict):
        raise RetagError('bank account request failed')
    rows = response['data'].get('bankAccounts')
    if not isinstance(rows, list):
        raise RetagError('bank account response is incomplete')
    result = []
    seen = set()
    for row in rows:
        required = ('id', 'accountName', 'nickName', 'accountNumber', 'institutionName',
                    'currentBalance', 'availableBalance')
        if not isinstance(row, dict) or any(key not in row for key in required):
            raise RetagError('bank account response is incomplete')
        identifier = row['id']
        if type(identifier) not in (str, int) or not str(identifier).strip() or str(identifier) in seen:
            raise RetagError('bank account ID is missing or duplicated')
        seen.add(str(identifier))
        if any(value is not None and not isinstance(value, str) for value in
               (row['accountName'], row['nickName'], row['accountNumber'], row['institutionName'])):
            raise RetagError('bank account metadata is invalid')
        balances = {}
        for field in ('currentBalance', 'availableBalance'):
            value = row[field]
            if value is None:
                balances[field] = None
                continue
            if isinstance(value, bool) or not isinstance(value, (str, int, float)):
                raise RetagError('bank account balance is invalid')
            try:
                amount = Decimal(str(value))
                if not amount.is_finite():
                    raise ValueError()
                balances[field] = format(amount, 'f')
            except (InvalidOperation, ValueError):
                raise RetagError('bank account balance is invalid') from None
        digits = ''.join(c for c in (row['accountNumber'] or '') if c.isascii() and c.isdecimal())
        result.append({'id': str(identifier), 'account_name': row['accountName'], 'nickname': row['nickName'],
                       'institution_name': row['institutionName'], 'account_number_last4': digits[-4:] or None,
                       'current_balance': balances['currentBalance'], 'available_balance': balances['availableBalance']})
    return {'accounts': result, 'basis': 'current Baselane response; null balances are unavailable'}
