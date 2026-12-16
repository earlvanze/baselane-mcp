import unittest
import io
import json
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.cli import main
from baselane_mcp.server import prepare_live_tag_review, prepare_tag_review
from baselane_mcp.service import InconsistentSnapshot
from baselane_mcp.tag_review import review_tags


def row(identifier, property_id=None, category_id=None, **changes):
    result = {'id': identifier, 'date': '2026-01-15T23:00:00-05:00', 'propertyId': property_id,
              'tagId': category_id, 'pending': False, 'isSplit': False, 'isDeleted': False}
    result.update(changes)
    return result


class TagReviewTests(unittest.TestCase):
    def test_cli_reviews_saved_snapshot_without_connecting(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'ledger.json'
            path.write_text(json.dumps({'transactions': [row('a'), row('b', 'property', None)]}))
            args = ['baselane-workflows', 'review-tags', '--ledger', str(path), '--start-date', '2026-01-01',
                    '--end-date', '2026-01-31', '--limit', '1', '--offset', '1']
            output = io.StringIO()
            with patch('sys.argv', args), patch('baselane_mcp.connector.Connector.from_environment', side_effect=AssertionError('network')), redirect_stdout(output):
                main()
            result = json.loads(output.getvalue())
            self.assertEqual((result['matched'], result['candidates'][0]['transaction']['id']), (2, 'b'))
            self.assertIn('freshness are not verified', result['source'])

    def test_duplicate_and_invalid_ids_are_rejected(self):
        for rows in ([row('a'), row('a')], [row(True)], [row({})]):
            with self.subTest(rows=rows), self.assertRaises(InconsistentSnapshot):
                review_tags(rows, '2026-01-01', '2026-01-31')

    def test_counts_union_once_and_pages_results(self):
        rows = [row('a', None, 'tag'), row('b', 'property', None), row('c'),
                row('d', 'property', 'tag'), row('parent', isSplit=True),
                row('pending', pending=True), row('outside', date='2026-02-01')]
        report = review_tags(rows, '2026-01-01', '2026-01-31', limit=1, offset=1)
        self.assertEqual(report['counts'], {'missing_property': 2, 'missing_category': 2, 'missing_both': 1})
        self.assertEqual((report['matched'], report['truncated']), (3, True))
        self.assertEqual(report['candidates'][0]['transaction']['id'], 'b')
        self.assertEqual(review_tags(rows, '2026-01-01', '2026-01-31', include_pending=True)['matched'], 4)

    def test_incomplete_or_invalid_fields_stop_review(self):
        for invalid in (dict(row('a'), isSplit=None), dict(row('a'), propertyId={}),
                        dict(row('a'), date='2026-01-15Tbad')):
            with self.subTest(invalid=invalid), self.assertRaises((ValueError, InconsistentSnapshot)):
                review_tags([invalid], '2026-01-01', '2026-01-31')

    def test_pagination_is_independent_of_source_order(self):
        rows = [row('c'), row('a', 'property'), row('b', category_id='tag')]
        for offset in range(3):
            expected = review_tags(rows, '2026-01-01', '2026-01-31', limit=1, offset=offset)
            actual = review_tags(list(reversed(rows)), '2026-01-01', '2026-01-31', limit=1, offset=offset)
            self.assertEqual(expected, actual)
            self.assertEqual(actual['candidates'][0]['transaction']['id'], 'abc'[offset])

    def test_offline_mcp_tool_uses_supplied_rows_without_connecting(self):
        rows = [row('a', None, 'tag'), row('b', 'property', None)]
        with patch('baselane_mcp.server.Connector.from_environment', side_effect=AssertionError('network')):
            result = prepare_tag_review(rows, '2026-01-01', '2026-01-31', limit=1, offset=1)
        self.assertEqual(result['counts'], {'missing_property': 1, 'missing_category': 1, 'missing_both': 0})
        self.assertEqual(result['candidates'][0]['transaction']['id'], 'b')
        self.assertIn('freshness are not verified', result['source'])

    def test_live_tool_reads_snapshot_and_validates_before_network(self):
        rows = [row('a', None, 'tag'), row('b', 'property', None)]
        with patch('baselane_mcp.server.Connector.from_environment') as factory:
            factory.return_value._request.return_value = {'data': {'transactions': {'total': 2, 'data': rows}}}
            result = prepare_live_tag_review('2026-01-01', '2026-01-31')
            self.assertEqual(result['matched'], 2)
            self.assertEqual(factory.return_value._request.call_count, 1)
            factory.reset_mock()
            with self.assertRaises(ValueError):
                prepare_live_tag_review('2026-02-01', '2026-01-01')
            factory.assert_not_called()


if __name__ == '__main__':
    unittest.main()
