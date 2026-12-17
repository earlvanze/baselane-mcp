import os
import json
import io
import re
import sqlite3
import sys
import tempfile
import unittest
import uuid
import urllib.error
from contextlib import closing
from unittest.mock import patch, MagicMock
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.connector import Connector
from baselane_mcp.retag import RetagError, ResponseTooLarge, UncertainWrite
from baselane_mcp.transfers import BankOtpChallenge


class ConnectorTests(unittest.TestCase):
    def test_upstream_error_diagnostics_do_not_expose_private_details(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            connector = Connector(headers, base / 'state')
            opener = MagicMock()
            with patch('baselane_mcp.connector.windows_private', return_value=True), patch('baselane_mcp.connector.urllib.request.build_opener', return_value=opener):
                opener.open.side_effect = urllib.error.HTTPError('https://example.invalid/private', 400, 'PRIVATE', {}, io.BytesIO(b'PRIVATE'))
                with self.assertRaises(RetagError) as caught:
                    connector._request({'query': 'query { example }'})
                self.assertEqual(str(caught.exception), 'Baselane returned HTTP 400')
                self.assertTrue(caught.exception.__suppress_context__)
                opener.open.side_effect = None
                opener.open.return_value = io.BytesIO(b'{"errors":[{"message":"PRIVATE"}]}')
                with self.assertRaises(RetagError) as caught:
                    connector._request({'query': 'query { example }'})
                self.assertEqual(str(caught.exception), 'Baselane returned a GraphQL error; response details are withheld')

    def test_review_status_uncertainty_blocks_other_transaction_writes(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            base = Path(root)
            connector = Connector(None, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False,
                    'isReviewedByUser': False}
            connector.read_review_status = lambda _: dict(live)
            connector.read = lambda _: dict(live)
            connector._request = lambda _: (_ for _ in ()).throw(TimeoutError())
            p = connector.preview_review_status('a', True, 'review evidence')
            with self.assertRaises(UncertainWrite):
                connector.apply_review_status(p['proposal'], p['sha256'])
            retag = connector.preview('a', 'property', 'evidence')
            with self.assertRaises(RetagError):
                connector.apply(retag['proposal'], retag['sha256'])
            self.assertEqual(connector.retag_receipts(['a'])['receipts'][0]['status'], 'applying')

    def test_workspace_guard_checks_before_each_request_and_does_not_send_mutation_on_failure(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            connector = Connector(headers, base / 'state', 'expected')
            opener = MagicMock()
            def response(value):
                result = MagicMock()
                result.__enter__.return_value.read.return_value = json.dumps(value).encode()
                return result
            probe = {'data': {'currentWorkspace': {'id': 'expected'}}}
            opener.open.side_effect = [response(probe), response({'data': {'ok': True}}),
                                       response({'data': {'currentWorkspace': {'id': 'other'}}})]
            payload = {'operationName': 'mutation', 'requestHeaders': {'x-idempotency-key': str(uuid.uuid4())}}
            with patch('baselane_mcp.connector.windows_private', return_value=True), patch('baselane_mcp.connector.urllib.request.build_opener', return_value=opener):
                self.assertEqual(connector._request(payload), {'data': {'ok': True}})
                with self.assertRaisesRegex(RetagError, 'does not match'):
                    connector._request(payload)
            self.assertEqual(opener.open.call_count, 3)
            requests = [call.args[0] for call in opener.open.call_args_list]
            self.assertEqual(json.loads(requests[0].data)['operationName'], 'currentWorkspace')
            self.assertIsNone(requests[0].get_header('X-idempotency-key'))
            self.assertIsNotNone(requests[1].get_header('X-idempotency-key'))

    def test_workspace_guard_fails_closed_for_incomplete_or_error_responses(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            connector = Connector(headers, base / 'state', 'expected')
            for value in ({}, {'errors': [{'message': 'private'}]}, {'data': {'currentWorkspace': None}},
                          {'data': {'currentWorkspace': {'id': True}}}):
                with self.subTest(value=value):
                    response = MagicMock(); response.__enter__.return_value.read.return_value = json.dumps(value).encode()
                    opener = MagicMock(); opener.open.return_value = response
                    with patch('baselane_mcp.connector.windows_private', return_value=True), patch('baselane_mcp.connector.urllib.request.build_opener', return_value=opener):
                        with self.assertRaises(RetagError) as caught:
                            connector._request({'operationName': 'mutation'})
                    self.assertNotIn('private', str(caught.exception))
                    self.assertEqual(opener.open.call_count, 1)

    def test_workspace_guard_configuration(self):
        with tempfile.TemporaryDirectory() as root:
            env = {'BASELANE_HEADERS_FILE': str(Path(root) / 'headers'), 'BASELANE_STATE_DIR': str(Path(root) / 'state')}
            with patch.dict(os.environ, env, clear=True):
                self.assertIsNone(Connector.from_environment().expected_workspace_id)
                os.environ['BASELANE_EXPECTED_WORKSPACE_ID'] = 'workspace'
                self.assertEqual(Connector.from_environment().expected_workspace_id, 'workspace')
                for invalid in ('', ' ', ' workspace'):
                    os.environ['BASELANE_EXPECTED_WORKSPACE_ID'] = invalid
                    with self.assertRaises(RetagError):
                        Connector.from_environment()

    def test_response_limit_configuration(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            env = {'BASELANE_HEADERS_FILE': str(base / 'headers'), 'BASELANE_STATE_DIR': str(base / 'state')}
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(Connector.from_environment().max_response_bytes, 2_000_000)
                os.environ['BASELANE_MAX_RESPONSE_BYTES'] = '2500000'
                self.assertEqual(Connector.from_environment().max_response_bytes, 2_500_000)
                for invalid in ('', '0', '-1', '1.0', ' 10', str(sys.maxsize)):
                    os.environ['BASELANE_MAX_RESPONSE_BYTES'] = invalid
                    with self.subTest(value=invalid), self.assertRaises(RetagError):
                        Connector.from_environment()
            for invalid in (True, 0, sys.maxsize):
                with self.subTest(value=invalid), self.assertRaises(RetagError):
                    Connector(None, base / 'state', max_response_bytes=invalid)

    def test_configured_response_limit_accepts_large_response_and_enforces_boundary(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            body = json.dumps({'data': {'value': 'x' * 2_000_000}}).encode()
            opener = MagicMock(); opener.open.side_effect = lambda *args, **kwargs: io.BytesIO(body)
            with patch('baselane_mcp.connector.windows_private', return_value=True), patch('baselane_mcp.connector.urllib.request.build_opener', return_value=opener):
                with self.assertRaises(ResponseTooLarge):
                    Connector(headers, base / 'state')._request({'operationName': 'AnyOperation'})
                self.assertEqual(len(Connector(headers, base / 'state', max_response_bytes=len(body))._request({'operationName': 'AnyOperation'})['data']['value']), 2_000_000)
                with self.assertRaises(ResponseTooLarge):
                    Connector(headers, base / 'state', max_response_bytes=len(body) - 1)._request({'operationName': 'AnyOperation'})

    def test_oversized_response_has_distinct_error_without_retry(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            connector = Connector(headers, base / 'state')
            response = MagicMock()
            response.__enter__.return_value.read.return_value = b'x' * 2_000_001
            opener = MagicMock(); opener.open.return_value = response
            with patch('baselane_mcp.connector.windows_private', return_value=True), patch('baselane_mcp.connector.urllib.request.build_opener', return_value=opener):
                with self.assertRaises(ResponseTooLarge):
                    connector._request({'operationName': 'AnyOperation'})
                self.assertEqual(opener.open.call_count, 1)

    def test_metadata_uncertain_write_blocks_retag(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            connector = Connector(headers, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False,
                    'note': 'before', 'merchantName': 'merchant'}
            connector.read_metadata = lambda _: dict(live)
            connector.read = lambda _: dict(live)
            connector._request = lambda _: (_ for _ in ()).throw(TimeoutError())
            proposal = connector.preview_metadata('a', 'note', 'after', 'evidence')
            with self.assertRaises(UncertainWrite):
                connector.apply_metadata(proposal['proposal'], proposal['sha256'], 'note')
            retag = connector.preview('a', 'property', 'evidence')
            with self.assertRaises(RetagError):
                connector.apply(retag['proposal'], retag['sha256'])
            self.assertEqual(connector.retag_receipts(['a'])['receipts'][0]['status'], 'applying')

    def test_structured_transfer_otp_challenge_is_propagated_without_server_message(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            connector = Connector(headers, base / 'state')
            response = MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps(
                {'errors': [{'message': 'private detail', 'extensions': {'code': 'OTP_REQUIRED'}}]}).encode()
            opener = MagicMock(); opener.open.return_value = response
            with patch('baselane_mcp.connector.windows_private', return_value=True), patch('baselane_mcp.connector.urllib.request.build_opener', return_value=opener):
                with self.assertRaises(BankOtpChallenge) as caught:
                    connector._request({'operationName': 'createTransfer'})
                self.assertNotIn('private detail', str(caught.exception))
                with self.assertRaises(RetagError):
                    connector._request({'operationName': 'anotherOperation'})

    def setUp(self):
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def test_transaction_lookup_batches_preserves_order_and_checks_completeness(self):
        c = Connector(Path(tempfile.gettempdir()) / 'unused-headers', Path(tempfile.gettempdir()) / 'unused-state')
        identifiers = ['a', 'b', 'c', 'd', 'e', 'f']
        row = {'id': '', 'date': '2026-01-01', 'amount': '1', 'bankAccountId': '1',
               'propertyId': None, 'tagId': None, 'pending': False, 'isDeleted': False,
               'merchantName': 'Example', 'note': None, 'isManual': False, 'parentId': None, 'isSplit': False,
               'unitId': 'unit', 'entityId': 42}
        requests = []
        def request(payload):
            requests.append(payload)
            batch = identifiers[(len(requests) - 1) * 5:len(requests) * 5]
            return {'data': {'t' + str(i): None if ident == 'c' else dict(row, id=ident)
                             for i, ident in enumerate(batch)}}
        c._request = request
        result = c.read_transactions_by_id(identifiers)
        self.assertEqual([x['transaction_id'] for x in result], identifiers)
        self.assertEqual(result[2]['status'], 'not_found')
        self.assertEqual(result[0]['transaction']['unitId'], 'unit')
        self.assertEqual(result[0]['transaction']['entityId'], 42)
        self.assertEqual(len(requests), 2)
        self.assertTrue(all(call['query'].startswith('query ') for call in requests))
        self.assertTrue(all('unitId entityId' in call['query'] for call in requests))
        for invalid in ([], ['a', 'a'], [''], [123]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                c.read_transactions_by_id(invalid)
        missing_entity = dict(row, id='a')
        del missing_entity['entityId']
        for data in ({}, {'t0': {}}, {'t0': dict(row, id='other')}, {'t0': missing_entity}):
            c._request = lambda _: {'data': data}
            with self.subTest(data=data), self.assertRaises(RetagError):
                c.read_transactions_by_id(['a'])

    def test_read_only_lookup_batches_shrink_on_large_responses(self):
        c = Connector(Path(tempfile.gettempdir()) / 'unused-headers', Path(tempfile.gettempdir()) / 'unused-state')
        identifiers = ['a', 'b', 'c', 'd', 'e', 'f']
        row = {'date': '2026-01-01', 'amount': '1', 'bankAccountId': '1', 'propertyId': None,
               'tagId': None, 'pending': False, 'isDeleted': False, 'merchantName': 'Example',
               'note': None, 'isManual': False, 'parentId': None, 'isSplit': False,
               'unitId': None, 'entityId': None}
        for method, alias in ((c.read_transactions_by_id, 't'), (c.read_split_parents, 'p')):
            sizes = []
            def request(payload):
                ids = re.findall(r'transactionById\(id: "([a-z])"\)', payload['query'])
                sizes.append(len(ids))
                if len(ids) > 2:
                    raise ResponseTooLarge('too large')
                return {'data': {alias + str(i): dict(row, id=ident, splitTransactions=[])
                                 for i, ident in enumerate(ids)}}
            c._request = request
            result = method(identifiers)
            self.assertEqual([x.get('transaction_id', x.get('id')) for x in result], identifiers)
            self.assertEqual(sizes, [5, 2, 2, 2])
            c._request = lambda _: (_ for _ in ()).throw(ResponseTooLarge('too large'))
            with self.assertRaises(ResponseTooLarge):
                method(['a'])

    def test_transaction_lookup_mcp_tool_uses_connector(self):
        from baselane_mcp.server import get_live_transactions
        with patch('baselane_mcp.server.Connector.from_environment') as factory:
            factory.return_value.read_transactions_by_id.return_value = [
                {'transaction_id': 'a', 'status': 'not_found', 'transaction': None}]
            result = get_live_transactions(['a'])
            factory.return_value.read_transactions_by_id.assert_called_once_with(['a'])
            self.assertEqual(result['results'][0]['status'], 'not_found')
            self.assertIn('hidden or deleted', result['note'])

    def test_receipt_blocks_uncertain_retry_and_verified_readback(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            c = Connector(headers, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}
            c.read = lambda _: dict(live)
            p = c.preview('a', 'property', 'evidence')
            calls = []
            def timeout(payload):
                calls.append(payload)
                raise TimeoutError()
            c._request = timeout
            with self.assertRaises(UncertainWrite): c.apply(p['proposal'], p['sha256'])
            with self.assertRaises(RetagError): c.apply(p['proposal'], p['sha256'])
            self.assertEqual(len(calls), 1)
            receipt = c.list_retag_receipts()['receipts'][0]
            self.assertEqual((receipt['status'], receipt['sha256'], receipt['proposal']), ('applying', p['sha256'], p['proposal']))
            self.assertEqual(c.retag_receipts(['a'])['receipts'][0], receipt)
            if os.name != 'nt':
                self.assertEqual((base / 'state' / 'retag-receipts.sqlite3').stat().st_mode & 0o777, 0o600)

    def test_verified_write_records_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            c = Connector(headers, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}
            c.read = lambda _: dict(live)
            def send(payload):
                live['propertyId'] = 'property'
                return {'data': {'updateTransactions': [{'id': 'a'}]}}
            c._request = send
            p = c.preview('a', 'property', 'evidence')
            self.assertEqual(c.apply(p['proposal'], p['sha256'])['status'], 'verified')
            with self.assertRaises(RetagError): c.apply(p['proposal'], p['sha256'])

    def test_resolved_receipt_is_archived_and_same_digest_stays_blocked(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            c = Connector(headers, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}
            c.read = lambda _: dict(live)
            c._request = lambda _: (_ for _ in ()).throw(TimeoutError())
            p = c.preview('a', 'property', 'evidence')
            with self.assertRaises(UncertainWrite):
                c.apply(p['proposal'], p['sha256'])
            for args in [('a', p['sha256'], 'verified_not_applied', 'checked', False),
                         ('a', '0' * 64, 'verified_not_applied', 'checked', True),
                         ('a', p['sha256'], 'unknown', 'checked', True)]:
                with self.assertRaises(RetagError):
                    c.resolve_transaction_receipt(*args)
            c.resolve_transaction_receipt('a', p['sha256'], 'verified_not_applied', 'checked independently', True)
            self.assertEqual(c.retag_receipts(['a'])['receipts'][0]['status'], 'resolved')
            with self.assertRaises(RetagError):
                c.apply(p['proposal'], p['sha256'])
            next_proposal = c.preview('a', 'property', 'separate approved action')
            def send(payload):
                live['propertyId'] = 'property'
                return {'data': {'updateTransactions': [{'id': 'a'}]}}
            c._request = send
            self.assertEqual(c.apply(next_proposal['proposal'], next_proposal['sha256'])['status'], 'verified')
            archived = c.list_transaction_resolutions()['resolutions'][0]
            self.assertEqual((archived['proposal'], archived['evidence']), (p['proposal'], 'checked independently'))
            with self.assertRaises(RetagError):
                c.resolve_transaction_receipt('a', p['sha256'], 'verified_applied', 'checked', True)

    def test_legacy_receipts_remain_readable_and_migrate_on_write(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            state = base / 'state'; state.mkdir(mode=0o700)
            path = state / 'retag-receipts.sqlite3'
            with closing(sqlite3.connect(path)) as db:
                db.execute('CREATE TABLE receipts (transaction_id TEXT PRIMARY KEY, digest TEXT NOT NULL, status TEXT NOT NULL)')
                db.execute('INSERT INTO receipts VALUES (?, ?, ?)', ('legacy', 'old', 'applying'))
                db.commit()
            path.chmod(0o600)
            c = Connector(headers, state)
            self.assertIsNone(c.list_retag_receipts()['receipts'][0]['proposal'])
            live = {'id': 'new', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}
            c.read = lambda _: dict(live)
            p = c.preview('new', 'property', 'evidence')
            c._request = lambda _: (_ for _ in ()).throw(TimeoutError())
            with self.assertRaises(UncertainWrite):
                c.apply(p['proposal'], p['sha256'])
            first = c.list_retag_receipts(limit=1)
            self.assertTrue(first['truncated'])
            self.assertIsNone(first['receipts'][0]['proposal'])
            second = c.list_retag_receipts(limit=1, offset=1)
            self.assertFalse(second['truncated'])
            self.assertEqual(second['receipts'][0]['proposal'], p['proposal'])
            with self.assertRaises(RetagError):
                c.list_retag_receipts(limit=True)

    def test_uncertain_property_retag_blocks_category_retag(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            c = Connector(headers, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}
            c.read = lambda _: dict(live)
            prop = c.preview('a', 'property', 'evidence')
            category = c.preview_category('a', 'new-category', 'evidence')
            calls = []
            def timeout(payload):
                calls.append(payload)
                raise TimeoutError()
            c._request = timeout
            with self.assertRaises(UncertainWrite): c.apply(prop['proposal'], prop['sha256'])
            with self.assertRaises(RetagError): c.apply_category(category['proposal'], category['sha256'])
            self.assertEqual(len(calls), 1)

    @unittest.skipIf(os.name == 'nt', 'POSIX mode validation')
    def test_private_configuration_validation(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o644)
            c = Connector(headers, base / 'state')
            with self.assertRaises(RetagError): c._request({})


if __name__ == '__main__': unittest.main()
