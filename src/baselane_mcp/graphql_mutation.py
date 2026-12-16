"""Review and submit one arbitrary GraphQL mutation with durable receipts."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Callable

from graphql import GraphQLError, OperationType, parse
from graphql.language.ast import FragmentDefinitionNode, OperationDefinitionNode

from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.platform_support import locked


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError('proposal must contain JSON values') from exc


def prepare(query: str, variables: dict[str, Any] | None = None, intent_id: str | None = None) -> dict[str, Any]:
    if not isinstance(query, str) or not query.strip():
        raise ValueError('query must be a nonempty GraphQL document')
    if variables is not None and not isinstance(variables, dict):
        raise ValueError('variables must be a JSON object or null')
    if intent_id is not None and (not isinstance(intent_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', intent_id)):
        raise ValueError('intent_id must contain 1 to 128 letters, digits, underscores or hyphens')
    # Round-trip normalizes the exact JSON value sent to the server.
    normalized = json.loads(_json(variables if variables is not None else {}))
    try:
        document = parse(query)
    except (GraphQLError, RecursionError) as exc:
        raise ValueError('invalid GraphQL document') from exc
    operations = [node for node in document.definitions if isinstance(node, OperationDefinitionNode)]
    if (len(operations) != 1 or operations[0].operation is not OperationType.MUTATION
            or any(not isinstance(node, (OperationDefinitionNode, FragmentDefinitionNode))
                   for node in document.definitions)):
        raise ValueError('document must contain exactly one mutation operation and no queries or subscriptions')
    proposal = {'query': query, 'variables': normalized}
    if operations[0].name is not None:
        proposal['operationName'] = operations[0].name.value
    if intent_id is not None:
        proposal['intent_id'] = intent_id
    digest = hashlib.sha256(_json(proposal).encode('utf-8')).hexdigest()
    return {'proposal': proposal, 'sha256': digest}


@contextmanager
def _database(state_dir: Path):
    _state_directory(state_dir)
    lock_path = state_dir / 'graphql-mutations.lock'
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        _private_file(lock_path)
        with locked(fd):
            path = state_dir / 'graphql-mutations.sqlite3'
            if not path.exists() and not path.is_symlink():
                created = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                os.close(created)
            _private_file(path)
            with closing(sqlite3.connect(path)) as db:
                db.execute('PRAGMA synchronous=FULL')
                db.execute('CREATE TABLE IF NOT EXISTS receipts (digest TEXT PRIMARY KEY, proposal TEXT NOT NULL, status TEXT NOT NULL)')
                db.commit()
                yield db
    finally:
        os.close(fd)


def submit(request: Callable[[dict[str, Any]], dict[str, Any]], state_dir: Path,
           proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact mutation is required')
    if not isinstance(proposal, dict) or set(proposal) - {'query', 'variables', 'operationName', 'intent_id'}:
        raise ValueError('invalid mutation proposal')
    reviewed = prepare(proposal.get('query'), proposal.get('variables'), proposal.get('intent_id'))
    if (proposal != reviewed['proposal'] or not isinstance(sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', sha256)
            or not hmac.compare_digest(sha256, reviewed['sha256'])):
        raise ValueError('mutation proposal or digest does not match preview')
    with _database(state_dir) as db:
        if db.execute('SELECT 1 FROM receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this mutation; investigate before any retry')
        payload = {key: value for key, value in reviewed['proposal'].items() if key != 'intent_id'}
        for (prior,) in db.execute('SELECT proposal FROM receipts WHERE status = ?', ('applying',)):
            previous = json.loads(prior)
            previous.pop('intent_id', None)
            if _json(previous) == _json(payload):
                raise ValueError('an identical request has an unresolved receipt; investigate before any retry')
        db.execute('INSERT INTO receipts VALUES (?, ?, ?)', (sha256, _json(reviewed['proposal']), 'applying'))
        db.commit()
        try:
            response = request(payload)
            if (not isinstance(response, dict) or response.get('errors')
                    or not isinstance(response.get('data'), dict)):
                raise ValueError('incomplete response')
            db.execute('UPDATE receipts SET status = ? WHERE digest = ?', ('submitted', sha256))
            db.commit()
        except Exception:
            raise RuntimeError('mutation outcome is uncertain; inspect the receipt and independently verify live state before retrying') from None
    return {'sha256': sha256, 'status': 'submitted', 'data': response['data'],
            'note': 'The response is not independent verification of the resulting state.'}


def receipts(state_dir: Path, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 100 and offset must be nonnegative')
    with _database(state_dir) as db:
        total = db.execute('SELECT count(*) FROM receipts').fetchone()[0]
        rows = db.execute('SELECT digest, proposal, status FROM receipts ORDER BY rowid DESC LIMIT ? OFFSET ?',
                          (limit, offset)).fetchall()
    return {'receipts': [{'sha256': digest, 'proposal': json.loads(proposal), 'status': status}
                         for digest, proposal, status in rows], 'total': total, 'offset': offset,
            'truncated': offset + limit < total}


def get_receipt(state_dir: Path, sha256: str) -> dict[str, Any]:
    """Find one exact receipt, including its original proposal, without paging."""
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    with _database(state_dir) as db:
        row = db.execute('SELECT proposal, status FROM receipts WHERE digest = ?', (sha256,)).fetchone()
    if row is None:
        return {'sha256': sha256, 'receipt': None}
    return {'sha256': sha256, 'receipt': {'proposal': json.loads(row[0]), 'status': row[1]}}
