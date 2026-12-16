import unittest
from unittest.mock import patch

from baselane_mcp.rent_review import review_invoice_aging
from baselane_mcp.server import review_live_rent_invoice_aging


class RentReviewTests(unittest.TestCase):
    def test_age_buckets_paging_and_current_state(self):
        rows = [dict(id=str(n), state='OPEN', dueDate=day) for n, day in enumerate(
            ['2026-03-31', '2026-03-01', '2026-02-28', '2026-01-30', '2026-01-29', '2025-12-31', '2025-12-30'])]
        rows.append(dict(id='paid', state='PAID', dueDate='2025-01-01'))
        result = review_invoice_aging(rows, '2026-03-31', ['OPEN'], limit=2, offset=1)
        self.assertEqual(result['bucket_counts'], {'1_30': 1, '31_60': 2, '61_90': 2, 'over_90': 1})
        self.assertEqual(result['matched'], 6)
        self.assertEqual([item['invoice']['id'] for item in result['invoices']], ['5', '4'])
        self.assertTrue(result['truncated'])

    def test_invalid_or_duplicate_records_fail(self):
        for rows in ([{'id': 'a', 'state': 'OPEN', 'dueDate': None}],
                     [{'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01'}] * 2,
                     [{'id': 'a', 'state': None, 'dueDate': '2026-01-01'}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                review_invoice_aging(rows, '2026-03-31', ['OPEN'])
        for states in ([], ['OPEN', 'OPEN'], [None]):
            with self.subTest(states=states), self.assertRaises(ValueError):
                review_invoice_aging([], '2026-03-31', states)

    def test_live_wrapper_reports_upstream_count_and_validates_before_request(self):
        row = {'id': 'a', 'state': 'AWAITING_VERIFICATION', 'dueDate': '2026-01-01'}
        with patch('baselane_mcp.server.Connector.from_environment') as connector, \
             patch('baselane_mcp.server._invoices', return_value={'invoices': [row], 'count': 2}) as query:
            result = review_live_rent_invoice_aging('2026-03-31', 'PAYMENT_OUTSTANDING')
            self.assertEqual(result['baselane_count'], 2)
            self.assertEqual(result['matched'], 1)
            self.assertEqual(result['states'], ['AWAITING_VERIFICATION'])
            self.assertEqual(result['baselane_filter_state'], 'PAYMENT_OUTSTANDING')
            query.assert_called_once_with(connector.return_value._request, state='PAYMENT_OUTSTANDING')
            with self.assertRaises(ValueError):
                review_live_rent_invoice_aging('invalid', 'OPEN')
            self.assertEqual(query.call_count, 1)
            query.return_value = {'invoices': [], 'count': 0}
            self.assertEqual(review_live_rent_invoice_aging('2026-03-31', 'PAYMENT_OUTSTANDING')['states'], [])
