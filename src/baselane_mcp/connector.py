"""Scoped Baselane GraphQL connector and durable retag receipts.

Credentials come from a private file selected by the operator. They are never
included in tool responses. Transaction reads, retags and splits use a fixed
endpoint that cannot be configured by callers.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from baselane_mcp.retag import RetagError, apply, preview, apply_category, preview_category
from baselane_mcp.batch_retag import apply_batch, preview_batch
from baselane_mcp.splitting import apply_split, preview_split
from baselane_mcp.platform_support import locked, windows_private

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


class Connector:
    def __init__(self, credential_file: Path, state_dir: Path):
        if not credential_file.is_absolute() or not state_dir.is_absolute():
            raise RetagError('credential file and state directory must be absolute paths')
        self.credential_file = credential_file
        self.state_dir = state_dir

    @classmethod
    def from_environment(cls) -> Connector:
        credentials = os.environ.get('BASELANE_HEADERS_FILE')
        state = os.environ.get('BASELANE_STATE_DIR')
        if not credentials or not state:
            raise RetagError('set BASELANE_HEADERS_FILE and BASELANE_STATE_DIR to private absolute paths')
        return cls(Path(credentials), Path(state))

    def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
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
            if request_headers:
                if not isinstance(request_headers, dict) or set(request_headers) != {'x-idempotency-key'}:
                    raise ValueError('invalid request headers')
                key = str(uuid.UUID(request_headers['x-idempotency-key']))
                headers['x-idempotency-key'] = key
            req = urllib.request.Request(ENDPOINT, data=json.dumps(payload).encode(), headers=headers, method='POST')
            opener = urllib.request.build_opener(_NoRedirect())
            with opener.open(req, timeout=30) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError('response too large')
            result = json.loads(raw)
            if not isinstance(result, dict) or result.get('errors'):
                raise ValueError('GraphQL request failed')
            return result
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

    def read_split_parent(self, transaction_id: str) -> dict[str, Any]:
        fields = FIELDS + ' merchantName note parentId isSplit splitTransactions { id amount date merchantName propertyId tagId parentId isDeleted }'
        query = 'query SplitRead { transactionById(id: ' + json.dumps(transaction_id) + ') { ' + fields + ' } }'
        result = self._request({'operationName': 'SplitRead', 'query': query, 'variables': {}})
        row = (result.get('data') or {}).get('transactionById')
        if not isinstance(row, dict):
            raise RetagError('transaction not found or split read response incomplete')
        return row

    def preview(self, transaction_id: str, property_id: str, evidence: str) -> dict[str, Any]:
        return preview(self.read, transaction_id, property_id, evidence)

    def apply(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply)

    def preview_category(self, transaction_id: str, category_id: str, evidence: str) -> dict[str, Any]:
        return preview_category(self.read, transaction_id, category_id, evidence)

    def apply_category(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply_category)

    def preview_batch(self, changes: list[dict[str, str]]) -> dict[str, Any]:
        return preview_batch(self.read, changes)

    def apply_batch(self, proposal: dict[str, Any], digest: str) -> dict[str, Any]:
        return self._apply_with_lock(proposal, digest, apply_batch)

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
        _state_directory(self.state_dir)
        path = self.state_dir / 'retag-receipts.sqlite3'
        lock_path = self.state_dir / 'retag.lock'
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            _private_file(lock_path)
            with locked(lock_fd):
                if not path.exists() and not path.is_symlink():
                    return {'receipts': [{'transaction_id': i, 'status': 'not_found'} for i in transaction_ids]}
                _private_file(path)
                with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                    results = []
                    for transaction_id in transaction_ids:
                        row = db.execute('SELECT digest, status FROM receipts WHERE transaction_id=?', (transaction_id,)).fetchone()
                        results.append({'transaction_id': transaction_id, 'sha256': row[0], 'status': row[1]} if row
                                       else {'transaction_id': transaction_id, 'status': 'not_found'})
                    return {'receipts': results}
        finally:
            os.close(lock_fd)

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
            # The file lock serializes reread through readback across processes.
            # Commit applying before sending, so a crash leaves a hard stop.
            def save(receipt: dict[str, Any]) -> None:
                transaction_id = str(receipt['proposal']['before']['id'])
                if receipt['status'] == 'check':
                    old = db.execute('SELECT status, digest FROM receipts WHERE transaction_id=?', (transaction_id,)).fetchone()
                    if old and (old[0] != 'verified' or old[1] == receipt['sha256']):
                        raise RetagError('previous retag is unresolved or already verified; reconcile before retry')
                elif receipt['status'] == 'applying':
                    db.execute('BEGIN IMMEDIATE')
                    try:
                        old = db.execute('SELECT status, digest FROM receipts WHERE transaction_id=?', (transaction_id,)).fetchone()
                        if old and (old[0] != 'verified' or old[1] == receipt['sha256']):
                            raise RetagError('previous retag is unresolved or already verified; reconcile before retry')
                        db.execute('INSERT INTO receipts VALUES (?, ?, ?) ON CONFLICT(transaction_id) DO UPDATE SET digest=excluded.digest, status=excluded.status',
                                   (transaction_id, receipt['sha256'], 'applying'))
                        db.execute('COMMIT')
                    except Exception:
                        db.execute('ROLLBACK')
                        raise
                else:
                    cursor = db.execute("UPDATE receipts SET status='verified' WHERE transaction_id=? AND digest=? AND status='applying'", (transaction_id, receipt['sha256']))
                    if cursor.rowcount != 1:
                        raise RetagError('retag receipt changed unexpectedly')
            return apply_fn(read_fn, self._request, save, proposal, digest)
