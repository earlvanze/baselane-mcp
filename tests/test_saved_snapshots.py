import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.saved_snapshots import save_snapshot, search_saved_snapshot, list_snapshots
from baselane_mcp import server
from baselane_mcp.connector import Connector


class SavedSnapshotsTests(unittest.TestCase):
    def test_mcp_tools_save_list_and_search_without_a_second_live_read(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            connector = Connector(Path(root) / 'headers', Path(root) / 'state')
            connector._request = lambda _: {'data': {'transactions': {'total': 1, 'data': [{'id': '1', 'merchantName': 'Shop'}]}}}
            with patch.object(server.Connector, 'from_environment', return_value=connector):
                self.assertEqual(server.save_live_transaction_snapshot('test')['transactions'], 1)
                connector._request = lambda _: self.fail('unexpected live request')
                self.assertEqual(server.list_saved_transaction_snapshots()['snapshots'], ['test'])
                self.assertEqual(server.search_saved_transaction_snapshot('test', merchant='shop')['matched'], 1)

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
