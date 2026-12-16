"""Offline funds, transfer and retagging review primitives.

No network requests or mutations are performed. Amounts and identifiers are
caller-supplied and may be sensitive.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any
from baselane_mcp.workflows import _amount


def _date(value: Any) -> date:
    if not isinstance(value, str):
        raise ValueError('date must be YYYY-MM-DD')
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError('date must be YYYY-MM-DD') from exc
    if parsed.isoformat() != value:
        raise ValueError('date must be YYYY-MM-DD')
    return parsed


def balance_rollforward(snapshot_date: str, snapshot_balance: str, cutoff: str,
                        movements: list[dict[str, Any]], complete: bool) -> dict[str, Any]:
    """Estimate an end-of-day bank balance from a snapshot and complete dated movements."""
    if complete is not True:
        raise ValueError('a complete movement list must be explicitly confirmed')
    start, end = _date(snapshot_date), _date(cutoff)
    balance = _amount(snapshot_balance)
    if not isinstance(movements, list):
        raise ValueError('movements must be a list')
    seen = set()
    count = 0
    for movement in movements:
        if not isinstance(movement, dict):
            raise ValueError('each movement must be an object')
        ident = movement.get('id')
        if not isinstance(ident, str) or not ident.strip() or ident in seen:
            raise ValueError('movement IDs must be unique nonempty strings')
        seen.add(ident)
        day = _date(movement.get('date'))
        amount = _amount(movement.get('amount'))
        if not isinstance(movement.get('pending'), bool):
            raise ValueError('each movement requires a boolean pending flag')
        if movement['pending']:
            continue
        if min(start, end) < day <= max(start, end):
            balance += amount if end > start else -amount
            count += 1
    return {'cutoff': end.isoformat(), 'balance': str(balance), 'movements_applied': count,
            'basis': 'end-of-day snapshot; supplied posted movements; completeness asserted by caller'}


def transfer_candidates(rows: list[dict[str, Any]], max_lag_days: int = 5) -> dict[str, Any]:
    """List possible transfer counterparts; equal amounts do not prove a transfer."""
    if not isinstance(rows, list) or isinstance(max_lag_days, bool) or not isinstance(max_lag_days, int) or not 0 <= max_lag_days <= 31:
        raise ValueError('rows must be a list and max_lag_days must be 0 to 31')
    normalized = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('each row must be an object')
        ident, account = row.get('id'), row.get('account')
        if not isinstance(ident, str) or not ident.strip() or ident in seen or not isinstance(account, str) or not account.strip():
            raise ValueError('unique row IDs and nonempty accounts are required')
        seen.add(ident)
        normalized.append((ident, account, _date(row.get('date')), _amount(row.get('amount'))))
    candidates = []
    for i, (ident, account, day, amount) in enumerate(normalized):
        if amount == 0:
            continue
        for other_id, other_account, other_day, other_amount in normalized[i + 1:]:
            lag = abs((day - other_day).days)
            if account != other_account and amount == -other_amount and lag <= max_lag_days:
                candidates.append({'row_id': ident, 'counterpart_id': other_id, 'lag_days': lag})
    return {'candidates': candidates, 'status': 'review_required',
            'note': 'Equal and opposite amounts are suggestions; verify independent evidence and avoid reuse.'}


def preview_retag(row: dict[str, Any], new_property_id: str, evidence: str) -> dict[str, Any]:
    """Bind a property-only proposal to the supplied current identity and evidence."""
    if not isinstance(row, dict) or not isinstance(new_property_id, str) or not new_property_id.strip() or not isinstance(evidence, str) or not evidence.strip():
        raise ValueError('row, new property ID and evidence are required')
    for field in ('id', 'date', 'account_id'):
        if not isinstance(row.get(field), str) or not row[field].strip():
            raise ValueError(f'row requires {field}')
    if 'property_id' not in row or not isinstance(row['property_id'], str):
        raise ValueError('row requires current property_id (empty string if unassigned)')
    _date(row['date'])
    amount = _amount(row.get('amount'))
    if new_property_id == row['property_id']:
        raise ValueError('new property is unchanged')
    proposal = {'id': row['id'], 'date': row['date'], 'account_id': row['account_id'],
                'amount': str(amount), 'current_property_id': row['property_id'],
                'new_property_id': new_property_id, 'evidence': evidence}
    digest = hashlib.sha256(json.dumps(proposal, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    return {'status': 'preview_only', 'proposal': proposal, 'sha256': digest}


def transactions_query(page: int, page_size: int = 500) -> dict[str, Any]:
    """Construct the fixed read-only GraphQL transaction query used by the core client."""
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (page, page_size)) or page < 1 or not 1 <= page_size <= 500:
        raise ValueError('page must be positive and page_size must be 1 to 500')
    fields = ('id amount date merchantName description name pending propertyId tagId unitId note bankAccountId isManual '
              'tagIdSource propertyTagIdSource isSplit parentId hidden isDeleted')
    return {'operationName': 'Transactions', 'query': 'query Transactions($input: SortsAndFilters) { transactions(input: $input) { total data { ' + fields + ' } } }',
            'variables': {'input': {'sort': {'field': 'id', 'direction': 'DESC'},
                'filter': {'isHidden': False, 'search': '', 'isDeleted': False}, 'page': page, 'pageLimit': page_size}}}
