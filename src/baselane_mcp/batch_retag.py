"""Preview and apply bounded, individually verified retag batches."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Callable

from baselane_mcp.retag import RetagError, UncertainWrite, apply, apply_category, preview, preview_category

MAX_BATCH_SIZE = 50
_KINDS = {'property': (preview, apply, 'new_property_id'),
          'category': (preview_category, apply_category, 'new_category_id')}


def _digest(proposal: dict[str, Any]) -> str:
    try:
        raw = json.dumps(proposal, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()
    except (TypeError, ValueError) as exc:
        raise RetagError('invalid batch proposal') from exc
    return hashlib.sha256(raw).hexdigest()


def preview_batch(read: Callable[[str], dict[str, Any]], changes: list[dict[str, str]]) -> dict[str, Any]:
    """Prepare ordered property/category changes; each transaction appears once."""
    if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_BATCH_SIZE:
        raise RetagError(f'batch must contain between 1 and {MAX_BATCH_SIZE} changes')
    ids: set[str] = set()
    items = []
    for change in changes:
        if not isinstance(change, dict) or set(change) != {'kind', 'transaction_id', 'target_id', 'evidence'}:
            raise RetagError('each change requires kind, transaction_id, target_id and evidence')
        kind, transaction_id = change['kind'], change['transaction_id']
        if not isinstance(kind, str) or kind not in _KINDS or not isinstance(transaction_id, str) or not transaction_id.strip():
            raise RetagError('invalid change kind or transaction ID')
        if transaction_id in ids:
            raise RetagError('a transaction may appear only once in a batch')
        ids.add(transaction_id)
        item = _KINDS[kind][0](read, transaction_id, change['target_id'], change['evidence'])
        items.append({'kind': kind, **item})
    proposal = {'version': 1, 'items': items}
    return {'proposal': proposal, 'sha256': _digest(proposal)}


def apply_batch(read: Callable[[str], dict[str, Any]], send: Callable[[dict[str, Any]], dict[str, Any]],
                save: Callable[[dict[str, Any]], None], proposal: dict[str, Any], digest: str) -> dict[str, Any]:
    """Preflight every item under one lock, then stop on the first failure.

    The save callback supports a read-only ``check`` status, in addition to the
    single-retag receipt states. Each write still has its own durable receipt.
    """
    if not isinstance(proposal, dict) or set(proposal) != {'version', 'items'} or proposal['version'] != 1:
        raise RetagError('invalid batch proposal')
    items = proposal['items']
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH_SIZE or _digest(proposal) != digest:
        raise RetagError('invalid batch digest or size')
    ids: set[str] = set()
    for item in items:
        try:
            if not isinstance(item, dict) or set(item) != {'kind', 'proposal', 'sha256'}:
                raise RetagError('invalid batch item')
            kind = item['kind']
            if not isinstance(kind, str) or kind not in _KINDS:
                raise RetagError('invalid batch kind')
            single = item['proposal']
            transaction_id = str(single['before']['id'])
            if transaction_id in ids:
                raise RetagError('duplicate transaction in batch')
            ids.add(transaction_id)
            preview_fn, _, field = _KINDS[kind]
            actual = preview_fn(read, transaction_id, single[field], single['evidence'])
            if actual != {'proposal': single, 'sha256': item['sha256']}:
                raise RetagError('batch preview changed; obtain a new approval')
            save({'status': 'check', 'proposal': single, 'sha256': item['sha256']})
        except (KeyError, TypeError) as exc:
            raise RetagError('invalid batch item') from exc

    results = []
    for index, item in enumerate(items):
        transaction_id = str(item['proposal']['before']['id'])
        try:
            receipt = _KINDS[item['kind']][1](read, send, save, item['proposal'], item['sha256'])
            results.append({'transaction_id': transaction_id, 'status': 'verified', 'receipt': receipt})
        except Exception as exc:
            status = 'uncertain' if isinstance(exc, UncertainWrite) else 'not_submitted'
            results.append({'transaction_id': transaction_id, 'status': status})
            results.extend({'transaction_id': str(rest['proposal']['before']['id']), 'status': 'not_submitted'}
                           for rest in items[index + 1:])
            return {'status': 'halted', 'results': results,
                    'message': 'Batch stopped; independently reconcile any uncertain write before retrying.'}
    return {'status': 'verified', 'results': results}
