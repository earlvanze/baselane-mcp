import sys
import random
from datetime import date, timedelta
from decimal import localcontext
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.operations import (_other_account_indices, balance_rollforward,
                                    transfer_candidates, preview_retag, transactions_query)


class OperationTests(unittest.TestCase):
    def test_rollforward_both_directions_and_pending(self):
        rows = [{'id': 'a', 'date': '2026-02-02', 'amount': '-10.00', 'pending': False},
                {'id': 'b', 'date': '2026-02-03', 'amount': '5.00', 'pending': True}]
        self.assertEqual(balance_rollforward('2026-02-01', '100', '2026-02-03', rows, True)['balance'], '90.00')
        self.assertEqual(balance_rollforward('2026-02-03', '90', '2026-02-01', rows, True)['balance'], '100.00')
        with self.assertRaises(ValueError):
            balance_rollforward('2026-02-01', '100', '2026-02-03', rows, False)
        with self.assertRaises(ValueError):
            balance_rollforward('2026-02-01', '100', '2026-02-03', rows * 2, True)

    def test_rollforward_preserves_full_decimal_precision(self):
        rows = [{'id': 'a', 'date': '2026-02-02',
                 'amount': '0.00000000000000000000000000001', 'pending': False}]
        start = '12345678901234567890123456789.01'
        end = '12345678901234567890123456789.01000000000000000000000000001'
        with localcontext() as context:
            context.prec = 3
            self.assertEqual(balance_rollforward('2026-02-01', start, '2026-02-02', rows, True)['balance'], end)
        self.assertEqual(balance_rollforward('2026-02-02', end, '2026-02-01', rows, True)['balance'],
                         '12345678901234567890123456789.01000000000000000000000000000')

    def test_transfer_suggestions_require_distinct_accounts_and_do_not_assert_match(self):
        rows = [{'id': 'a', 'account': 'one', 'date': '2026-02-01', 'amount': '-10'},
                {'id': 'b', 'account': 'two', 'date': '2026-02-03', 'amount': '10'},
                {'id': 'c', 'account': 'one', 'date': '2026-02-01', 'amount': '10'}]
        result = transfer_candidates(rows)
        self.assertEqual(result['candidates'], [{'row_id': 'a', 'counterpart_id': 'b', 'lag_days': 2}])
        self.assertEqual(result['status'], 'review_required')

    def test_transfer_matching_preserves_large_decimal_precision(self):
        rows = [{'id': 'a', 'account': 'one', 'date': '2026-01-01', 'amount': '-12345678901234567890123456789.01'},
                {'id': 'b', 'account': 'two', 'date': '2026-01-01', 'amount': '12345678901234567890123456789.01'}]
        self.assertEqual(transfer_candidates(rows)['matched'], 1)

    def test_transfer_matching_matches_brute_force_and_paginates(self):
        rng = random.Random(42)
        origin = date(2026, 1, 1)
        rows = [{'id': str(i), 'account': str(rng.randrange(4)),
                 'date': (origin + timedelta(days=rng.randrange(30))).isoformat(),
                 'amount': str(rng.randrange(-5, 6))} for i in range(250)]
        expected = []
        for i, first in enumerate(rows):
            for second in rows[i + 1:]:
                lag = abs((date.fromisoformat(first['date']) - date.fromisoformat(second['date'])).days)
                if (int(first['amount']) != 0 and int(first['amount']) == -int(second['amount'])
                        and first['account'] != second['account'] and lag <= 3):
                    expected.append({'row_id': first['id'], 'counterpart_id': second['id'], 'lag_days': lag})
        result = transfer_candidates(rows, 3)
        self.assertEqual(result['candidates'], expected)
        self.assertEqual(result['matched'], len(expected))
        page = transfer_candidates(rows, 3, limit=7, offset=5)
        self.assertEqual(page['candidates'], expected[5:12])
        self.assertEqual(page['matched'], len(expected))
        self.assertTrue(page['truncated'])
        self.assertFalse(transfer_candidates(rows, 3, limit=7, offset=len(expected))['truncated'])
        for kwargs in ({'limit': 0}, {'limit': True}, {'offset': -1}, {'offset': True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                transfer_candidates(rows, **kwargs)

    def test_transfer_matching_pages_dense_repeated_amounts(self):
        rows = ([{'id': f'debit-{i}', 'account': 'a', 'date': '2026-01-01', 'amount': '-10'}
                 for i in range(2000)] +
                [{'id': f'credit-{i}', 'account': 'b', 'date': '2026-01-01', 'amount': '10'}
                 for i in range(2000)])
        result = transfer_candidates(rows, limit=1, offset=3_999_999)
        self.assertEqual(result['matched'], 4_000_000)
        self.assertEqual(result['candidates'], [{'row_id': 'debit-1999',
                                                  'counterpart_id': 'credit-1999', 'lag_days': 0}])
        self.assertFalse(result['truncated'])
        for row in rows:
            row['account'] = 'a'
        self.assertEqual(transfer_candidates(rows, limit=1)['matched'], 0)

    def test_account_filter_skips_long_runs_without_scanning_them(self):
        class CountedList(list):
            reads = 0

            def __getitem__(self, index):
                self.reads += 1
                return super().__getitem__(index)

        all_rows = CountedList(range(100_000))
        same = list(range(99_999))
        self.assertEqual(list(_other_account_indices(all_rows, same, 20_000)), [99_999])
        self.assertLess(all_rows.reads, 100)
        self.assertEqual(list(_other_account_indices(list(range(10)), [1, 2, 4, 8], 2)),
                         [3, 5, 6, 7, 9])

    def test_retag_digest_binds_identity_and_evidence(self):
        row = {'id': 'a', 'date': '2026-02-01', 'account_id': 'one', 'amount': '-10.00', 'property_id': ''}
        first = preview_retag(row, 'property-a', 'verified evidence')
        self.assertEqual(first, preview_retag(row, 'property-a', 'verified evidence'))
        self.assertNotEqual(first['sha256'], preview_retag(row, 'property-a', 'other evidence')['sha256'])
        with self.assertRaises(ValueError):
            preview_retag(row, '', 'verified evidence')

    def test_query_is_fixed_read_only_and_validates_pagination(self):
        payload = transactions_query(1, 200)
        self.assertTrue(payload['query'].startswith('query Transactions'))
        self.assertEqual(payload['variables']['input']['pageLimit'], 200)
        from graphql import parse
        data = parse(payload['query']).definitions[0].selection_set.selections[0].selection_set.selections[1]
        fields = {field.name.value for field in data.selection_set.selections}
        self.assertTrue({'time', 'isExternal', 'isReviewedByUser', 'tagRuleId', 'propertyRuleId',
                         'originalTransaction', 'isDocumentUploaded', 'linkedAssetId', 'linkedLoanId'} <= fields)
        with self.assertRaises(ValueError):
            transactions_query(0)
        with self.assertRaises(ValueError):
            transactions_query(1, 501)
        with self.assertRaises(ValueError):
            transactions_query(1, 9)
        self.assertEqual(transactions_query(1, 10)['variables']['input']['pageLimit'], 10)


if __name__ == '__main__':
    unittest.main()
