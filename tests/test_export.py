import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.export import export_transactions
from baselane_mcp.service import InconsistentSnapshot


class ExportTests(unittest.TestCase):
    def test_optional_split_parent_data_is_kept_separate(self):
        rows = [{'id': 'a', 'parentId': 'p'}, {'id': 'b', 'parentId': 'p'}]
        def request(_):
            return {'data': {'transactions': {'total': len(rows), 'data': rows}}}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            path = Path(root) / 'ledger.json'
            calls = []
            def read_parents(ids):
                calls.append(ids)
                return [{'id': 'p', 'splitTransactions': rows}]
            self.assertEqual(export_transactions(request, path, read_parents), 2)
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(saved['transactions'], rows)
            self.assertEqual(saved['split_parents'][0]['id'], 'p')
            self.assertEqual(calls, [['p']])
            missing = Path(root) / 'missing.json'
            with self.assertRaises(ValueError):
                export_transactions(request, missing, lambda _: [])
            self.assertFalse(missing.exists())

    def test_large_export_is_complete_and_preserves_values(self):
        rows = [{'id': str(i), 'note': '=example', 'amount': -1.25} for i in range(5101)]
        def request(payload):
            spec = payload['variables']['input']
            start = (spec['page'] - 1) * spec['pageLimit']
            return {'data': {'transactions': {'total': len(rows), 'data': rows[start:start + spec['pageLimit']]}}}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            path = Path(root) / 'ledger.json'
            self.assertEqual(export_transactions(request, path), len(rows))
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['transactions'], rows)
            if os.name != 'nt':
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                export_transactions(lambda _: self.fail('unexpected request'), path)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['transactions'], rows)

    def test_incomplete_snapshot_does_not_create_export(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            path = Path(root) / 'ledger.json'
            with self.assertRaises(InconsistentSnapshot):
                export_transactions(lambda _: {'data': {'transactions': {'total': 1, 'data': []}}}, path)
            self.assertFalse(path.exists())
            with self.assertRaises(ValueError):
                export_transactions(lambda _: self.fail('unexpected request'), Path('relative.json'))
