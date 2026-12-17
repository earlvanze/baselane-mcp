import os
import copy
import csv
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.saved_snapshots import save_snapshot, search_saved_snapshot, list_snapshots
from baselane_mcp import server
from baselane_mcp.connector import Connector
from baselane_mcp.retag import RetagError


class SavedSnapshotsTests(unittest.TestCase):
    def setUp(self):
        mock = patch('baselane_mcp.saved_snapshots.current_workspace', return_value={'workspace': {'id': 'one'}})
        mock.start()
        self.addCleanup(mock.stop)

    def test_workspace_comparison_and_legacy_snapshots(self):
        request = lambda _: {'data': {'transactions': {'total': 0, 'data': []}}}
        workspace = lambda value: {'workspace': {'id': value}}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch('baselane_mcp.saved_snapshots.current_workspace', side_effect=[workspace('one'), workspace('two')]):
                with self.assertRaisesRegex(ValueError, 'changed during'):
                    save_snapshot(state, 'changed', request)
            self.assertEqual(list_snapshots(state)['total'], 0)
            with patch('baselane_mcp.saved_snapshots.current_workspace', side_effect=[workspace('one'), workspace('one'), workspace('two'), workspace('two')]):
                save_snapshot(state, 'one', request)
                save_snapshot(state, 'two', request)
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True):
                self.assertTrue(server.compare_saved_transaction_snapshots('one', 'one')['workspace_verified'])
                with self.assertRaisesRegex(ValueError, 'different workspaces'):
                    server.compare_saved_transaction_snapshots('one', 'two', allow_unverified_workspace=True)
                path = state / 'snapshots' / 'one.json'
                capture = json.loads(path.read_text())
                del capture['workspace_id']
                path.write_text(json.dumps(capture))
                self.assertEqual(server.search_saved_transaction_snapshot('one')['matched'], 0)
                with self.assertRaisesRegex(ValueError, 'older transaction snapshot'):
                    server.compare_saved_transaction_snapshots('one', 'two')
                self.assertFalse(server.compare_saved_transaction_snapshots('one', 'two', allow_unverified_workspace=True)['workspace_verified'])

    def test_workspace_query_brackets_transaction_collection(self):
        from baselane_mcp.baselane_views import current_workspace
        calls = []
        def request(payload):
            calls.append(payload['operationName'])
            if payload['operationName'] == 'currentWorkspace':
                return {'data': {'currentWorkspace': {'id': 42, 'name': 'Example'}}}
            return {'data': {'transactions': {'total': 0, 'data': []}}}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True), \
                patch('baselane_mcp.saved_snapshots.current_workspace', wraps=current_workspace):
            state = Path(root) / 'state'
            save_snapshot(state, 'test', request)
            self.assertEqual(calls[0], 'currentWorkspace')
            self.assertEqual(calls[-1], 'currentWorkspace')
            self.assertGreater(len(calls), 2)
            self.assertEqual(json.loads((state / 'snapshots' / 'test.json').read_text())['workspace_id'], '42')

    def test_snapshot_fingerprint_pins_exact_bytes_for_both_snapshot_types(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            save_snapshot(state, 'month', lambda _: {'data': {'transactions': {'total': 0, 'data': []}}})
            rent = state / 'rent-invoices' / 'snapshots'
            rent.mkdir(parents=True, mode=0o700)
            (state / 'rent-invoices').chmod(0o700)
            invoice = rent / 'month.json'
            invoice.write_bytes(b'{"version":1,"invoices":[]}\n')
            invoice.chmod(0o600)
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                for kind, path in (('transactions', state / 'snapshots' / 'month.json'), ('rent_invoices', invoice)):
                    result = server.fingerprint_saved_snapshot('month', kind)
                    self.assertEqual(result['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
                    self.assertEqual(result['bytes'], path.stat().st_size)
                    self.assertIsNone(result['matches_expected'])
                    self.assertTrue(server.fingerprint_saved_snapshot('month', kind, result['sha256'])['matches_expected'])
                    self.assertFalse(server.fingerprint_saved_snapshot('month', kind, '0' * 64)['matches_expected'])
                invoice.write_bytes(invoice.read_bytes() + b' ')
                self.assertFalse(server.fingerprint_saved_snapshot('month', 'rent_invoices', result['sha256'])['matches_expected'])
                for args in (('../month', 'transactions', None), ('month', 'unknown', None),
                             ('month', 'transactions', 'bad')):
                    with self.assertRaises(ValueError):
                        server.fingerprint_saved_snapshot(*args)

    def test_export_saved_csv_is_offline_complete_and_no_overwrite(self):
        rows = [{'id': str(i), 'amount': '-1.25', 'note': '=example'} for i in range(5101)]
        def request(payload):
            spec = payload['variables']['input']
            start = (spec['page'] - 1) * spec['pageLimit']
            return {'data': {'transactions': {'total': len(rows), 'data': rows[start:start + spec['pageLimit']]}}}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            save_snapshot(state, 'month', request)
            output = Path(root) / 'ledger.csv'
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                result = server.export_saved_transaction_snapshot_csv('month', str(output))
                self.assertEqual(result['transactions'], 5101)
                with output.open(encoding='utf-8', newline='') as handle:
                    exported = list(csv.DictReader(handle))
                self.assertEqual(len(exported), 5101)
                self.assertEqual(exported[0]['note'], "'=example")
                self.assertEqual(exported[-1]['id'], '5100')
                with self.assertRaises(FileExistsError):
                    server.export_saved_transaction_snapshot_csv('month', str(output))
                with self.assertRaises(ValueError):
                    server.export_saved_transaction_snapshot_csv('month', 'relative.csv')

    def test_export_saved_csv_filters_all_matching_rows(self):
        rows = [{'id': str(i), 'propertyId': 'keep' if i < 5101 else 'other',
                 'date': '2026-02-01', 'amount': '-1'} for i in range(5102)]
        def request(payload):
            spec = payload['variables']['input']
            start = (spec['page'] - 1) * spec['pageLimit']
            return {'data': {'transactions': {'total': len(rows), 'data': rows[start:start + spec['pageLimit']]}}}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            save_snapshot(state, 'month', request)
            output = Path(root) / 'filtered.csv'
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True):
                result = server.export_saved_transaction_snapshot_csv('month', str(output),
                            property_id='keep', start_date='2026-02-01', end_date='2026-02-28')
                self.assertEqual(result['transactions'], 5101)
                with output.open(encoding='utf-8', newline='') as handle:
                    exported = list(csv.DictReader(handle))
                self.assertEqual(len(exported), 5101)
                self.assertTrue(all(row['propertyId'] == 'keep' for row in exported))
                with self.assertRaises(ValueError):
                    server.export_saved_transaction_snapshot_csv('month', str(Path(root) / 'bad.csv'),
                                                                  property_id='keep', missing_property=True)
                self.assertFalse((Path(root) / 'bad.csv').exists())

    def test_saved_tools_need_only_an_absolute_state_directory(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            save_snapshot(state, 'offline', lambda _: {'data': {'transactions': {'total': 0, 'data': []}}})
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True):
                self.assertEqual(server.list_saved_transaction_snapshots()['snapshots'], ['offline'])
                self.assertEqual(server.inspect_saved_transaction_snapshot('offline')['transaction_count'], 0)
                self.assertEqual(server.search_saved_transaction_snapshot('offline')['matched'], 0)
                self.assertEqual(server.compare_saved_transaction_snapshots('offline', 'offline')['counts'],
                                 {'added': 0, 'removed': 0, 'changed': 0})
                self.assertTrue(server.delete_saved_transaction_snapshot('offline', True)['deleted'])
            for value in ('', 'relative'):
                with patch.dict(os.environ, {'BASELANE_STATE_DIR': value}, clear=True), self.assertRaises(ValueError):
                    server.list_saved_transaction_snapshots()

    def test_receipt_recovery_without_session_headers(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True):
                for tool in (server.list_manual_transaction_receipts, server.list_manual_transaction_resolutions,
                             server.list_retag_receipts, server.list_transaction_mutation_resolutions,
                             server.list_graphql_mutation_receipts, server.list_cash_transfer_receipts):
                    with self.subTest(tool=tool.__name__):
                        self.assertIsInstance(tool(), dict)
                with self.assertRaisesRegex(RetagError, 'session headers'):
                    server._offline_connector()._request({})

    def test_delete_requires_confirmation_and_preserves_other_snapshots(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            connector = Connector(Path(root) / 'headers', Path(root) / 'state')
            connector._request = lambda _: {'data': {'transactions': {'total': 0, 'data': []}}}
            with patch.object(server.Connector, 'from_environment', return_value=connector), \
                    patch.dict(os.environ, {'BASELANE_STATE_DIR': str(connector.state_dir)}):
                server.save_live_transaction_snapshot('one')
                server.save_live_transaction_snapshot('two')
                for confirmation in (False, 1, 'true'):
                    with self.assertRaises(ValueError):
                        server.delete_saved_transaction_snapshot('one', confirmation)
                with self.assertRaises(ValueError):
                    server.delete_saved_transaction_snapshot('../two', True)
                connector._request = lambda _: self.fail('unexpected live request')
                self.assertEqual(server.delete_saved_transaction_snapshot('one', True), {'name': 'one', 'deleted': True})
                self.assertEqual(server.list_saved_transaction_snapshots()['snapshots'], ['two'])
                with self.assertRaises(FileNotFoundError):
                    server.delete_saved_transaction_snapshot('one', True)

    def test_capture_times_are_inspectable_and_legacy_snapshots_still_work(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            before = datetime.now(timezone.utc)
            save_snapshot(state, 'new', lambda _: {'data': {'transactions': {'total': 0, 'data': []}}})
            after = datetime.now(timezone.utc)
            from baselane_mcp.saved_snapshots import inspect_snapshot
            inspected = inspect_snapshot(state, 'new')
            started = datetime.fromisoformat(inspected['capture_started_at'])
            finished = datetime.fromisoformat(inspected['capture_finished_at'])
            self.assertLessEqual(before, started)
            self.assertLessEqual(started, finished)
            self.assertLessEqual(finished, after)
            legacy = state / 'snapshots' / 'legacy.json'
            legacy.write_text(json.dumps({'transactions': []}), encoding='utf-8')
            if os.name != 'nt':
                legacy.chmod(0o600)
            result = inspect_snapshot(state, 'legacy')
            self.assertIsNone(result['capture_started_at'])
            self.assertIsNone(result['capture_finished_at'])
            legacy.write_text(json.dumps({'transactions': [], 'capture_started_at': {'invalid': 'data'}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'invalid snapshot capture time'):
                inspect_snapshot(state, 'legacy')

    def test_profit_loss_saved_split_parents_and_missing_or_changed_children(self):
        def row(ident, amount, category, **changes):
            value = {'id': ident, 'amount': amount, 'date': '2026-01-15', 'propertyId': 'home',
                     'tagId': category, 'pending': False, 'isDeleted': False, 'isManual': False,
                     'isSplit': False, 'parentId': None}
            value.update(changes)
            return value
        children = [row('a', '-60', 'repair', parentId='p'), row('b', '-40', 'repair', parentId='p')]
        parent = row('p', '-100', None, isSplit=True, splitTransactions=copy.deepcopy(children))
        arguments = ({'repair': 'expense'}, '2026-01-01', '2026-01-31', 'USD')
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            connector = Connector(Path(root) / 'headers', Path(root) / 'state')
            connector._request = lambda _: {'data': {'transactions': {'total': len(children), 'data': children}}}
            with patch.object(server.Connector, 'from_environment', return_value=connector), \
                    patch.dict(os.environ, {'BASELANE_STATE_DIR': str(connector.state_dir)}), \
                    patch.object(connector, 'read_split_parents', return_value=[parent]) as read_parents:
                with self.assertRaises(ValueError):
                    server.save_live_transaction_snapshot('badflag', 'yes')
                server.save_live_transaction_snapshot('without')
                read_parents.assert_not_called()
                server.save_live_transaction_snapshot('with', include_split_parents=True)
                read_parents.assert_called_once_with(['p'])
                changed_parent = copy.deepcopy(parent)
                changed_parent['splitTransactions'][0]['amount'] = '-59'
                read_parents.return_value = [changed_parent]
                server.save_live_transaction_snapshot('changed', include_split_parents=True)
                connector._request = lambda _: self.fail('unexpected live request')
                read_parents.side_effect = AssertionError('unexpected parent request')
                without = server.inspect_saved_transaction_snapshot('without')
                with_parents = server.inspect_saved_transaction_snapshot('with')
                self.assertEqual((without['transaction_count'], without['split_parents_captured'], without['split_parent_count']), (2, False, None))
                self.assertEqual((with_parents['transaction_count'], with_parents['split_parents_captured'], with_parents['split_parent_count']), (2, True, 1))
                with self.assertRaisesRegex(ValueError, 'lacks split parent'):
                    server.prepare_saved_profit_loss('without', *arguments)
                with self.assertRaisesRegex(ValueError, 'changed since'):
                    server.prepare_saved_profit_loss('changed', *arguments)
                result = server.prepare_saved_profit_loss('with', *arguments)
                self.assertEqual(result['expenses_signed'], '-100.00')
                self.assertEqual(result['reconciled_parent_count'], 1)
                self.assertIn('freshness', result['source'])

    def test_mcp_reviews_saved_snapshots_without_live_requests(self):
        def row(ident, amount, account, **changes):
            data = {'id': ident, 'date': '2026-01-03', 'amount': amount, 'merchantName': 'Shop',
                    'bankAccountId': account, 'propertyId': None, 'tagId': None,
                    'pending': False, 'isSplit': False, 'isDeleted': False}
            data.update(changes)
            return data
        rows = [row('1', '-10', 'a'), row('2', '-10', 'a'), row('3', '10', 'b')]
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            connector = Connector(Path(root) / 'headers', Path(root) / 'state')
            connector._request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
            with patch.object(server.Connector, 'from_environment', return_value=connector), \
                    patch.dict(os.environ, {'BASELANE_STATE_DIR': str(connector.state_dir)}):
                server.save_live_transaction_snapshot('before')
                rows.append(row('4', '20', 'c', propertyId='p', tagId='t'))
                server.save_live_transaction_snapshot('after')
                connector._request = lambda _: self.fail('unexpected live request')
                dates = ('2026-01-01', '2026-01-31')
                self.assertEqual(server.review_saved_transaction_tags('before', *dates)['matched'], 3)
                self.assertEqual(server.suggest_saved_transaction_tags('before', *dates)['matched'], 3)
                self.assertEqual(server.review_saved_duplicate_transactions('before', *dates)['matched_groups'], 1)
                self.assertEqual(server.find_saved_transfer_candidates('before', *dates)['matched'], 2)
                compared = server.compare_saved_transaction_snapshots('before', 'after')
                self.assertEqual(compared['counts'], {'added': 1, 'removed': 0, 'changed': 0})
                self.assertIn('freshness', compared['source'])

    def test_mcp_tools_save_list_and_search_without_a_second_live_read(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            connector = Connector(Path(root) / 'headers', Path(root) / 'state')
            connector._request = lambda _: {'data': {'transactions': {'total': 1, 'data': [{'id': '1', 'merchantName': 'Shop', 'description': '', 'name': '', 'note': 'Roof repair'}]}}}
            with patch.object(server.Connector, 'from_environment', return_value=connector), \
                    patch.dict(os.environ, {'BASELANE_STATE_DIR': str(connector.state_dir)}):
                self.assertEqual(server.save_live_transaction_snapshot('test')['transactions'], 1)
                connector._request = lambda _: self.fail('unexpected live request')
                self.assertEqual(server.list_saved_transaction_snapshots()['snapshots'], ['test'])
                self.assertEqual(server.search_saved_transaction_snapshot('test', merchant='shop')['matched'], 1)
                self.assertEqual(server.search_saved_transaction_snapshot('test', text='REPAIR')['matched'], 1)

    def test_named_snapshot_search_filters_review_and_document_status(self):
        rows = [{'id': '1', 'isReviewedByUser': False, 'isDocumentUploaded': False},
                {'id': '2', 'isReviewedByUser': True, 'isDocumentUploaded': True}]
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            connector = Connector(Path(root) / 'headers', Path(root) / 'state')
            connector._request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
            with patch.object(server.Connector, 'from_environment', return_value=connector), \
                    patch.dict(os.environ, {'BASELANE_STATE_DIR': str(connector.state_dir)}):
                server.save_live_transaction_snapshot('review')
                result = server.search_saved_transaction_snapshot('review', reviewed=False, document_uploaded=False)
                self.assertEqual([row['id'] for row in result['transactions']], ['1'])

    def test_large_snapshot_is_stable_searchable_and_never_overwritten(self):
        rows = [{'id': str(i), 'merchantName': 'Example', 'amount': -10} for i in range(5101)]
        def request(payload):
            spec = payload['variables']['input']
            start = (spec['page'] - 1) * spec['pageLimit']
            return {'data': {'transactions': {'total': len(rows), 'data': rows[start:start + spec['pageLimit']]}}}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            self.assertEqual(save_snapshot(state, 'month', request)['transactions'], 5101)
            result = search_saved_snapshot(state, 'month', merchant='example', offset=5000, limit=2)
            self.assertEqual([row['id'] for row in result['transactions']], ['5000', '5001'])
            self.assertEqual(result['matched'], 5101)
            self.assertEqual(list_snapshots(state)['snapshots'], ['month'])
            with self.assertRaises(FileExistsError):
                save_snapshot(state, 'month', lambda _: self.fail('unexpected request'))
            if os.name != 'nt':
                self.assertEqual((state / 'snapshots' / 'month.json').stat().st_mode & 0o077, 0)
            for name in ('../escape', 'CON', '.', '', 'file.json'):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    search_saved_snapshot(state, name)

    def test_incomplete_snapshot_is_not_published(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with self.assertRaises(ValueError):
                save_snapshot(state, 'bad', lambda _: {'data': {'transactions': {'total': 1, 'data': []}}})
            self.assertEqual(list_snapshots(state)['snapshots'], [])
