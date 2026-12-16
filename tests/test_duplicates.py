import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.cli import main
from baselane_mcp.duplicates import review_duplicates
from baselane_mcp.service import InconsistentSnapshot


def row(ident, **changes):
    value = {'id': ident, 'date': '2026-01-03', 'amount': '-10.00', 'merchantName': 'Shop Name',
             'bankAccountId': 'a', 'pending': False, 'isSplit': False, 'isDeleted': False}
    value.update(changes)
    return value


class DuplicateReviewTests(unittest.TestCase):
    def test_grouping_and_exclusions(self):
        rows = [row('1'), row('2', merchantName=' shop  NAME ', amount='-10'),
                row('3', bankAccountId='b'), row('4', date='2026-01-04'),
                row('5', amount='10'), row('6', pending=True), row('7', isSplit=True),
                row('8', isDeleted=True), row('9', merchantName=None),
                row('10', bankAccountId=None), row('11', bankAccountId=None)]
        result = review_duplicates(rows, '2026-01-01', '2026-01-31', limit=1)
        self.assertEqual(result['matched_groups'], 2)
        self.assertTrue(result['truncated'])
        self.assertEqual([x['id'] for x in result['groups'][0]['transactions']], ['1', '2'])
        self.assertEqual([x['id'] for x in review_duplicates(rows, '2026-01-01', '2026-01-31',
                         limit=1, offset=1)['groups'][0]['transactions']], ['10', '11'])
        self.assertEqual(len(review_duplicates(rows, '2026-01-01', '2026-01-31', True)['groups'][0]['transactions']), 3)

    def test_result_pages_are_stable_when_input_order_changes(self):
        rows = [row('z'), row('y'), row('b', bankAccountId='b'), row('a', bankAccountId='b')]
        for offset in (0, 1):
            expected = review_duplicates(rows, '2026-01-01', '2026-01-31', limit=1, offset=offset)
            reordered = review_duplicates(list(reversed(rows)), '2026-01-01', '2026-01-31',
                                          limit=1, offset=offset)
            self.assertEqual(expected, reordered)
        self.assertEqual([item['id'] for item in expected['groups'][0]['transactions']], ['y', 'z'])

    def test_invalid_snapshots_and_cli(self):
        for rows in ([row('1'), row('1')], [row('1', amount='NaN')], [row('1', pending=None)]):
            with self.assertRaises(InconsistentSnapshot):
                review_duplicates(rows, '2026-01-01', '2026-01-31')
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'ledger.json'
            path.write_text(json.dumps({'transactions': [row('1'), row('2')]}), encoding='utf-8')
            output = io.StringIO()
            with patch('sys.argv', ['baselane-workflows', 'review-duplicates', '--ledger', str(path),
                                    '--start-date', '2026-01-01', '--end-date', '2026-01-31']), redirect_stdout(output):
                main()
            self.assertEqual(json.loads(output.getvalue())['matched_groups'], 1)


if __name__ == '__main__':
    unittest.main()
