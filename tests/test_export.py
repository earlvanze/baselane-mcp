import json
import csv
import io
from contextlib import redirect_stdout
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.export import export_transactions, snapshot_to_csv
from baselane_mcp.service import InconsistentSnapshot
from baselane_mcp.cli import main


class ExportTests(unittest.TestCase):
    def test_csv_command_filters_offline(self):
        rows = [{'id': '1', 'propertyId': 'p', 'date': '2026-02-01', 'amount': '-10'},
                {'id': '2', 'propertyId': 'q', 'date': '2026-02-01', 'amount': '-20'}]
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            source, target = Path(root) / 'ledger.json', Path(root) / 'filtered.csv'
            source.write_text(json.dumps({'transactions': rows}), encoding='utf-8')
            args = ['baselane-workflows', 'snapshot-to-csv', '--ledger', str(source), '--output', str(target),
                    '--property-id', 'p', '--min-amount=-15']
            with patch('sys.argv', args), redirect_stdout(io.StringIO()):
                main()
            with target.open(encoding='utf-8', newline='') as handle:
                self.assertEqual([row['id'] for row in csv.DictReader(handle)], ['1'])

    def test_csv_command_uses_saved_snapshot_without_connecting(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            source, target = Path(root) / 'ledger.json', Path(root) / 'ledger.csv'
            source.write_text(json.dumps({'transactions': [{'id': '1', 'amount': '-10'}]}), encoding='utf-8')
            args = ['baselane-workflows', 'snapshot-to-csv', '--ledger', str(source), '--output', str(target)]
            output = io.StringIO()
            with patch('sys.argv', args), patch('baselane_mcp.connector.Connector.from_environment', side_effect=AssertionError('network')), redirect_stdout(output):
                main()
            self.assertEqual(json.loads(output.getvalue())['transactions'], 1)
            with target.open(encoding='utf-8', newline='') as handle:
                self.assertEqual(list(csv.DictReader(handle))[0]['amount'], '-10')

    def test_csv_conversion_is_private_and_guards_spreadsheet_formulas(self):
        rows = [{'id': '1', 'amount': '-10.50', 'note': ' =1+1', 'merchantName': '@example', 'extra': {'a': 1}},
                {'id': '2', 'amount': 25, 'note': 'ordinary', 'newField': 'hello'}]
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            path = Path(root) / 'ledger.csv'
            self.assertEqual(snapshot_to_csv(rows, path), 2)
            with path.open(encoding='utf-8', newline='') as handle:
                data = list(csv.DictReader(handle))
            self.assertEqual(data[0]['amount'], '-10.50')
            self.assertEqual(data[0]['note'], "' =1+1")
            self.assertEqual(data[0]['merchantName'], "'@example")
            self.assertEqual(json.loads(data[0]['extra']), {'a': 1})
            self.assertEqual(data[1]['newField'], 'hello')
            if os.name != 'nt':
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                snapshot_to_csv(rows, path)
            with self.assertRaises(ValueError):
                snapshot_to_csv([{'id': 'x', 'amount': '=1+1'}], Path(root) / 'bad.csv')
            self.assertFalse((Path(root) / 'bad.csv').exists())

    def test_csv_late_invalid_row_removes_partial_output(self):
        rows = [{'id': str(i), 'amount': '1.00'} for i in range(1000)]
        rows.append({'id': 'invalid', 'amount': 'not a number'})
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            path = Path(root) / 'partial.csv'
            with self.assertRaises(ValueError):
                snapshot_to_csv(rows, path)
            self.assertFalse(path.exists())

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
            self.assertIn('cannot guarantee', saved['snapshot_note'])
            self.assertEqual(saved['split_parents'][0]['id'], 'p')
            self.assertEqual(calls, [['p']])
            missing = Path(root) / 'missing.json'
            with self.assertRaises(ValueError):
                export_transactions(request, missing, lambda _: [])
            self.assertFalse(missing.exists())

    def test_large_export_is_complete_and_preserves_values(self):
        rows = [{'id': str(i), 'note': '=example', 'amount': -1.25} for i in range(5101)]
        rows[0].update({'isReviewedByUser': False, 'isDocumentUploaded': True, 'linkedLoanId': 'loan-1',
                        'originalTransaction': 'source detail'})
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

    def test_nonfinite_values_do_not_leave_invalid_json_export(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            for value in (float('nan'), float('inf'), float('-inf')):
                path = Path(root) / 'ledger.json'
                rows = [{'id': '1', 'amount': 1}, {'id': '2', 'amount': value}]
                request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
                with self.subTest(value=value), self.assertRaises(ValueError):
                    export_transactions(request, path)
                self.assertFalse(path.exists())
