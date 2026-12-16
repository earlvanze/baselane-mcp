"""Approval-bound creation of an amount split on an unsplit transaction."""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from baselane_mcp.retag import RetagError, UncertainWrite, _identity
from baselane_mcp.service import transaction_date
from baselane_mcp.workflows import _amount

_MUTATION = '''mutation createOrUpdateSplitTx($parentTransactionId: ID!, $splitType: SplitType!, $transactionSplitInputs: [TransactionSplitInput!]!) {
  createOrUpdateSplitTx(input: {parentTransactionId: $parentTransactionId, transactionSplitInputs: $transactionSplitInputs, splitType: $splitType}) {
    id splitTransactions { id amount date merchantName propertyId tagId parentId isDeleted }
  }
}'''


def _money(value: Any) -> Decimal:
    try:
        amount = _amount(value)
        if abs(amount) > Decimal('1e12') or amount != amount.quantize(Decimal('0.01')):
            raise ValueError()
        return amount
    except (ValueError, InvalidOperation) as exc:
        raise RetagError('amount must be finite, at most two decimals, and within the supported range') from exc


def _date(value: Any) -> str:
    if not isinstance(value, str):
        raise RetagError('transaction date is missing')
    try:
        return transaction_date(value).isoformat()
    except ValueError as exc:
        raise RetagError('transaction date is invalid') from exc


def _parent(row: dict[str, Any], *, unsplit: bool) -> dict[str, Any]:
    identity = _identity(row)
    if any(field not in row for field in ('parentId', 'isSplit', 'splitTransactions', 'merchantName', 'note')):
        raise RetagError('parent readback lacks split fields')
    if row['parentId'] is not None or not isinstance(row['isSplit'], bool) or not isinstance(row['splitTransactions'], list):
        raise RetagError('transaction must be a parent with complete split details')
    if unsplit and (row['isSplit'] or row['splitTransactions']):
        raise RetagError('transaction is already split or has split history')
    identity['amount'] = str(_money(row['amount']).normalize())
    identity['date'] = _date(row['date'])
    identity.update(merchantName=row['merchantName'], note=row['note'], parentId=None,
                    isSplit=row['isSplit'], splitTransactions=row['splitTransactions'])
    return identity


def _digest(proposal: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(proposal, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def preview_split(read: Callable[[str], dict[str, Any]], transaction_id: str,
                  components: list[dict[str, str]], evidence: str) -> dict[str, Any]:
    if not isinstance(transaction_id, str) or not transaction_id.strip() or not isinstance(evidence, str) or not evidence.strip():
        raise RetagError('transaction ID and evidence are required')
    if not isinstance(components, list) or not 2 <= len(components) <= 25:
        raise RetagError('provide between 2 and 25 split components')
    before = _parent(read(transaction_id), unsplit=True)
    if str(before['id']) != transaction_id:
        raise RetagError('transaction identity mismatch')
    parent_amount = _money(before['amount'])
    if not parent_amount:
        raise RetagError('zero-valued transactions cannot be split')
    normalized = []
    total = Decimal(0)
    for component in components:
        if not isinstance(component, dict) or set(component) != {'amount', 'property_id', 'category_id', 'merchant_name'}:
            raise RetagError('each component requires amount, property_id, category_id and merchant_name')
        if any(not isinstance(component[k], str) or not component[k].strip() for k in component):
            raise RetagError('component values must be nonempty strings')
        amount = _money(component['amount'])
        if not amount or (amount > 0) != (parent_amount > 0):
            raise RetagError('component amounts must be nonzero and have the parent sign')
        # JSON emits a number for Baselane's numeric amount input. Reject any
        # value whose decimal representation would change on conversion.
        if Decimal(str(float(amount))) != amount:
            raise RetagError('component amount cannot be represented in the API request')
        total += amount
        normalized.append({'amount': format(amount, '.2f'), 'property_id': component['property_id'],
                           'category_id': component['category_id'], 'merchant_name': component['merchant_name']})
    if total != parent_amount:
        raise RetagError('split components must sum exactly to the parent amount')
    proposal = {'version': 1, 'before': before, 'components': normalized, 'evidence': evidence}
    return {'proposal': proposal, 'sha256': _digest(proposal)}


def _check_children(parent: dict[str, Any], proposal: dict[str, Any]) -> None:
    before = proposal['before']
    after = _parent(parent, unsplit=False)
    if not after['isSplit'] or any(after[k] != before[k] for k in before if k not in ('isSplit', 'splitTransactions')):
        raise ValueError('parent readback changed unexpectedly')
    children = after['splitTransactions']
    if len(children) != len(proposal['components']):
        raise ValueError('split child count mismatch')
    actual = []
    ids = set()
    for child in children:
        if not isinstance(child, dict) or any(k not in child for k in ('id', 'amount', 'date', 'merchantName', 'propertyId', 'tagId', 'parentId', 'isDeleted')):
            raise ValueError('split child incomplete')
        ident = str(child['id'] or '')
        if not ident or ident in ids or child['isDeleted'] is not False or str(child['parentId']) != str(before['id']):
            raise ValueError('invalid split child identity')
        ids.add(ident)
        actual.append((str(_money(child['amount']).normalize()), _date(child['date']), str(child['merchantName']), str(child['propertyId']), str(child['tagId'])))
    expected = [(str(_money(c['amount']).normalize()), before['date'], c['merchant_name'], c['property_id'], c['category_id']) for c in proposal['components']]
    if Counter(actual) != Counter(expected):
        raise ValueError('split children do not match approved components')


def apply_split(read: Callable[[str], dict[str, Any]], send: Callable[[dict[str, Any]], dict[str, Any]],
                save: Callable[[dict[str, Any]], None], proposal: dict[str, Any], digest: str) -> dict[str, Any]:
    try:
        before = proposal['before']
        fresh = preview_split(read, str(before['id']), proposal['components'], proposal['evidence'])
    except (KeyError, TypeError) as exc:
        raise RetagError('invalid split proposal') from exc
    if fresh['proposal'] != proposal or fresh['sha256'] != digest:
        raise RetagError('split preview changed; obtain a new approval')
    save({'status': 'applying', 'sha256': digest, 'proposal': proposal})
    inputs = [{'amount': float(c['amount']), 'date': before['date'], 'propertyId': c['property_id'],
               'tagId': c['category_id'], 'merchantName': c['merchant_name'], 'propertyUnitId': None}
              for c in proposal['components']]
    payload = {'operationName': 'createOrUpdateSplitTx', 'query': _MUTATION,
               'variables': {'parentTransactionId': str(before['id']), 'splitType': 'AMOUNT', 'transactionSplitInputs': inputs}}
    try:
        response = send(payload)
        result = response.get('data', {}).get('createOrUpdateSplitTx') if isinstance(response, dict) and not response.get('errors') else None
        if not isinstance(result, dict) or str(result.get('id')) != str(before['id']):
            raise ValueError('split response was not confirmed')
        after = read(str(before['id']))
        _check_children(after, proposal)
        receipt = {'status': 'verified', 'sha256': digest, 'proposal': proposal, 'after': after}
        save(receipt)
        return receipt
    except Exception as exc:
        raise UncertainWrite('split or readback could not be confirmed; reconcile before retry') from exc
