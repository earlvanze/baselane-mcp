"""Scoped Baselane GraphQL connector and durable retag receipts.

Credentials come from a private file selected by the operator. They are never
included in tool responses. Transaction reads, retags and splits use a fixed
endpoint that cannot be configured by callers.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import sys
import urllib.error
import urllib.request
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from baselane_mcp.retag import RetagError, ResponseTooLarge, apply, preview, apply_category, preview_category, preview_metadata, apply_note, apply_merchant
from baselane_mcp.retag import preview_review_status, apply_review_status
from baselane_mcp.batch_retag import apply_batch, preview_batch
from baselane_mcp.splitting import apply_split, preview_split
from baselane_mcp.manual_delete import apply_delete, preview_delete
from baselane_mcp.platform_support import locked, windows_private
from baselane_mcp.transfers import BankOtpChallenge, is_bank_otp_challenge

ENDPOINT = 'https://orchestration.baselane.com/graphql'
FIELDS = 'id date amount bankAccountId propertyId tagId pending isDeleted'


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _private_file(path: Path) -> None:
    info = path.lstat()
    private = windows_private(path) if os.name == 'nt' else info.st_uid == os.getuid() and not info.st_mode & 0o077
    if not stat.S_ISREG(info.st_mode) or not private:
        raise RetagError('credential file must be a regular file owned by the operator with mode 0600 or stricter')


def _state_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    private = windows_private(path) if os.name == 'nt' else info.st_uid == os.getuid() and not info.st_mode & 0o077
    if not stat.S_ISDIR(info.st_mode) or not private:
        raise RetagError('state directory must be owned by the operator with mode 0700 or stricter')


@contextmanager
def _read_retag_db(state_dir: Path):
    _state_directory(state_dir)
    path = state_dir / 'retag-receipts.sqlite3'
    lock_path = state_dir / 'retag.lock'
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(lock_path)
        with locked(lock_fd):
            if not path.exists() and not path.is_symlink():
                yield None
            else:
                _private_file(path)
                with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                    yield db
    finally:
        os.close(lock_fd)


def _receipt_select(db: sqlite3.Connection) -> str:
    columns = {row[1] for row in db.execute('PRAGMA table_info(receipts)')}
    return 'transaction_id, digest, status, ' + ('proposal' if 'proposal' in columns else 'NULL')


def _retag_receipt(row: tuple[Any, ...]) -> dict[str, Any]:
    return {'transaction_id': row[0], 'sha256': row[1], 'status': row[2],
            'proposal': json.loads(row[3]) if row[3] is not None else None}


def _read_batches(identifiers, request_batch):
    """Reduce read-only batch size when the connector response is too large."""
    start, size = 0, 5
    while start < len(identifiers):
        batch = identifiers[start:start + size]
        try:
            response = request_batch(batch)
        except ResponseTooLarge:
            if len(batch) == 1:
                raise
            size = max(1, len(batch) // 2)
            continue
        yield batch, response
        start += len(batch)


class Connector:
    def __init__(self, credential_file: Path | None, state_dir: Path, expected_workspace_id: str | None = None, max_response_bytes: int = 2_000_000):
        if (credential_file is not None and not credential_file.is_absolute()) or not state_dir.is_absolute():
            raise RetagError('credential file and state directory must be absolute paths')
        self.credential_file = credential_file
        self.state_dir = state_dir
        if expected_workspace_id is not None and (not isinstance(expected_workspace_id, str) or not expected_workspace_id or expected_workspace_id.strip() != expected_workspace_id):
            raise RetagError('BASELANE_EXPECTED_WORKSPACE_ID must be a nonempty workspace ID without surrounding whitespace')
        self.expected_workspace_id = expected_workspace_id
        if type(max_response_bytes) is not int or not 1 <= max_response_bytes < sys.maxsize:
            raise RetagError('response byte limit must be a positive integer below the platform maximum')
        self.max_response_bytes = max_response_bytes

    @classmethod
    def from_environment(cls) -> Connector:
        credentials = os.environ.get('BASELANE_HEADERS_FILE')
        state = os.environ.get('BASELANE_STATE_DIR')
        if not credentials or not state:
            raise RetagError('set BASELANE_HEADERS_FILE and BASELANE_STATE_DIR to private absolute paths')
        raw_limit = os.environ.get('BASELANE_MAX_RESPONSE_BYTES', '2000000')
        if not re.fullmatch(r'[0-9]{1,19}', raw_limit):
            raise RetagError('BASELANE_MAX_RESPONSE_BYTES must be a positive integer below the platform maximum')
        return cls(Path(credentials), Path(state), os.environ.get('BASELANE_EXPECTED_WORKSPACE_ID'), int(raw_limit))

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.credential_file is None:
            raise RetagError('live requests require configured session headers')
        _private_file(self.credential_file)
        try:
            with self.credential_file.open(encoding='utf-8') as file:
                configured = json.load(file)
            if not isinstance(configured, dict):
                raise ValueError('invalid headers')
            allowed = {'cookie', 'x-firebase-appcheck', 'x-firebase-gmpid', 'authorization'}
            if any(not isinstance(k, str) or k.lower() not in allowed or not isinstance(v, str) or '\n' in v or '\r' in v for k, v in configured.items()):
                raise ValueError('invalid headers')
            headers = {'Content-Type': 'application/json', 'Origin': 'https://app.baselane.com',
                       'Referer': 'https://app.baselane.com/'}
            headers.update(configured)
            payload = dict(payload)
            request_headers = payload.pop('requestHeaders', {})
            request_key = None
            if request_headers:
                if not isinstance(request_headers, dict) or set(request_headers) != {'x-idempotency-key'}:
                    raise ValueError('invalid request headers')
                request_key = str(uuid.UUID(request_headers['x-idempotency-key']))
            opener = urllib.request.build_opener(_NoRedirect())
            if self.expected_workspace_id is not None:
                probe = {'operationName': 'currentWorkspace', 'query': 'query currentWorkspace { currentWorkspace { id } }', 'variables': {}}
                req = urllib.request.Request(ENDPOINT, data=json.dumps(probe).encode(), headers=headers, method='POST')
                with opener.open(req, timeout=30) as response:
                    raw = response.read(2_000_001)
                if len(raw) > 2_000_000:
                    raise RetagError('could not verify the configured Baselane workspace')
                result = json.loads(raw)
                data = result.get('data') if isinstance(result, dict) and not result.get('errors') else None
                workspace = data.get('currentWorkspace') if isinstance(data, dict) else None
                ident = workspace.get('id') if isinstance(workspace, dict) else None
                if type(ident) not in (str, int):
                    raise RetagError('could not verify the configured Baselane workspace')
                if str(ident) != self.expected_workspace_id:
                    raise RetagError('configured Baselane workspace does not match the live session')
            if request_key is not None:
                headers['x-idempotency-key'] = request_key
            req = urllib.request.Request(ENDPOINT, data=json.dumps(payload).encode(), headers=headers, method='POST')
            with opener.open(req, timeout=30) as response:
                raw = response.read(self.max_response_bytes + 1)
            if len(raw) > self.max_response_bytes:
                raise ResponseTooLarge('Baselane response exceeds the configured connector byte limit')
            result = json.loads(raw)
            if payload.get('operationName') == 'createTransfer' and is_bank_otp_challenge(result):
                raise BankOtpChallenge()
            if not isinstance(result, dict):
                raise ValueError('invalid GraphQL response')
            if result.get('errors'):
                raise RetagError('Baselane returned a GraphQL error; response details are withheld')
            return result
        except urllib.error.HTTPError as exc:
            # Do not expose response bodies, headers, URLs, or reason phrases.
            status = exc.code if type(exc.code) is int and 100 <= exc.code <= 599 else None
            raise RetagError(f'Baselane returned HTTP {status}' if status is not None else 'Baselane returned an HTTP error') from None
        except (OSError, ValueError, TypeError, urllib.error.URLError) as exc:
            raise RetagError('Baselane request failed; check the session and connector configuration') from exc

    def read(self, transaction_id: str) -> dict[str, Any]:
        # JSON encoding makes the ID a GraphQL string literal, never query syntax.
        query = 'query RetagRead { transactionById(id: ' + json.dumps(transaction_id) + ') { ' + FIELDS + ' } }'
        result = self._request({'operationName': 'RetagRead', 'query': query, 'variables': {}})
        row = (result.get('data') or {}).get('transactionById')
        if not isinstance(row, dict):
            raise RetagError('transaction not found or read response incomplete')
        return row

    def read_metadata(self, transaction_id: str) -> dict[str, Any]:
        query = 'query MetadataRead { transactionById(id: ' + json.dumps(transaction_id) + ') { ' + FIELDS + ' note merchantName } }'
        result = self._request({'operationName': 'MetadataRead', 'query': query, 'variables': {}})
        row = (result.get('data') or {}).get('transactionById')
        if not isinstance(row, dict):
            raise RetagError('transaction not found or metadata read response incomplete')
        return row

    def read_review_status(self, transaction_id: str) -> dict[str, Any]:
        query = 'query ReviewStatusRead { transactionById(id: ' + json.dumps(transaction_id) + ') { ' + FIELDS + ' isReviewedByUser } }'
        result = self._request({'operationName': 'ReviewStatusRead', 'query': query, 'variables': {}})
        row = (result.get('data') or {}).get('transactionById')
        if not isinstance(row, dict):
            raise RetagError('transaction not found or review status read response incomplete')
        return row

    def read_transactions_by_id(self, transaction_ids: list[str]) -> list[dict[str, Any]]:
        """Fetch requested transactions in order using bounded read-only batches."""
        if (not isinstance(transaction_ids, list) or not transaction_ids
                or any(not isinstance(ident, str) or not ident.strip() for ident in transaction_ids)
                or len(set(transaction_ids)) != len(transaction_ids)):
            raise ValueError('transaction IDs must be distinct nonempty strings')
        fields = FIELDS + ' merchantName note isManual parentId isSplit unitId entityId'
        required = fields.split()
        rows = []
        def fetch(batch):
            selections = ' '.join('t' + str(i) + ': transactionById(id: ' + json.dumps(ident) + ') { ' + fields + ' }'
                                  for i, ident in enumerate(batch))
            return self._request({'operationName': 'TransactionLookup',
                                  'query': 'query TransactionLookup { ' + selections + ' }', 'variables': {}})
        for batch, response in _read_batches(transaction_ids, fetch):
            data = response.get('data')
            if not isinstance(data, dict):
                raise RetagError('transaction lookup response incomplete')
            for i, ident in enumerate(batch):
                alias = 't' + str(i)
                if alias not in data:
                    raise RetagError('transaction lookup response incomplete')
                row = data[alias]
                if row is None:
                    rows.append({'transaction_id': ident, 'status': 'not_found', 'transaction': None})
                elif (not isinstance(row, dict) or any(field not in row for field in required)
                      or type(row['id']) not in (str, int) or str(row['id']) != ident):
                    raise RetagError('transaction lookup response incomplete or mismatched')
                else:
                    rows.append({'transaction_id': ident, 'status': 'found', 'transaction': row})
        return rows

    def read_split_parent(self, transaction_id: str) -> dict[str, Any]:
        fields = FIELDS + ' isManual merchantName note parentId isSplit splitTransactions { id amount date merchantName propertyId tagId parentId isDeleted }'
        query = 'query SplitRead { transactionById(id: ' + json.dumps(transaction_id) + ') { ' + fields + ' } }'
        result = self._request({'operationName': 'SplitRead', 'query': query, 'variables': {}})
        row = (result.get('data') or {}).get('transactionById')
        if not isinstance(row, dict):
            raise RetagError('transaction not found or split read response incomplete')
        return row

    def read_split_parents(self, transaction_ids: list[str]) -> list[dict[str, Any]]:
        """Fetch split parents in bounded read-only GraphQL batches."""
        fields = FIELDS + ' isManual parentId isSplit splitTransactions { id amount date propertyId tagId parentId isDeleted pending }'
        rows = []
        def fetch(batch):
            selections = ' '.join('p' + str(i) + ': transactionById(id: ' + json.dumps(ident) + ') { ' + fields + ' }'
                                  for i, ident in enumerate(batch))
            return self._request({'operationName': 'SplitReportReads',
                                  'query': 'query SplitReportReads { ' + selections + ' }', 'variables': {}})
        for batch, result in _read_batches(transaction_ids, fetch):
            data = result.get('data')
            if not isinstance(data, dict):
                raise RetagError('split parent batch response incomplete')
            for i in range(len(batch)):
                row = data.get('p' + str(i))
                if not isinstance(row, dict):
                    raise RetagError('split parent batch response incomplete')
                children = row.get('splitTransactions')
                if (not isinstance(children, list) or
                        any(not isinstance(child, dict) or type(child.get('isDeleted')) is not bool or
                            (not child['isDeleted'] and type(child.get('pending')) is not bool)
                            for child in children)):
                    raise RetagError('split parent batch response lacks child status')
                rows.append(row)
        return rows

    def preview(self, transaction_id: str, property_id: str, evidence: str) -> dict[str, Any]:
        return preview(self.read, transaction_id, property_id, evidence)

    def apply(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply)

    def preview_category(self, transaction_id: str, category_id: str, evidence: str) -> dict[str, Any]:
        return preview_category(self.read, transaction_id, category_id, evidence)

    def apply_category(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply_category)

    def preview_metadata(self, transaction_id: str, field: str, value: str, evidence: str) -> dict[str, Any]:
        return preview_metadata(self.read_metadata, transaction_id, field, value, evidence)

    def preview_review_status(self, transaction_id: str, reviewed: bool, evidence: str) -> dict[str, Any]:
        return preview_review_status(self.read_review_status, transaction_id, reviewed, evidence)

    def apply_review_status(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply_review_status, self.read_review_status)

    def apply_metadata(self, proposal: dict[str, Any], digest: str, field: str) -> dict[str, Any]:
        if field not in ('note', 'merchantName'):
            raise RetagError('unsupported metadata field')
        return self._apply_with_lock(proposal, digest, apply_note if field == 'note' else apply_merchant, self.read_metadata)

    def preview_batch(self, changes: list[dict[str, str]]) -> dict[str, Any]:
        return preview_batch(self.read, changes)

    def apply_batch(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply_batch)

    def preview_manual_delete(self, transaction_id: str, evidence: str) -> dict[str, Any]:
        return preview_delete(self.read_split_parent, transaction_id, evidence)

    def apply_manual_delete(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply_delete, self.read_split_parent)

    def preview_split(self, transaction_id: str, components: list[dict[str, str]], evidence: str) -> dict[str, Any]:
        return preview_split(self.read_split_parent, transaction_id, components, evidence)

    def apply_split(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply_split, self.read_split_parent)

    def retag_receipts(self, transaction_ids: list[str]) -> dict[str, Any]:
        """Read local receipt states after an interrupted individual or batch call."""
        if (not isinstance(transaction_ids, list) or not 1 <= len(transaction_ids) <= 50
                or any(not isinstance(i, str) or not i.strip() for i in transaction_ids)
                or len(set(transaction_ids)) != len(transaction_ids)):
            raise RetagError('provide 1 to 50 distinct transaction IDs')
        with _read_retag_db(self.state_dir) as db:
            results = []
            for transaction_id in transaction_ids:
                row = db.execute('SELECT ' + _receipt_select(db) + ' FROM receipts WHERE transaction_id=?', (transaction_id,)).fetchone() if db else None
                results.append(_retag_receipt(row) if row else {'transaction_id': transaction_id, 'status': 'not_found'})
            return {'receipts': results}

    def list_retag_receipts(self, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        """List local receipts and retained proposals without querying Baselane."""
        if (isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100
                or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0):
            raise RetagError('limit must be 1 to 100 and offset must be nonnegative')
        with _read_retag_db(self.state_dir) as db:
            if db is None:
                return {'receipts': [], 'offset': offset, 'truncated': False}
            rows = db.execute('SELECT ' + _receipt_select(db) + ' FROM receipts ORDER BY transaction_id LIMIT ? OFFSET ?',
                              (limit + 1, offset)).fetchall()
            return {'receipts': [_retag_receipt(row) for row in rows[:limit]],
                    'offset': offset, 'truncated': len(rows) > limit}

    def resolve_transaction_receipt(self, transaction_id: str, digest: str, outcome: str,
                                    evidence: str, confirm: bool = False) -> dict[str, Any]:
        """Record an investigation of a shared transaction mutation receipt."""
        if confirm is not True:
            raise RetagError('explicit confirmation of this resolution is required')
        if not isinstance(transaction_id, str) or not transaction_id.strip():
            raise RetagError('transaction ID is required')
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise RetagError('sha256 must be a lowercase SHA-256 digest')
        if outcome not in ('verified_applied', 'verified_not_applied'):
            raise RetagError('invalid resolution outcome')
        if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4000:
            raise RetagError('evidence must be a nonempty string of at most 4000 characters')
        _state_directory(self.state_dir)
        path = self.state_dir / 'retag-receipts.sqlite3'
        lock_path = self.state_dir / 'retag.lock'
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            _private_file(lock_path)
            with locked(lock_fd):
                if not path.exists():
                    raise RetagError('receipt not found')
                _private_file(path)
                with closing(sqlite3.connect(path)) as db:
                    db.execute('PRAGMA synchronous=FULL')
                    row = db.execute('SELECT ' + _receipt_select(db) + ' FROM receipts WHERE transaction_id=?', (transaction_id,)).fetchone()
                    if not row or row[1] != digest or row[2] != 'applying':
                        raise RetagError('matching uncertain receipt not found')
                    db.execute('CREATE TABLE IF NOT EXISTS resolutions (transaction_id TEXT NOT NULL, digest TEXT NOT NULL, proposal TEXT, outcome TEXT NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY(transaction_id, digest))')
                    db.execute("INSERT INTO resolutions VALUES (?, ?, ?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))",
                               (transaction_id, digest, row[3], outcome, evidence.strip()))
                    db.execute("UPDATE receipts SET status='resolved' WHERE transaction_id=? AND digest=? AND status='applying'", (transaction_id, digest))
                    db.commit()
        finally:
            os.close(lock_fd)
        return {'transaction_id': transaction_id, 'sha256': digest, 'status': 'resolved', 'outcome': outcome,
                'note': 'Resolution is a user assertion; independently verify the live result before any new action.'}

    def list_transaction_resolutions(self, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise RetagError('limit must be 1 to 100 and offset must be nonnegative')
        with _read_retag_db(self.state_dir) as db:
            if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resolutions'").fetchone():
                return {'resolutions': [], 'offset': offset, 'truncated': False}
            rows = db.execute('SELECT transaction_id, digest, proposal, outcome, evidence, recorded_at FROM resolutions ORDER BY rowid DESC LIMIT ? OFFSET ?', (limit + 1, offset)).fetchall()
            entries = [{'transaction_id': row[0], 'sha256': row[1], 'proposal': json.loads(row[2]) if row[2] is not None else None,
                        'outcome': row[3], 'evidence': row[4], 'recorded_at': row[5]} for row in rows[:limit]]
            return {'resolutions': entries, 'offset': offset, 'truncated': len(rows) > limit}

    def _apply_with_lock(self, proposal: dict[str, Any], digest: str, apply_fn: Any, read_fn: Any = None) -> dict[str, Any]:
        _state_directory(self.state_dir)
        path = self.state_dir / 'retag-receipts.sqlite3'
        if path.exists() or path.is_symlink():
            _private_file(path)
        else:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        lock_path = self.state_dir / 'retag.lock'
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            _private_file(lock_path)
            with locked(lock_fd):
                return self._apply_locked(path, proposal, digest, apply_fn, read_fn or self.read)
        finally:
            os.close(lock_fd)

    def _apply_locked(self, path: Path, proposal: dict[str, Any], digest: str, apply_fn: Any, read_fn: Any) -> dict[str, Any]:
        with closing(sqlite3.connect(path, timeout=30, isolation_level=None)) as db:
            db.execute('PRAGMA synchronous=FULL')
            db.execute('CREATE TABLE IF NOT EXISTS receipts (transaction_id TEXT PRIMARY KEY, digest TEXT NOT NULL, status TEXT NOT NULL)')
            if 'proposal' not in {row[1] for row in db.execute('PRAGMA table_info(receipts)')}:
                db.execute('ALTER TABLE receipts ADD COLUMN proposal TEXT')
            db.execute('CREATE TABLE IF NOT EXISTS resolutions (transaction_id TEXT NOT NULL, digest TEXT NOT NULL, proposal TEXT, outcome TEXT NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY(transaction_id, digest))')
            # The file lock serializes reread through readback across processes.
            # Commit applying before sending, so a crash leaves a hard stop.
            def save(receipt: dict[str, Any]) -> None:
                transaction_id = str(receipt['proposal']['before']['id'])
                if receipt['status'] == 'check':
                    old = db.execute('SELECT status, digest FROM receipts WHERE transaction_id=?', (transaction_id,)).fetchone()
                    if ((old and (old[0] not in ('verified', 'resolved') or old[1] == receipt['sha256'])) or
                            db.execute('SELECT 1 FROM resolutions WHERE transaction_id=? AND digest=?', (transaction_id, receipt['sha256'])).fetchone()):
                        raise RetagError('previous retag is unresolved or already verified; reconcile before retry')
                elif receipt['status'] == 'applying':
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        old = db.execute('SELECT status, digest FROM receipts WHERE transaction_id=?', (transaction_id,)).fetchone()
                        if ((old and (old[0] not in ('verified', 'resolved') or old[1] == receipt['sha256'])) or
                                db.execute('SELECT 1 FROM resolutions WHERE transaction_id=? AND digest=?', (transaction_id, receipt['sha256'])).fetchone()):
                            raise RetagError('previous retag is unresolved or already verified; reconcile before retry')
                        proposal_json = json.dumps(receipt['proposal'], ensure_ascii=True, separators=(',', ':'), allow_nan=False)
                        db.execute('INSERT INTO receipts (transaction_id, digest, status, proposal) VALUES (?, ?, ?, ?) ON CONFLICT(transaction_id) DO UPDATE SET digest=excluded.digest, status=excluded.status, proposal=excluded.proposal',
                                   (transaction_id, receipt['sha256'], 'applying', proposal_json))
                        db.execute('COMMIT')
                    except Exception:
                        db.execute('ROLLBACK')
                        raise
                else:
                    cursor = db.execute("UPDATE receipts SET status='verified' WHERE transaction_id=? AND digest=? AND status='applying'", (transaction_id, receipt['sha256']))
                    if cursor.rowcount != 1:
                        raise RetagError('retag receipt changed unexpectedly')
            return apply_fn(read_fn, self._request, save, proposal, digest)
