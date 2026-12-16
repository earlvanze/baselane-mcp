"""Approval-bound removal of an unsplit manual accounting entry."""
import hashlib
import json
from copy import deepcopy

from baselane_mcp.retag import RetagError, UncertainWrite, _identity, _note_text


def _entry(row, deleted=False):
    if not isinstance(row, dict) or row.get('isDeleted') is not deleted:
        raise RetagError('entry deletion state is missing or unexpected')
    identity = _identity(dict(row, isDeleted=False))
    if (row.get('isManual') is not True or identity['bankAccountId'] is not None
            or 'parentId' not in row or row['parentId'] is not None
            or row.get('isSplit') is not False or row.get('splitTransactions') != []):
        raise RetagError('entry must be manual, unlinked to a bank account and without split history')
    if 'note' not in row or 'merchantName' not in row or not isinstance(row['merchantName'], (str, type(None))):
        raise RetagError('entry metadata is incomplete')
    _note_text(row['note'])
    identity.update(isManual=True, parentId=None, isSplit=False, splitTransactions=[],
                    merchantName=row['merchantName'], note=deepcopy(row['note']), isDeleted=deleted)
    return identity


def preview_delete(read, transaction_id, evidence):
    if not all(isinstance(value, str) and value.strip() for value in (transaction_id, evidence)):
        raise RetagError('transaction ID and evidence are required')
    before = _entry(read(transaction_id))
    if str(before['id']) != transaction_id:
        raise RetagError('transaction identity mismatch')
    proposal = {'version': 1, 'action': 'delete_manual_transaction', 'before': before, 'evidence': evidence}
    digest = hashlib.sha256(json.dumps(proposal, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
    return {'proposal': proposal, 'sha256': digest}


def apply_delete(read, send, save, proposal, digest):
    try:
        before = proposal['before']
        fresh = preview_delete(read, str(before['id']), proposal['evidence'])
    except (KeyError, TypeError) as exc:
        raise RetagError('invalid deletion proposal') from exc
    if fresh != {'proposal': proposal, 'sha256': digest}:
        raise RetagError('deletion preview changed; obtain a new approval')
    save({'status': 'applying', 'sha256': digest, 'proposal': proposal})
    payload = {'operationName': 'UpdateTransaction',
               'query': 'mutation UpdateTransaction($input: [UpdateTransaction!]) { updateTransactions(input: $input) { id isDeleted } }',
               'variables': {'input': [{'id': before['id'], 'isDeleted': True, 'isReviewedByUser': True}]}}
    try:
        response = send(payload)
        result = response.get('data', {}).get('updateTransactions') if isinstance(response, dict) and not response.get('errors') else None
        if (not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], dict)
                or str(result[0].get('id')) != str(before['id']) or result[0].get('isDeleted') is not True):
            raise ValueError('deletion response not confirmed')
        after = _entry(read(str(before['id'])), deleted=True)
        if after != dict(before, isDeleted=True):
            raise ValueError('deletion readback does not match approved entry')
        receipt = {'status': 'verified', 'sha256': digest, 'proposal': proposal, 'after': after}
        save(receipt)
        return receipt
    except Exception as exc:
        raise UncertainWrite('deletion or readback could not be confirmed; reconcile before retry') from exc
