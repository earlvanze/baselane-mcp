import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.cli import main
from baselane_mcp.service import InconsistentSnapshot
from baselane_mcp.tag_suggestions import suggest_tags


def row(identifier, merchant, property_id, category, day='2026-01-01', **changes):
    value = {'id': identifier, 'date': day, 'merchantName': merchant, 'propertyId': property_id,
             'tagId': category, 'pending': False, 'isSplit': False, 'isDeleted': False}
    value.update(changes)
    return value


class TagSuggestionsTests(unittest.TestCase):
    def test_consensus_conflicts_and_future_rows(self):
        rows = [row('1', 'ACME  INC', 'p1', 'c1'), row('2', ' acme inc ', 'p1', 'c1'),
                row('3', 'Acme Inc', None, None, '2026-02-02'),
                row('4', 'Acme Inc', 'p2', 'c1', '2026-02-28'),
                row('5', 'Acme Inc', 'p3', 'c2', '2026-03-01'),
                row('6', 'Acme Inc', 'p2', 'c2', pending=True)]
        result = suggest_tags(rows, '2026-02-01', '2026-02-28')
        tags = result['candidates'][0]['missing_tags']
        self.assertIsNone(tags['property']['suggested_id'])
        self.assertEqual(tags['property']['history'], [{'id': 'p1', 'count': 2}, {'id': 'p2', 'count': 1}])
        self.assertEqual(tags['category']['suggested_id'], 'c1')
        self.assertEqual(tags['category']['history'], [{'id': 'c1', 'count': 3}])

    def test_only_missing_fields_suggested_and_pages_are_stable(self):
        rows = [row('1', 'Shop', 'p', 'c'), row('2', 'shop', 'p', 'c'),
                row('3', 'shop', None, 'c'), row('4', 'shop', None, None),
                row('5', None, None, None), row('6', 'shop', None, None, isSplit=True)]
        result = suggest_tags(rows, '2026-01-01', '2026-01-31', 1, 0)
        self.assertEqual(result['matched'], 2)
        self.assertTrue(result['truncated'])
        self.assertEqual(result['candidates'][0]['missing_tags']['property']['suggested_id'], 'p')
        self.assertNotIn('category', result['candidates'][0]['missing_tags'])
        self.assertEqual(suggest_tags(rows, '2026-01-01', '2026-01-31', 1, 1)['candidates'][0]['transaction']['id'], '4')
        self.assertIsNone(suggest_tags([rows[0], rows[2]], '2026-01-01', '2026-01-31')['candidates'][0]['missing_tags']['property']['suggested_id'])

    def test_pagination_is_independent_of_source_order(self):
        rows = [row('c', 'shop', None, None), row('a', 'shop', 'p', None),
                row('b', 'shop', 'p', 'c'), row('d', 'shop', 'p', 'c')]
        for offset in range(2):
            expected = suggest_tags(rows, '2026-01-01', '2026-01-31', 1, offset)
            actual = suggest_tags(list(reversed(rows)), '2026-01-01', '2026-01-31', 1, offset)
            self.assertEqual(expected, actual)
            self.assertEqual(actual['candidates'][0]['transaction']['id'], 'ac'[offset])

    def test_invalid_rows_and_offline_command(self):
        with self.assertRaises(InconsistentSnapshot):
            suggest_tags([row('a', 'shop', [], None)], '2026-01-01', '2026-01-31')
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'ledger.json'
            path.write_text(json.dumps({'transactions': [row('a', 'shop', None, None)]}), encoding='utf-8')
            output = io.StringIO()
            with patch('sys.argv', ['baselane-workflows', 'suggest-tags', '--ledger', str(path),
                                    '--start-date', '2026-01-01', '--end-date', '2026-01-31']), redirect_stdout(output):
                main()
            self.assertEqual(json.loads(output.getvalue())['matched'], 1)


if __name__ == '__main__':
    unittest.main()
