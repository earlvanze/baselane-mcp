"""Approval-bound manual accounting entries, with persistent duplicate protection."""
from contextlib import closing
from datetime import date
from decimal import Decimal
import hashlib
import json
import os
import re
import sqlite3
from typing import Any

from baselane_mcp.live_reads import read_transactions
from baselane_mcp.retag import RetagError, UncertainWrite, _note_text
from baselane_mcp.service import transaction_date as parse_transaction_date
from baselane_mcp.splitting import _money
from baselane_mcp.platform_support import locked

_MUTATION = '''mutation createTransaction($merchantName: String!, $note: String!, $tagId: ID, $propertyId: ID, $unitId: ID, $entityId: Int, $date: String!, $bankAccountId: ID, $amount: Float!, $isReviewedByUser: Boolean) {
 createTransaction(input: {merchantName: $merchantName, note: $note, tagId: $tagId, propertyId: $propertyId, unitId: $unitId, entityId: $entityId, date: $date, bankAccountId: $bankAccountId, amount: $amount, isReviewedByUser: $isReviewedByUser}) { id }
}'''


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def preview_manual_transaction(merchant_name: str, amount: str, transaction_date: str, property_id: str,
                               category_id: str, note: str, evidence: str, unit_id: str | None = None,
                               entity_id: int | None = None) -> dict[str, Any]:
    values = (merchant_name, amount, transaction_date, property_id, category_id, note, evidence)
    if any(not isinstance(value, str) or not value.strip() or len(value) > 4000 for value in values):
        raise RetagError('all fields must be nonempty strings of at most 4000 characters')
    if unit_id is not None and (not isinstance(unit_id, str) or not unit_id.strip()
                                or unit_id != unit_id.strip() or len(unit_id) > 4000):
        raise RetagError('unit_id must be a nonempty ID without surrounding whitespace')
    if entity_id is not None and (type(entity_id) is not int or not 1 <= entity_id < 1 << 31):
        raise RetagError('entity_id must be a positive GraphQL integer')
    try:
        if date.fromisoformat(transaction_date).isoformat() != transaction_date:
            raise ValueError()
    except ValueError as exc:
        raise RetagError('date must use YYYY-MM-DD') from exc
    money = _money(amount)
    if not money or Decimal(str(float(money))) != money:
        raise RetagError('amount must be nonzero and representable in the API request')
    proposal = {'version': 1, 'merchant_name': merchant_name, 'amount': format(money, '.2f'),
                'date': transaction_date, 'property_id': property_id, 'category_id': category_id,
                'note': note, 'evidence': evidence, 'bank_account_id': None}
    if unit_id is not None or entity_id is not None:
        proposal.update({'version': 2, 'unit_id': unit_id, 'entity_id': entity_id})
    return {'proposal': proposal, 'sha256': _hash(proposal)}


def _key(proposal):
    # Notes and evidence do not make an otherwise identical entry a new entry.
    return _hash({key: proposal[key] for key in ('merchant_name', 'amount', 'date', 'property_id', 'category_id')})


def _matches(row, proposal):
    required = ('id', 'merchantName', 'amount', 'date', 'propertyId', 'tagId', 'bankAccountId', 'isManual', 'isDeleted')
    if not isinstance(row, dict) or any(k not in row for k in required):
        raise RetagError('transaction snapshot lacks fields needed for duplicate checking')
    if not isinstance(row['isDeleted'], bool) or not isinstance(row['isManual'], bool):
        raise RetagError('transaction snapshot has invalid status fields')
    if row['isDeleted'] or not row['isManual'] or row['bankAccountId'] is not None:
        return False
    try:
        day = parse_transaction_date(row['date']).isoformat()
    except ValueError as exc:
        raise RetagError('transaction snapshot has invalid manual entry date') from exc
    return (row['merchantName'] == proposal['merchant_name'] and day == proposal['date']
            and str(row['propertyId']) == proposal['property_id'] and str(row['tagId']) == proposal['category_id']
            and _money(row['amount']) == Decimal(proposal['amount']))


def _read_one(connector, identifier, extended=False):
    extra = ' unitId entityId' if extended else ''
    query = 'query ManualTransactionRead($id: ID!) { transactionById(id: $id) { id merchantName amount date propertyId tagId bankAccountId isManual isDeleted note' + extra + ' } }'
    response = connector._request({'operationName': 'ManualTransactionRead', 'query': query, 'variables': {'id': identifier}})
    return (response.get('data') or {}).get('transactionById')


def apply_manual_transaction(connector, proposal, digest):
    from baselane_mcp.connector import _private_file, _state_directory
    try:
        basic = {'version', 'merchant_name', 'amount', 'date', 'property_id', 'category_id', 'note', 'evidence', 'bank_account_id'}
        if not isinstance(proposal, dict) or set(proposal) not in (basic, basic | {'unit_id', 'entity_id'}):
            raise ValueError()
        fresh = preview_manual_transaction(proposal['merchant_name'], proposal['amount'], proposal['date'], proposal['property_id'], proposal['category_id'], proposal['note'], proposal['evidence'], proposal.get('unit_id'), proposal.get('entity_id'))
        if fresh['proposal'] != proposal or fresh['sha256'] != digest:
            raise ValueError()
    except (KeyError, TypeError, ValueError) as exc:
        raise RetagError('invalid or changed proposal; obtain a new preview') from exc
    key = _key(proposal)
    _state_directory(connector.state_dir)
    lock_path = connector.state_dir / 'manual-transactions.lock'
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(lock_path)
        with locked(lock_fd):
            path = connector.state_dir / 'manual-transactions.sqlite3'
            if path.exists() or path.is_symlink():
                _private_file(path)
            else:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            with closing(sqlite3.connect(path, timeout=30, isolation_level=None)) as db:
                db.execute('PRAGMA synchronous=FULL')
                db.execute('CREATE TABLE IF NOT EXISTS receipts (entry_key TEXT PRIMARY KEY, digest TEXT NOT NULL, status TEXT NOT NULL, transaction_id TEXT)')
                columns = {row[1] for row in db.execute('PRAGMA table_info(receipts)')}
                if 'proposal_json' not in columns:
                    db.execute('ALTER TABLE receipts ADD COLUMN proposal_json TEXT')
                db.execute('CREATE TABLE IF NOT EXISTS resolutions (entry_key TEXT NOT NULL, digest TEXT NOT NULL, proposal_json TEXT, transaction_id TEXT, outcome TEXT NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY(entry_key, digest))')
                prior = db.execute('SELECT status, digest FROM receipts WHERE entry_key=?', (key,)).fetchone()
                if ((prior and (prior[0] != 'resolved_not_created' or prior[1] == digest)) or
                        db.execute('SELECT 1 FROM resolutions WHERE entry_key=? AND digest=?', (key, digest)).fetchone()):
                    raise RetagError('matching manual entry was already attempted; reconcile before retry')
                if any(_matches(row, proposal) for row in read_transactions(connector._request)):
                    raise RetagError('matching manual entry already exists; review before creating another')
                db.execute('INSERT INTO receipts (entry_key, digest, status, transaction_id, proposal_json) VALUES (?, ?, ?, NULL, ?) ON CONFLICT(entry_key) DO UPDATE SET digest=excluded.digest, status=excluded.status, transaction_id=NULL, proposal_json=excluded.proposal_json',
                           (key, digest, 'applying', json.dumps(proposal, ensure_ascii=False)))
                variables = {'merchantName': proposal['merchant_name'], 'note': proposal['note'], 'tagId': proposal['category_id'],
                             'propertyId': proposal['property_id'], 'unitId': proposal.get('unit_id'), 'entityId': proposal.get('entity_id'), 'date': proposal['date'],
                             'bankAccountId': None, 'amount': float(proposal['amount']), 'isReviewedByUser': True}
                try:
                    response = connector._request({'operationName': 'createTransaction', 'query': _MUTATION, 'variables': variables})
                    result = (response.get('data') or {}).get('createTransaction')
                    identifier = result.get('id') if isinstance(result, dict) else None
                    if type(identifier) not in (str, int) or not str(identifier).strip():
                        raise ValueError('missing created transaction ID')
                    identifier = str(identifier)
                    db.execute('UPDATE receipts SET transaction_id=? WHERE entry_key=?', (identifier, key))
                    row = _read_one(connector, identifier, proposal['version'] == 2)
                    if not _matches(row, proposal) or str(row['id']) != identifier or 'note' not in row or _note_text(row['note']) != proposal['note']:
                        raise ValueError('created entry does not match approval')
                    if proposal.get('unit_id') is not None and (type(row.get('unitId')) not in (str, int)
                            or str(row['unitId']) != proposal['unit_id']):
                        raise ValueError('created entry unit does not match approval')
                    if proposal.get('entity_id') is not None and (type(row.get('entityId')) is not int
                            or row['entityId'] != proposal['entity_id']):
                        raise ValueError('created entry entity does not match approval')
                    db.execute("UPDATE receipts SET status='verified' WHERE entry_key=? AND status='applying'", (key,))
                    return {'status': 'verified', 'sha256': digest, 'transaction': row}
                except Exception as exc:
                    raise UncertainWrite('manual entry or readback could not be confirmed; reconcile before retry') from exc
    finally:
        os.close(lock_fd)


def resolve_manual_receipt(connector, entry_key, digest, outcome, evidence, confirm=False):
    """Record an operator investigation while preserving the original receipt."""
    from baselane_mcp.connector import _private_file, _state_directory
    if confirm is not True:
        raise RetagError('explicit confirmation of this resolution is required')
    if any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value) for value in (entry_key, digest)):
        raise RetagError('entry_key and sha256 must be lowercase SHA-256 digests')
    if outcome not in ('verified_created', 'verified_not_created'):
        raise RetagError('invalid resolution outcome')
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4000:
        raise RetagError('evidence must be a nonempty string of at most 4000 characters')
    _state_directory(connector.state_dir)
    path = connector.state_dir / 'manual-transactions.sqlite3'
    lock_fd = os.open(connector.state_dir / 'manual-transactions.lock', os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(connector.state_dir / 'manual-transactions.lock')
        with locked(lock_fd):
            if not path.exists():
                raise RetagError('receipt not found')
            _private_file(path)
            with closing(sqlite3.connect(path)) as db:
                db.execute('PRAGMA synchronous=FULL')
                columns = {row[1] for row in db.execute('PRAGMA table_info(receipts)')}
                proposal_column = 'proposal_json' if 'proposal_json' in columns else 'NULL'
                row = db.execute('SELECT digest, status, transaction_id, ' + proposal_column + ' FROM receipts WHERE entry_key=?', (entry_key,)).fetchone()
                if row is None or row[0] != digest or row[1] != 'applying':
                    raise RetagError('matching uncertain receipt not found')
                db.execute('CREATE TABLE IF NOT EXISTS resolutions (entry_key TEXT NOT NULL, digest TEXT NOT NULL, proposal_json TEXT, transaction_id TEXT, outcome TEXT NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY(entry_key, digest))')
                db.execute("INSERT INTO resolutions VALUES (?, ?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))", (entry_key, digest, row[3], row[2], outcome, evidence.strip()))
                status = 'resolved_not_created' if outcome == 'verified_not_created' else 'resolved_created'
                db.execute('UPDATE receipts SET status=? WHERE entry_key=? AND digest=? AND status=?', (status, entry_key, digest, 'applying'))
                db.commit()
    finally:
        os.close(lock_fd)
    return {'entry_key': entry_key, 'sha256': digest, 'status': status, 'outcome': outcome,
            'note': 'This is a user assertion, not independent verification. A later action requires a new preview and approval.'}


def list_manual_resolutions(connector, limit=50, offset=0):
    """List archived investigations, including receipts replaced by later attempts."""
    from baselane_mcp.connector import _private_file, _state_directory
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise RetagError('limit must be 1 to 100 and offset must be nonnegative')
    _state_directory(connector.state_dir)
    path = connector.state_dir / 'manual-transactions.sqlite3'
    lock_path = connector.state_dir / 'manual-transactions.lock'
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(lock_path)
        with locked(lock_fd):
            if not path.exists() and not path.is_symlink():
                return {'resolutions': [], 'offset': offset, 'truncated': False}
            _private_file(path)
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resolutions'").fetchone():
                    return {'resolutions': [], 'offset': offset, 'truncated': False}
                rows = db.execute('SELECT entry_key, digest, proposal_json, transaction_id, outcome, evidence, recorded_at FROM resolutions ORDER BY rowid DESC LIMIT ? OFFSET ?', (limit + 1, offset)).fetchall()
            entries = [{'entry_key': r[0], 'sha256': r[1], 'proposal': json.loads(r[2]) if r[2] is not None else None,
                        'transaction_id': r[3], 'outcome': r[4], 'evidence': r[5], 'recorded_at': r[6]} for r in rows[:limit]]
            return {'resolutions': entries, 'offset': offset, 'truncated': len(rows) > limit}
    finally:
        os.close(lock_fd)


def get_manual_receipt(connector, proposal, digest):
    from baselane_mcp.connector import _private_file, _state_directory
    try:
        fresh = preview_manual_transaction(proposal['merchant_name'], proposal['amount'], proposal['date'], proposal['property_id'], proposal['category_id'], proposal['note'], proposal['evidence'], proposal.get('unit_id'), proposal.get('entity_id'))
        if fresh['proposal'] != proposal or fresh['sha256'] != digest:
            raise ValueError()
    except (KeyError, TypeError, ValueError) as exc:
        raise RetagError('invalid or changed proposal') from exc
    _state_directory(connector.state_dir)
    path = connector.state_dir / 'manual-transactions.sqlite3'
    lock_path = connector.state_dir / 'manual-transactions.lock'
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(lock_path)
        with locked(lock_fd):
            if not path.exists() and not path.is_symlink():
                return {'status': 'not_found'}
            _private_file(path)
            key = _key(proposal)
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                row = db.execute('SELECT digest, status, transaction_id FROM receipts WHERE entry_key=? AND digest=?', (key, digest)).fetchone()
                if row is not None:
                    return {'sha256': row[0], 'status': row[1], 'transaction_id': row[2]}
                has_resolutions = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resolutions'").fetchone()
                if has_resolutions:
                    archived = db.execute('SELECT transaction_id, outcome, evidence, recorded_at FROM resolutions WHERE entry_key=? AND digest=?', (key, digest)).fetchone()
                    if archived is not None:
                        if archived[1] not in ('verified_created', 'verified_not_created'):
                            raise RetagError('invalid stored manual resolution')
                        status = 'resolved_created' if archived[1] == 'verified_created' else 'resolved_not_created'
                        return {'sha256': digest, 'status': status, 'transaction_id': archived[0],
                                'outcome': archived[1], 'evidence': archived[2], 'recorded_at': archived[3]}
            return {'status': 'not_found'}
    finally:
        os.close(lock_fd)


def list_manual_receipts(connector, limit=50, offset=0):
    """List local manual-entry receipts without making a network request."""
    from baselane_mcp.connector import _private_file, _state_directory
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise RetagError('limit must be 1 to 100 and offset must be nonnegative')
    _state_directory(connector.state_dir)
    path = connector.state_dir / 'manual-transactions.sqlite3'
    lock_path = connector.state_dir / 'manual-transactions.lock'
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(lock_path)
        with locked(lock_fd):
            if not path.exists() and not path.is_symlink():
                return {'receipts': [], 'total': 0, 'offset': offset, 'truncated': False}
            _private_file(path)
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                columns = {row[1] for row in db.execute('PRAGMA table_info(receipts)')}
                if not {'entry_key', 'digest', 'status', 'transaction_id'} <= columns:
                    raise RetagError('invalid manual receipt database')
                proposal_column = 'proposal_json' if 'proposal_json' in columns else 'NULL'
                total = db.execute('SELECT COUNT(*) FROM receipts').fetchone()[0]
                rows = db.execute('SELECT entry_key, digest, status, transaction_id, ' + proposal_column +
                                  ' FROM receipts ORDER BY entry_key LIMIT ? OFFSET ?', (limit, offset)).fetchall()
            receipts = []
            for key, digest, status, transaction_id, proposal_json in rows:
                try:
                    proposal = json.loads(proposal_json) if proposal_json is not None else None
                    if proposal is not None and (not isinstance(proposal, dict) or _hash(proposal) != digest or _key(proposal) != key):
                        raise ValueError()
                except (ValueError, TypeError, KeyError) as exc:
                    raise RetagError('invalid stored manual receipt') from exc
                receipts.append({'entry_key': key, 'sha256': digest, 'status': status,
                                 'transaction_id': transaction_id, 'proposal': proposal})
            return {'receipts': receipts, 'total': total, 'offset': offset, 'truncated': offset + limit < total}
    finally:
        os.close(lock_fd)
