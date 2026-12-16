"""Guarded property-retag workflow for an operator-supplied Baselane connector.

The connector supplies read/write and durable receipt callbacks. It must serialize
operations for the same transaction across processes and persist receipts before
returning. Do not retry an uncertain submission without independent reconciliation.
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any, Callable

from baselane_mcp.workflows import _amount


class RetagError(RuntimeError):
    pass


class ResponseTooLarge(RetagError):
    """The connector response exceeded its byte limit."""


class UncertainWrite(RetagError):
    """The request may have been submitted; reconcile before any retry."""


def _note_text(value: Any) -> str | None:
    if isinstance(value, dict):
        value = value.get('text')
        if not isinstance(value, str):
            raise RetagError('transaction readback lacks valid note text')
    if not isinstance(value, (str, type(None))):
        raise RetagError('transaction readback lacks valid note text')
    return value


def _identity(row: dict[str, Any], extra_field: str | None = None) -> dict[str, Any]:
    required = ('id', 'date', 'amount', 'bankAccountId', 'propertyId', 'tagId', 'pending', 'isDeleted')
    if not isinstance(row, dict) or any(key not in row for key in required):
        raise RetagError('transaction readback lacks required fields')
    if row['pending'] is not False or row['isDeleted'] is not False:
        raise RetagError('pending or deleted transaction cannot be retagged')
    if not str(row['id'] or '') or not str(row['date'] or ''):
        raise RetagError('transaction lacks identity')
    out = {k: row[k] for k in required}
    if extra_field in ('note', 'merchantName'):
        if extra_field not in row:
            raise RetagError('transaction readback lacks valid metadata')
        if extra_field == 'note':
            _note_text(row[extra_field])
        elif not isinstance(row[extra_field], (str, type(None))):
            raise RetagError('transaction readback lacks valid metadata')
        out[extra_field] = deepcopy(row[extra_field])
    elif extra_field == 'isReviewedByUser':
        if type(row.get(extra_field)) is not bool:
            raise RetagError('transaction readback lacks valid review status')
        out[extra_field] = row[extra_field]
    out['amount'] = str(_amount(row['amount']).normalize())
    return out


def preview(read: Callable[[str], dict[str, Any]], transaction_id: str,
            property_id: str, evidence: str) -> dict[str, Any]:
    return _preview(read, transaction_id, property_id, evidence, 'propertyId', 'new_property_id')


def preview_category(read: Callable[[str], dict[str, Any]], transaction_id: str,
                     category_id: str, evidence: str) -> dict[str, Any]:
    return _preview(read, transaction_id, category_id, evidence, 'tagId', 'new_category_id')


def preview_metadata(read: Callable[[str], dict[str, Any]], transaction_id: str,
                     field: str, value: str, evidence: str) -> dict[str, Any]:
    if field not in ('note', 'merchantName'):
        raise RetagError('unsupported metadata field')
    return _preview(read, transaction_id, value, evidence, field, 'new_value')


def preview_review_status(read, transaction_id, reviewed, evidence):
    return _preview(read, transaction_id, reviewed, evidence, 'isReviewedByUser', 'reviewed')


def _preview(read: Callable[[str], dict[str, Any]], transaction_id: str,
             target_id: str, evidence: str, field: str, proposal_field: str) -> dict[str, Any]:
    valid_target = (type(target_id) is bool if field == 'isReviewedByUser' else
                    isinstance(target_id, str) and (field == 'note' or bool(target_id.strip())))
    if not all(isinstance(s, str) and s.strip() for s in (transaction_id, evidence)) or not valid_target:
        raise RetagError('transaction ID, target ID and evidence are required')
    before = _identity(read(transaction_id), field)
    current_value = _note_text(before[field]) if field == 'note' else before[field]
    if str(before['id']) != transaction_id or current_value == target_id or (field in ('propertyId', 'tagId') and str(before[field] or '') == target_id):
        raise RetagError('transaction identity mismatch or target unchanged')
    proposal = {'before': before, proposal_field: target_id, 'evidence': evidence}
    digest = hashlib.sha256(json.dumps(proposal, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    return {'proposal': proposal, 'sha256': digest}


def apply(read: Callable[[str], dict[str, Any]], send: Callable[[dict[str, Any]], dict[str, Any]],
          save_receipt: Callable[[dict[str, Any]], None], proposal: dict[str, Any], digest: str) -> dict[str, Any]:
    """Apply exactly one property change using a connector with an external exclusive lock.

    save_receipt must durably persist state and reject an existing applying/unknown
    receipt; it is called before the request. Connector failures are uncertain.
    """
    return _apply(read, send, save_receipt, proposal, digest, 'propertyId', 'new_property_id')


def apply_category(read: Callable[[str], dict[str, Any]], send: Callable[[dict[str, Any]], dict[str, Any]],
                   save_receipt: Callable[[dict[str, Any]], None], proposal: dict[str, Any], digest: str) -> dict[str, Any]:
    return _apply(read, send, save_receipt, proposal, digest, 'tagId', 'new_category_id')


def apply_note(read, send, save_receipt, proposal, digest):
    return _apply(read, send, save_receipt, proposal, digest, 'note', 'new_value')


def apply_merchant(read, send, save_receipt, proposal, digest):
    return _apply(read, send, save_receipt, proposal, digest, 'merchantName', 'new_value')


def apply_review_status(read, send, save_receipt, proposal, digest):
    return _apply(read, send, save_receipt, proposal, digest, 'isReviewedByUser', 'reviewed')


def _apply(read: Callable[[str], dict[str, Any]], send: Callable[[dict[str, Any]], dict[str, Any]],
           save_receipt: Callable[[dict[str, Any]], None], proposal: dict[str, Any], digest: str,
           field: str, proposal_field: str) -> dict[str, Any]:
    try:
        before = proposal['before']
        current_preview = _preview(read, str(before['id']), proposal[proposal_field], proposal['evidence'], field, proposal_field)
    except (KeyError, TypeError) as exc:
        raise RetagError('invalid proposal') from exc
    if current_preview['proposal'] != proposal or current_preview['sha256'] != digest:
        raise RetagError('preview changed; obtain a new approval')
    receipt = {'status': 'applying', 'sha256': digest, 'proposal': proposal}
    save_receipt(receipt)
    payload = {'operationName': 'UpdateTransaction', 'variables': {'input': [
        {'id': before['id'], field: proposal[proposal_field]}]},
        'query': 'mutation UpdateTransaction($input: [UpdateTransaction!]) { updateTransactions(input: $input) { id } }'}
    try:
        response = send(payload)
        changed = response.get('data', {}).get('updateTransactions') if isinstance(response, dict) and not response.get('errors') else None
        if not isinstance(changed, list) or len(changed) != 1 or str(changed[0].get('id')) != str(before['id']):
            raise ValueError('mutation response was not confirmed')
        after = _identity(read(str(before['id'])), field)
        expected = dict(before, **{field: proposal[proposal_field]})
        field_matches = (_note_text(after[field]) == expected[field] if field == 'note' else
                         after[field] == expected[field] if field in ('merchantName', 'isReviewedByUser')
                         else str(after[field]) == str(expected[field]))
        if not field_matches or any(after[k] != expected[k] for k in before if k != field):
            raise ValueError('transaction readback does not match the proposal')
        receipt = {'status': 'verified', 'sha256': digest, 'proposal': proposal, 'after': after}
        save_receipt(receipt)
        return receipt
    except Exception as exc:
        # The durable applying receipt remains a hard stop, including when a final
        # receipt write fails after the remote mutation succeeded.
        raise UncertainWrite('mutation or readback could not be confirmed; reconcile before retry') from exc
