import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.export import export_transactions
from baselane_mcp.service import InconsistentSnapshot


class ExportTests(unittest.TestCase):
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
