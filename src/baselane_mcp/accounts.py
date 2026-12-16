"""Read current bank-account balances without exposing full account numbers."""
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from baselane_mcp.retag import RetagError

_FIELDS = 'id accountName nickName accountNumber institutionName currentBalance availableBalance'
_QUERY = f'query BankBalances {{ bankAccounts {{ {_FIELDS} subAccounts {{ {_FIELDS} }} }} }}'


def list_bank_balances(request: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    response = request({'operationName': 'BankBalances', 'variables': {}, 'query': _QUERY})
    if not isinstance(response, dict) or response.get('errors') or not isinstance(response.get('data'), dict):
        raise RetagError('bank account request failed')
    rows = response['data'].get('bankAccounts')
    if not isinstance(rows, list):
        raise RetagError('bank account response is incomplete')
    # Baselane can return an account both at the top level and under its parent.
    # Retain one record per ID, checking repeated fields before assigning hierarchy.
    indexed = {}
    parents = {}
    required_fields = ('id', 'accountName', 'nickName', 'accountNumber', 'institutionName',
                       'currentBalance', 'availableBalance')
    def add(row):
        if not isinstance(row, dict) or any(key not in row for key in required_fields):
            raise RetagError('bank account response is incomplete')
        ident = row['id']
        if type(ident) not in (str, int) or not str(ident).strip():
            raise RetagError('bank account ID is missing or invalid')
        ident = str(ident)
        values = {key: row[key] for key in required_fields if key != 'id'}
        if ident in indexed and indexed[ident] != values:
            raise RetagError('repeated bank account data is inconsistent')
        indexed[ident] = values
        return ident
    top_ids = set()
    for row in rows:
        ident = add(row)
        if ident in top_ids:
            raise RetagError('bank account ID is duplicated')
        top_ids.add(ident)
        children = row.get('subAccounts')
        if not isinstance(children, list):
            raise RetagError('bank account response is incomplete')
        for child in children:
            child_id = add(child)
            if child_id == ident or child_id in parents:
                raise RetagError('bank account hierarchy is invalid')
            parents[child_id] = ident
    for child in parents:
        visited = set()
        node = child
        while node in parents:
            if node in visited:
                raise RetagError('bank account hierarchy is invalid')
            visited.add(node)
            node = parents[node]
    result = []
    for ident, values in indexed.items():
        row = dict(values, id=ident)
        identifier = row['id']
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
        result.append({'id': str(identifier), 'parent_account_id': parents.get(ident),
                       'account_name': row['accountName'], 'nickname': row['nickName'],
                       'institution_name': row['institutionName'], 'account_number_last4': digits[-4:] or None,
                       'current_balance': balances['currentBalance'], 'available_balance': balances['availableBalance']})
    return {'accounts': result, 'basis': 'current Baselane response; null balances are unavailable'}
