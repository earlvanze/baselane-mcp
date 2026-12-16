"""Offline, operator-neutral ledger review and monthly accrual previews.

These functions consume caller-supplied data; they never access Baselane or write
files. Adapted in part from lofty-cpai-core's monthly accrual planner.
"""
from __future__ import annotations

import calendar
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any

MONTH = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')


def _month(value: Any) -> str:
    if not isinstance(value, str) or not MONTH.fullmatch(value) or value.startswith('0000'):
        raise ValueError('month must be YYYY-MM')
    return value


def _amount(value: Any) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError('amount must be a finite decimal')
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('amount must be a finite decimal') from exc
    if not amount.is_finite():
        raise ValueError('amount must be a finite decimal')
    return amount


def review_ledger(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Flag missing tags, duplicate IDs and invalid amounts in supplied export rows.

    This is a review aid, not proof of completeness or incorrect classification.
    Rows are identified by their one-based input position without exposing notes.
    """
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('rows must be a list of objects')
    findings: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for index, row in enumerate(rows, 1):
        ident = str(row.get('BaselaneId') or '').strip()
        if not ident:
            findings.append({'row': index, 'issue': 'missing_id'})
        elif ident in seen:
            findings.append({'row': index, 'issue': 'duplicate_id', 'first_row': seen[ident]})
        else:
            seen[ident] = index
        for field in ('Property', 'Category'):
            if not str(row.get(field) or '').strip():
                findings.append({'row': index, 'issue': 'missing_' + field.lower()})
        try:
            _amount(row.get('Amount'))
        except ValueError:
            findings.append({'row': index, 'issue': 'invalid_amount'})
    return {'rows_reviewed': len(rows), 'findings': findings}


def plan_monthly_accruals(config: dict[str, Any], rows: list[dict[str, Any]], month: str) -> dict[str, Any]:
    """Prepare manual accrual rows without submitting them or changing data.

    Existing ledger notes use MARKER|kind|property|YYYY-MM|amount. Reconcile
    the plan against current ledger state before taking any separate action.
    """
    month = _month(month)
    if not isinstance(config, dict) or not isinstance(config.get('templates'), list):
        raise ValueError('config.templates must be a list')
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('rows must be a list of objects')
    posting_day = config.get('posting_day', 28)
    if isinstance(posting_day, bool) or not isinstance(posting_day, int) or not 1 <= posting_day <= 31:
        raise ValueError('posting_day must be an integer from 1 to 31')
    booked = {}
    booked_identities = {}
    for row in rows:
        if any(field not in row for field in ('Notes', 'Amount', 'Property')):
            raise ValueError('ledger rows require Notes, Amount and Property fields')
        note = row['Notes']
        if isinstance(note, dict):
            note = note.get('text')
            if not isinstance(note, str):
                raise ValueError('ledger note object must contain text')
        if not isinstance(note, (str, type(None))):
            raise ValueError('ledger note must be text, null or a note object')
        parts = (note or '').split(' | ', 1)[0].split('|')
        if len(parts) >= 4 and parts[3] == month:
            key = tuple(parts[:3])
            if key in booked or len(parts) < 5:
                raise ValueError('duplicate or malformed accrual marker in ledger')
            marked_amount = _amount(parts[4])
            if row.get('Property') != parts[2] or _amount(row.get('Amount')) != -marked_amount:
                raise ValueError('ledger row conflicts with its accrual marker')
            booked[key] = marked_amount
            booked_identities.setdefault((parts[2], parts[1]), set()).add(key)
    active = set()
    planned = []
    for index, template in enumerate(config['templates']):
        if not isinstance(template, dict):
            raise ValueError(f'template {index} must be an object')
        values = {}
        for field in ('property', 'kind', 'label', 'category', 'marker'):
            value = template.get(field)
            if not isinstance(value, str) or not value.strip() or '|' in value:
                raise ValueError(f'template {index}: {field} must be nonempty and contain no pipe')
            values[field] = value.strip()
        start = _month(template.get('effective_from_month'))
        end = _month(template['effective_through_month']) if template.get('effective_through_month') else None
        if end and end < start:
            raise ValueError(f'template {index}: effective range is reversed')
        amount = _amount(template.get('amount'))
        if amount <= 0 or amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) != amount:
            raise ValueError(f'template {index}: amount must be positive with at most two decimal places')
        if not start <= month or (end and month > end):
            continue
        key = (values['marker'], values['kind'], values['property'])
        # Different markers for the same property/kind are also overlapping plans.
        identity = (values['property'], values['kind'])
        if identity in active:
            raise ValueError(f'template {index}: overlapping active property and kind')
        active.add(identity)
        if booked_identities.get(identity, set()) - {key}:
            raise ValueError(f'template {index}: existing accrual uses a different marker for this property and kind')
        if key in booked:
            if booked[key] != amount:
                raise ValueError(f'template {index}: ledger marker amount differs from template')
            continue
        year, number = map(int, month.split('-'))
        posting = date(year, number, min(posting_day, calendar.monthrange(year, number)[1])).isoformat()
        amount_text = format(amount, '.2f')
        label = f"{values['label']} | {values['property']} | {month}"
        planned.append({'Account': str(config.get('account') or ''), 'Date': posting, 'Merchant': label,
                        'Description': label, 'Amount': '-' + amount_text, 'Type': 'Operating Expenses',
                        'Category': values['category'], 'Sub-category': str(template.get('sub_category') or ''),
                        'Property': values['property'],
                        'Notes': f"{values['marker']}|{values['kind']}|{values['property']}|{month}|{amount_text} | Monthly accrual entry. Accounting/manual accrual only, no bank transfer."})
    return {'month': month, 'status': 'review' if planned else 'none_missing', 'rows': planned}
