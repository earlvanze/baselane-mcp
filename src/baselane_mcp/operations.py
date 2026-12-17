"""Offline funds, transfer and retagging review primitives.

No network requests or mutations are performed. Amounts and identifiers are
caller-supplied and may be sensitive.
"""
from __future__ import annotations

import hashlib
import heapq
from bisect import bisect_left, bisect_right
from collections import defaultdict
import json
from datetime import date
from decimal import Context, DecimalException, Inexact, MAX_EMAX, MAX_PREC, MIN_EMIN, Rounded, localcontext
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
    applied = []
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
            applied.append(amount if end > start else amount.copy_negate())
    if applied:
        amounts = [balance, *applied]
        # Allow enough significant digits for every decimal place and any carry.
        lowest_exponent = min(value.as_tuple().exponent for value in amounts)
        highest_adjusted = max(value.adjusted() for value in amounts)
        precision = max(28, highest_adjusted - lowest_exponent + len(str(len(amounts))) + 1)
        if precision > MAX_PREC:
            raise ValueError('amount precision exceeds supported decimal range')
        try:
            context = Context(prec=precision, Emax=MAX_EMAX, Emin=MIN_EMIN)
            context.traps[Inexact] = True
            context.traps[Rounded] = True
            with localcontext(context):
                for amount in applied:
                    balance += amount
        except DecimalException as exc:
            raise ValueError('amount exceeds supported decimal range') from exc
    return {'cutoff': end.isoformat(), 'balance': str(balance), 'movements_applied': len(applied),
            'basis': 'end-of-day snapshot; supplied posted movements; completeness asserted by caller'}


def _other_account_indices(all_rows: list[int], same_account: list[int], start: int):
    """Yield indices at or after start, skipping runs belonging to one account."""
    pos = bisect_left(all_rows, start)
    if not same_account:
        for index in range(pos, len(all_rows)):
            yield all_rows[index]
        return
    while pos < len(all_rows):
        excluded = bisect_left(same_account, all_rows[pos])
        if excluded == len(same_account) or same_account[excluded] != all_rows[pos]:
            yield all_rows[pos]
            pos += 1
            continue
        # A prefix contains only excluded rows iff both lists contain the same
        # number of elements in that interval. Find the first other account.
        if len(all_rows) - pos == len(same_account) - excluded:
            return
        lo, hi = pos + 1, len(all_rows) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            excluded_through = bisect_right(same_account, all_rows[mid]) - excluded
            if excluded_through < mid - pos + 1:
                hi = mid
            else:
                lo = mid + 1
        pos = lo


def transfer_candidates(rows: list[dict[str, Any]], max_lag_days: int = 5,
                        limit: int | None = None, offset: int = 0) -> dict[str, Any]:
    """List possible transfer counterparts; equal amounts do not prove a transfer."""
    if not isinstance(rows, list) or isinstance(max_lag_days, bool) or not isinstance(max_lag_days, int) or not 0 <= max_lag_days <= 31:
        raise ValueError('rows must be a list and max_lag_days must be 0 to 31')
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError('limit must be a positive integer or null')
    if type(offset) is not int or offset < 0:
        raise ValueError('offset must be a nonnegative integer')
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
    # Keep input indices sorted within each amount/day and amount/day/account.
    # This permits counting pairs without materializing every matching pair.
    by_amount = defaultdict(lambda: defaultdict(list))
    by_account = defaultdict(list)
    for index, (_, account, day, amount) in enumerate(normalized):
        if amount:
            ordinal = day.toordinal()
            by_amount[amount][ordinal].append(index)
            by_account[(amount, ordinal, account)].append(index)
    days_by_amount = {amount: sorted(days) for amount, days in by_amount.items()}
    candidates = []
    matched = 0
    for i, (ident, account, day, amount) in enumerate(normalized):
        if not amount:
            continue
        opposite = amount.copy_negate()
        days = days_by_amount.get(opposite, [])
        ordinal = day.toordinal()
        left = bisect_left(days, ordinal - max_lag_days)
        right = bisect_right(days, ordinal + max_lag_days)
        lists = [(by_amount[opposite][d], by_account.get((opposite, d, account), []))
                 for d in days[left:right]]

        def eligible_through(index):
            return sum(bisect_right(all_rows, index) - bisect_right(all_rows, i)
                       - bisect_right(same_account, index) + bisect_right(same_account, i)
                       for all_rows, same_account in lists)

        count = eligible_through(len(normalized) - 1)
        skip = max(0, offset - matched)
        if count > skip and (limit is None or len(candidates) < limit):
            # Locate the first requested candidate without walking earlier pages.
            lo, hi = i + 1, len(normalized) - 1
            while lo < hi:
                mid = (lo + hi) // 2
                if eligible_through(mid) > skip:
                    hi = mid
                else:
                    lo = mid + 1
            streams = [_other_account_indices(all_rows, same_account, lo)
                       for all_rows, same_account in lists]
            indices = heapq.merge(*streams)
        else:
            indices = ()
        for index in indices:
            other_id, _, other_day, _ = normalized[index]
            candidates.append({'row_id': ident, 'counterpart_id': other_id,
                               'lag_days': abs((day - other_day).days)})
            if limit is not None and len(candidates) == limit:
                break
        matched += count
    return {'candidates': candidates, 'matched': matched, 'offset': offset,
            'truncated': offset + len(candidates) < matched, 'status': 'review_required',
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


MIN_TRANSACTION_PAGE_SIZE = 10


def transactions_query(page: int, page_size: int = 500) -> dict[str, Any]:
    """Construct the fixed read-only GraphQL transaction query used by the core client."""
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (page, page_size)) or page < 1 or not MIN_TRANSACTION_PAGE_SIZE <= page_size <= 500:
        raise ValueError('page must be positive and page_size must be 10 to 500')
    fields = ('id amount date time merchantName description name pending propertyId tagId unitId note bankAccountId isManual '
              'tagIdSource propertyTagIdSource tagRuleId propertyRuleId isSplit parentId hidden isDeleted isExternal '
              'isReviewedByUser originalTransaction isDocumentUploaded linkedAssetId linkedLoanId')
    return {'operationName': 'Transactions', 'query': 'query Transactions($input: SortsAndFilters) { transactions(input: $input) { total data { ' + fields + ' } } }',
            'variables': {'input': {'sort': {'field': 'id', 'direction': 'DESC'},
                'filter': {'isHidden': False, 'search': '', 'isDeleted': False}, 'page': page, 'pageLimit': page_size}}}
