import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import saved_rent, server


class SavedRentTests(unittest.TestCase):
    def setUp(self):
        mock = patch('baselane_mcp.saved_rent.current_workspace', return_value={'workspace': {'id': 'one'}})
        mock.start()
        self.addCleanup(mock.stop)

    def test_export_all_invoices_privately_offline_without_overwrite(self):
        rows = [{'id': str(i), 'dueDate': '2026-01-01', 'amount': '1.20',
                 'name': '=unsafe', 'propertyUnit': {'propertyId': 7, 'propertyName': '=unsafe'},
                 'invoiceCharge': {'paymentDate': '2026-01-03', 'status': 'PAID'},
                 'lateFeeDetails': {'lateFeeAmount': '2.50'}} for i in range(510)]
        source = {'invoices': rows, 'count': len(rows), 'windows_read': 1}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch('baselane_mcp.saved_rent.invoices_by_due_date', return_value=source):
                saved_rent.save(state, 'january', object(), 'DUE_DATE', '2026-01-01', '2026-01-31')
            path = Path(root) / 'invoices.csv'
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                self.assertEqual(server.export_saved_rent_invoice_snapshot_csv('january', str(path))['invoices'], 510)
                with path.open(encoding='utf-8', newline='') as handle:
                    exported = list(csv.DictReader(handle))
                self.assertEqual(len(exported), 510)
                self.assertEqual(exported[0]['name'], "'=unsafe")
                self.assertEqual(exported[0]['amount'], '1.20')
                self.assertEqual(exported[0]['propertyUnit'], '{"propertyId":7,"propertyName":"=unsafe"}')
                self.assertEqual(exported[0]['propertyUnit.propertyId'], '7')
                self.assertEqual(exported[0]['propertyUnit.propertyName'], "'=unsafe")
                self.assertEqual(exported[0]['invoiceCharge.paymentDate'], '2026-01-03')
                self.assertEqual(exported[0]['invoiceCharge.status'], 'PAID')
                self.assertEqual(exported[0]['lateFeeDetails.lateFeeAmount'], '2.50')
                if os.name != 'nt':
                    self.assertEqual(path.stat().st_mode & 0o077, 0)
                with self.assertRaises(FileExistsError):
                    server.export_saved_rent_invoice_snapshot_csv('january', str(path))
                with self.assertRaises(ValueError):
                    server.export_saved_rent_invoice_snapshot_csv('january', 'relative.csv')

    def test_export_rejects_colliding_columns_before_creating_file(self):
        capture = {'date_type': 'DUE_DATE', 'start_date': '2026-01-01', 'end_date': '2026-01-31',
                   'invoices': [{'id': 'a', 'dueDate': '2026-01-01', 'propertyUnit.propertyId': 'original'},
                                {'id': 'b', 'dueDate': '2026-01-02', 'propertyUnit': {'propertyId': 7}}]}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.saved_rent._load', return_value=capture):
            path = Path(root) / 'invoices.csv'
            with self.assertRaisesRegex(ValueError, 'collide'):
                saved_rent.export_csv(Path(root), 'january', str(path))
            self.assertFalse(path.exists())

    def test_compare_captures_offline_requires_matching_scope_and_pages_changes(self):
        old = [{'id': 'a', 'dueDate': '2026-01-01', 'state': 'OPEN'},
               {'id': 'b', 'dueDate': '2026-01-02', 'state': 'OPEN'}]
        new = [{'id': 'a', 'dueDate': '2026-01-01', 'state': 'PAID'},
               {'id': 'c', 'dueDate': '2026-01-03', 'state': 'OPEN'}]
        sources = [{'invoices': rows, 'count': len(rows), 'windows_read': 1} for rows in (old, new, new)]
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch('baselane_mcp.saved_rent.invoices_by_due_date', side_effect=sources):
                for name, end in (('before', '2026-01-31'), ('after', '2026-01-31'), ('other', '2026-01-30')):
                    saved_rent.save(state, name, object(), 'DUE_DATE', '2026-01-01', end)
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                first = server.compare_saved_rent_invoice_snapshots('before', 'after', limit=1)
                self.assertTrue(first['workspace_verified'])
                rest = server.compare_saved_rent_invoice_snapshots('before', 'after', limit=2, offset=1)
                self.assertEqual(first['counts'], {'added': 1, 'removed': 1, 'changed': 1})
                self.assertTrue(first['truncated'])
                self.assertEqual(first['changes'][0]['fields'][0]['after'], 'PAID')
                self.assertEqual([x['type'] for x in rest['changes']], ['removed', 'added'])
                self.assertEqual(rest['changes'][0]['invoice']['id'], 'b')
                self.assertEqual(first['scope']['date_type'], 'DUE_DATE')
                self.assertEqual(server.compare_saved_rent_invoice_snapshots('before', 'before')['matched'], 0)
                with self.assertRaisesRegex(ValueError, 'scopes must match'):
                    server.compare_saved_rent_invoice_snapshots('before', 'other')
                with self.assertRaises(ValueError):
                    server.compare_saved_rent_invoice_snapshots('before', 'after', limit=0)

    def test_compare_workspace_and_legacy_captures(self):
        source = {'invoices': [], 'count': 0, 'windows_read': 1}
        workspace = lambda value: {'workspace': {'id': value}}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch('baselane_mcp.saved_rent.invoices_by_due_date', return_value=source), \
                    patch('baselane_mcp.saved_rent.current_workspace', side_effect=[workspace('one'), workspace('two')]):
                with self.assertRaisesRegex(ValueError, 'changed during'):
                    saved_rent.save(state, 'changed', object(), 'DUE_DATE', '2026-01-01', '2026-01-31')
            self.assertEqual(saved_rent.list_saved(state)['total'], 0)
            with patch('baselane_mcp.saved_rent.invoices_by_due_date', return_value=source), \
                    patch('baselane_mcp.saved_rent.current_workspace', side_effect=[workspace('one'), workspace('one'), workspace('two'), workspace('two')]):
                for name in ('one', 'two'):
                    saved_rent.save(state, name, object(), 'DUE_DATE', '2026-01-01', '2026-01-31')
            with self.assertRaisesRegex(ValueError, 'different workspaces'):
                saved_rent.compare(state, 'one', 'two', allow_unverified_workspace=True)
            path = state / 'rent-invoices' / 'snapshots' / 'one.json'
            capture = json.loads(path.read_text())
            capture['version'] = 1
            del capture['workspace_id']
            path.write_text(json.dumps(capture))
            self.assertEqual(saved_rent.inspect(state, 'one')['invoice_count'], 0)
            with self.assertRaisesRegex(ValueError, 'older invoice snapshot'):
                saved_rent.compare(state, 'one', 'two')
            self.assertFalse(saved_rent.compare(state, 'one', 'two', allow_unverified_workspace=True)['workspace_verified'])

    def test_saved_aging_uses_selected_states_and_stable_pages_offline(self):
        rows = [
            {'id': 'a', 'dueDate': '2026-01-01', 'state': 'OPEN', 'amount': '5.10', 'propertyUnit': {'propertyId': 7, 'unitId': 2}},
            {'id': 'b', 'dueDate': '2026-02-01', 'state': 'OPEN', 'amount': '2.30', 'propertyUnit': {'propertyId': 7}},
            {'id': 'c', 'dueDate': '2026-01-01', 'state': 'PAID', 'amount': '100.00', 'propertyUnit': {'propertyId': 8}},
            {'id': 'd', 'dueDate': '2026-03-31', 'state': 'OPEN', 'amount': '10.00', 'propertyUnit': {'propertyId': 7}},
        ]
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            source = {'invoices': rows, 'count': len(rows), 'windows_read': 1}
            with patch('baselane_mcp.saved_rent.invoices_by_due_date', return_value=source):
                saved_rent.save(state, 'aging', object(), 'DUE_DATE', '2026-01-01', '2026-03-31', state_filter='GROUP')
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                first = server.review_saved_rent_invoice_aging('aging', '2026-03-31', ['OPEN'], limit=1, include_amounts=True)
                second = server.review_saved_rent_invoice_aging('aging', '2026-03-31', ['OPEN'], limit=1, offset=1, include_amounts=True)
                self.assertEqual((first['matched'], first['gross_invoice_amount']), (2, '7.40'))
                self.assertEqual([first['invoices'][0]['invoice']['id'], second['invoices'][0]['invoice']['id']], ['a', 'b'])
                self.assertEqual(first['baselane_filter_state'], 'GROUP')
                self.assertEqual((first['due_date_start'], first['due_date_end']), ('2026-01-01', '2026-03-31'))
                self.assertEqual(server.review_saved_rent_invoice_aging('aging', '2026-03-31', ['OPEN'], property_id='8')['matched'], 0)
                unit = server.review_saved_rent_invoice_aging('aging', '2026-03-31', ['OPEN'], unit_id='2', include_amounts=True)
                self.assertEqual((unit['matched'], unit['gross_invoice_amount']), (1, '5.10'))
                for bad_date in ('2025-12-31', '2026-04-01'):
                    with self.assertRaises(ValueError):
                        server.review_saved_rent_invoice_aging('aging', bad_date, ['OPEN'])

    def test_capture_and_offline_review_keep_pages_stable(self):
        rows = [
            {'id': 'a', 'dueDate': '2026-01-01', 'state': 'OPEN', 'amount': '1.20', 'propertyUnit': {'propertyId': 7, 'unitId': 2}},
            {'id': 'b', 'dueDate': '2026-01-02', 'state': 'PAID', 'amount': '2.30', 'propertyUnit': {'propertyId': 7, 'unitId': 3}},
        ]
        source = {'invoices': rows, 'count': 2, 'windows_read': 2}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch('baselane_mcp.saved_rent.invoices_by_due_date', return_value=source) as collector:
                saved_rent.save(state, 'january', object(), 'DUE_DATE', '2026-01-01', '2026-01-31', '2', 'OPEN')
                capture_path = state / 'rent-invoices' / 'snapshots' / 'january.json'
                if os.name != 'nt':
                    self.assertEqual(capture_path.stat().st_mode & 0o077, 0)
                self.assertEqual(collector.call_args.args[1:], ('2026-01-01', '2026-01-31', '2', 'OPEN'))
                with self.assertRaises(FileExistsError):
                    saved_rent.save(state, 'january', object(), 'DUE_DATE', '2026-01-01', '2026-01-31')
                self.assertEqual(collector.call_count, 1)
            rows.clear()
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                first = server.review_saved_rent_invoice_snapshot('january', limit=1, include_amounts=True)
                second = server.review_saved_rent_invoice_snapshot('january', limit=1, offset=1, include_amounts=True)
                self.assertEqual([first['invoices'][0]['id'], second['invoices'][0]['id']], ['a', 'b'])
                self.assertEqual(first['gross_invoice_amount'], '3.50')
                selected = server.review_saved_rent_invoice_snapshot('january', unit_id='2', include_amounts=True)
                self.assertEqual((selected['matched'], selected['gross_invoice_amount']), (1, '1.20'))
                self.assertEqual(first['states'], second['states'])
                self.assertEqual(first['lease_id'], '2')
                self.assertEqual(first['baselane_filter_state'], 'OPEN')
                self.assertIsNotNone(first['capture_started_at'])
                self.assertEqual(server.list_saved_rent_invoice_snapshots()['snapshots'], ['january'])
                info = server.inspect_saved_rent_invoice_snapshot('january')
                self.assertEqual((info['invoice_count'], info['date_type'], info['baselane_filter_state']), (2, 'DUE_DATE', 'OPEN'))
                self.assertEqual((info['start_date'], info['end_date'], info['lease_id'], info['windows_read']),
                                 ('2026-01-01', '2026-01-31', '2', 2))
                self.assertNotIn('invoices', info)
                with self.assertRaises(ValueError):
                    server.delete_saved_rent_invoice_snapshot('january')
                self.assertTrue(server.delete_saved_rent_invoice_snapshot('january', confirm=True)['deleted'])

    def test_payment_dates_and_invalid_captures(self):
        source = {'invoices': [{'id': 'a', 'invoiceCharge': {'paymentDate': '2026-02-01'}}], 'count': 1, 'windows_read': 1}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch('baselane_mcp.saved_rent.invoices_by_payment_date', return_value=source) as collector:
                saved_rent.save(state, 'paid', object(), 'PAYMENT_DATE', '2026-02-01', '2026-02-28')
                self.assertEqual(saved_rent.review(state, 'paid')['matched'], 1)
                self.assertEqual(saved_rent.inspect(state, 'paid')['date_type'], 'PAYMENT_DATE')
                with self.assertRaisesRegex(ValueError, 'due-date'):
                    saved_rent.review_aging(state, 'paid', '2026-02-28', ['PAID'])
                with self.assertRaises(ValueError):
                    saved_rent.save(state, 'invalid', object(), 'OTHER', '2026-02-01', '2026-02-28')
                with self.assertRaises(ValueError):
                    saved_rent.save(state, '../bad', object(), 'PAYMENT_DATE', '2026-02-01', '2026-02-28')
                self.assertEqual(collector.call_count, 1)
                source['count'] = 2
                with self.assertRaises(ValueError):
                    saved_rent.save(state, 'incomplete', object(), 'PAYMENT_DATE', '2026-02-01', '2026-02-28')
                self.assertEqual(saved_rent.list_saved(state)['snapshots'], ['paid'])

    def test_invalid_or_unserializable_source_does_not_leave_snapshot(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            source = {'invoices': [{'id': 'a', 'dueDate': '2026-01-01', 'extra': object()}], 'count': 1, 'windows_read': 1}
            with patch('baselane_mcp.saved_rent.invoices_by_due_date', return_value=source), self.assertRaises(TypeError):
                saved_rent.save(state, 'bad', object(), 'DUE_DATE', '2026-01-01', '2026-01-31')
            self.assertEqual(saved_rent.list_saved(state)['snapshots'], [])


if __name__ == '__main__':
    unittest.main()
