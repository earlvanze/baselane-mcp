"""Review and submit one arbitrary GraphQL mutation with durable receipts."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Callable

from graphql import GraphQLError, OperationType, parse, print_ast
from graphql.language.ast import (FieldNode, FragmentDefinitionNode, FragmentSpreadNode,
                                  InlineFragmentNode, OperationDefinitionNode)
from graphql.utilities import value_from_ast_untyped

from baselane_mcp.connector import _private_file, _state_directory
from baselane_mcp.platform_support import locked


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError('proposal must contain JSON values') from exc


def _request_fingerprint(payload: dict[str, Any]) -> str:
    """Normalize GraphQL formatting for comparison without changing the sent request."""
    try:
        normalized = dict(payload)
        normalized['query'] = print_ast(parse(payload['query']))
        return _json(normalized)
    except (KeyError, TypeError, GraphQLError, RecursionError) as exc:
        raise ValueError('cannot compare a stored mutation request') from exc


# External payments, payee details, check orders and stop-payment requests. Matched by name so new variants are covered too.
# Off unless the account owner opts in.
PAYMENT_FLAG = 'BASELANE_ALLOW_EXTERNAL_PAYMENTS'
_PAYMENT_FIELD = re.compile(r'payee|payment|checkbook|wire', re.IGNORECASE)


def _root_field_names(query: str) -> list[str]:
    """List every top-level field, whatever its alias, fragment or directives. Nested fields are only response data."""
    document = parse(query)
    fragments = {node.name.value: node for node in document.definitions if isinstance(node, FragmentDefinitionNode)}
    pending = [node for node in document.definitions if isinstance(node, OperationDefinitionNode)]
    names, visited = [], set()
    while pending:
        for node in pending.pop().selection_set.selections:
            if isinstance(node, FieldNode):
                names.append(node.name.value)
            elif isinstance(node, InlineFragmentNode):
                pending.append(node)
            elif node.name.value in fragments and node.name.value not in visited:
                visited.add(node.name.value)
                pending.append(fragments[node.name.value])
    return names


def _is_payment(query: str) -> bool:
    return any(_PAYMENT_FIELD.search(name) for name in _root_field_names(query))


def _check_payment(query: str) -> bool:
    if not _is_payment(query):
        return False
    if os.environ.get(PAYMENT_FLAG) != '1':
        raise ValueError(f'external payment and payee changes are off; only the account owner may turn them on with {PAYMENT_FLAG}=1')
    if len(_root_field_names(query)) != 1:
        raise ValueError('an external payment or payee change must be the only action in its mutation')
    return True


def prepare(query: str, variables: dict[str, Any] | None = None, intent_id: str | None = None) -> dict[str, Any]:
    preview = _prepare(query, variables, intent_id)
    if _check_payment(query):
        preview['external_payment'] = ('Get the account owner\'s approval of this exact payee, payment method, amount, paying account, '
                                       'date and recurrence. One approval covers this one action; any change needs a new preview and approval.')
    return preview


def _prepare(query: str, variables: dict[str, Any] | None = None, intent_id: str | None = None) -> dict[str, Any]:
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


def _required_root_fields(query: str, variables: dict[str, Any]) -> set[str]:
    """Find root response keys, evaluating standard inclusion directives."""
    document = parse(query)
    operation = next(node for node in document.definitions if isinstance(node, OperationDefinitionNode))
    effective_variables = {definition.variable.name.value: value_from_ast_untyped(definition.default_value)
                           for definition in operation.variable_definitions or ()
                           if definition.default_value is not None}
    effective_variables.update(variables)

    def included(node):
        for directive in node.directives or ():
            name = directive.name.value
            if name not in ('skip', 'include'):
                # We cannot infer custom directive semantics. Require the field
                # unless a standard directive independently excludes it.
                continue
            argument = next((arg.value for arg in directive.arguments if arg.name.value == 'if'), None)
            value = value_from_ast_untyped(argument, effective_variables) if argument is not None else None
            # Unknown or invalid inputs are treated as included; an omitted result is uncertain.
            if type(value) is bool and ((name == 'skip' and value) or (name == 'include' and not value)):
                return False
        return True

    fragments = {node.name.value: node for node in document.definitions if isinstance(node, FragmentDefinitionNode)}
    pending = list(operation.selection_set.selections)
    visited = set()
    required = set()
    while pending:
        selection = pending.pop()
        if not included(selection):
            continue
        if isinstance(selection, FieldNode):
            required.add(selection.alias.value if selection.alias else selection.name.value)
        elif isinstance(selection, InlineFragmentNode):
            pending.extend(selection.selection_set.selections)
        elif isinstance(selection, FragmentSpreadNode) and selection.name.value not in visited:
            visited.add(selection.name.value)
            fragment = fragments.get(selection.name.value)
            if fragment is not None and included(fragment):
                pending.extend(fragment.selection_set.selections)
    return required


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
                db.execute('CREATE TABLE IF NOT EXISTS resolutions (digest TEXT PRIMARY KEY, outcome TEXT NOT NULL, evidence TEXT NOT NULL, recorded_at TEXT NOT NULL)')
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
    payment = _check_payment(reviewed['proposal']['query'])
    required_fields = _required_root_fields(reviewed['proposal']['query'], reviewed['proposal']['variables'])
    with _database(state_dir) as db:
        if db.execute('SELECT 1 FROM receipts WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('a receipt already exists for this mutation; investigate before any retry')
        payload = {key: value for key, value in reviewed['proposal'].items() if key != 'intent_id'}
        fingerprint = _request_fingerprint(payload)
        rows = db.execute('SELECT r.digest, r.proposal, r.status, s.digest FROM receipts r '
                          'LEFT JOIN resolutions s ON r.digest = s.digest')
        for prior_digest, prior, status, resolution in rows:
            if status not in ('applying', 'submitted'):
                raise ValueError('mutation receipt has an unknown status; investigate before submitting')
            if status != 'applying' or resolution is not None:
                continue
            try:
                previous = json.loads(prior)
                if not isinstance(previous, dict):
                    raise ValueError('invalid proposal')
                checked = _prepare(previous.get('query'), previous.get('variables'), previous.get('intent_id'))
                if (previous != checked['proposal'] or not isinstance(prior_digest, str)
                        or prior_digest != checked['sha256']):
                    raise ValueError('invalid proposal or digest')
                previous_payload = {key: value for key, value in previous.items() if key != 'intent_id'}
                previous_fingerprint = _request_fingerprint(previous_payload)
            except (ValueError, TypeError, RecursionError) as exc:
                raise ValueError('unresolved mutation receipt is invalid; investigate before submitting') from exc
            if payment and _is_payment(previous['query']):
                raise ValueError('an earlier payment action has an unresolved receipt; investigate it before any other payment')
            if previous_fingerprint == fingerprint:
                raise ValueError('an identical request has an unresolved receipt; investigate before any retry')
        db.execute('INSERT INTO receipts VALUES (?, ?, ?)', (sha256, _json(reviewed['proposal']), 'applying'))
        db.commit()
        try:
            if payment:
                # The same approved proposal always carries the same key, so the service can recognize a repeat.
                payload = {**payload, 'requestHeaders': {'x-idempotency-key': str(uuid.uuid5(uuid.NAMESPACE_OID, sha256))}}
            response = request(payload)
            if (not isinstance(response, dict) or response.get('errors')
                    or not isinstance(response.get('data'), dict) or not response['data']
                    or any(value is None for value in response['data'].values())
                    or not required_fields.issubset(response['data'])):
                raise ValueError('incomplete response')
            db.execute('UPDATE receipts SET status = ? WHERE digest = ?', ('submitted', sha256))
            db.commit()
        except Exception:
            raise RuntimeError('mutation outcome is uncertain; inspect the receipt and independently verify live state before retrying') from None
    return {'sha256': sha256, 'status': 'submitted', 'data': response['data'],
            'note': 'One operation can contain multiple mutation fields. The response is not independent verification of their resulting state.'}


def receipts(state_dir: Path, limit: int = 50, offset: int = 0) -> dict[str, Any]:
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 100 and offset must be nonnegative')
    with _database(state_dir) as db:
        total = db.execute('SELECT count(*) FROM receipts').fetchone()[0]
        rows = db.execute('SELECT r.digest, r.proposal, r.status, s.outcome, s.evidence, s.recorded_at '
                          'FROM receipts r LEFT JOIN resolutions s ON r.digest = s.digest ORDER BY r.rowid DESC LIMIT ? OFFSET ?',
                          (limit, offset)).fetchall()
    entries = []
    for digest, proposal, status, outcome, evidence, recorded_at in rows:
        entry = {'sha256': digest, 'proposal': json.loads(proposal), 'status': status}
        if outcome is not None:
            entry['resolution'] = {'outcome': outcome, 'evidence': evidence, 'recorded_at': recorded_at}
        entries.append(entry)
    return {'receipts': entries, 'total': total, 'offset': offset,
            'truncated': offset + limit < total}


def get_receipt(state_dir: Path, sha256: str) -> dict[str, Any]:
    """Find one exact receipt, including its original proposal, without paging."""
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    with _database(state_dir) as db:
        row = db.execute('SELECT proposal, status FROM receipts WHERE digest = ?', (sha256,)).fetchone()
        resolution = db.execute('SELECT outcome, evidence, recorded_at FROM resolutions WHERE digest = ?', (sha256,)).fetchone()
    if row is None:
        return {'sha256': sha256, 'receipt': None}
    receipt = {'proposal': json.loads(row[0]), 'status': row[1]}
    if resolution:
        receipt['resolution'] = dict(zip(('outcome', 'evidence', 'recorded_at'), resolution))
    return {'sha256': sha256, 'receipt': receipt}


def resolve_receipt(state_dir: Path, sha256: str, outcome: str, evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record an operator's investigation; retain the original uncertain receipt."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this resolution is required')
    if not isinstance(sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', sha256):
        raise ValueError('sha256 must be a lowercase SHA-256 digest')
    if outcome not in ('verified_applied', 'verified_not_applied', 'verified_partially_applied'):
        raise ValueError('outcome must be verified_applied, verified_not_applied, or verified_partially_applied')
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4000:
        raise ValueError('evidence must be a nonempty string of at most 4000 characters')
    with _database(state_dir) as db:
        row = db.execute('SELECT status FROM receipts WHERE digest = ?', (sha256,)).fetchone()
        if row is None or row[0] != 'applying':
            raise ValueError('resolution requires an uncertain applying receipt')
        if db.execute('SELECT 1 FROM resolutions WHERE digest = ?', (sha256,)).fetchone():
            raise ValueError('receipt already has a resolution')
        db.execute("INSERT INTO resolutions VALUES (?, ?, ?, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))",
                   (sha256, outcome, evidence.strip()))
        db.commit()
    result = get_receipt(state_dir, sha256)
    result['note'] = 'Resolution is a user assertion, not independent verification. A separate action requires a new preview and intent.'
    return result
