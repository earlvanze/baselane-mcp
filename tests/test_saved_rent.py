import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import saved_rent, server


class SavedRentTests(unittest.TestCase):
    def test_capture_and_offline_review_keep_pages_stable(self):
        rows = [
            {'id': 'a', 'dueDate': '2026-01-01', 'state': 'OPEN', 'amount': '1.20', 'propertyUnit': {'propertyId': 7}},
            {'id': 'b', 'dueDate': '2026-01-02', 'state': 'PAID', 'amount': '2.30', 'propertyUnit': {'propertyId': 7}},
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
                self.assertEqual(first['states'], second['states'])
                self.assertEqual(first['lease_id'], '2')
                self.assertEqual(first['baselane_filter_state'], 'OPEN')
                self.assertIsNotNone(first['capture_started_at'])
                self.assertEqual(server.list_saved_rent_invoice_snapshots()['snapshots'], ['january'])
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
