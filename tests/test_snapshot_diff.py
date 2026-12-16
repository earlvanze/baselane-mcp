import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.cli import main
from baselane_mcp.service import InconsistentSnapshot
from baselane_mcp.snapshot_diff import compare_snapshots


class SnapshotDiffTests(unittest.TestCase):
    def test_changes_missing_fields_and_pagination(self):
        before = [{'id': '2', 'tagId': None, 'amount': '1'}, {'id': '1'},
                  {'id': '4', 'nested': {'a': 1, 'b': 2}}]
        after = [{'id': '2', 'amount': '2'}, {'id': '3'},
                 {'id': '4', 'nested': {'b': 2, 'a': 1}}]
        result = compare_snapshots(before, after, 1, 1)
        self.assertEqual(result['counts'], {'added': 1, 'removed': 1, 'changed': 1})
        self.assertTrue(result['truncated'])
        change = result['changes'][0]
        self.assertEqual(change['id'], '2')
        self.assertEqual(change['fields'][1], {'field': 'tagId', 'before_present': True, 'before': None,
                                               'after_present': False, 'after': None})
        self.assertEqual(compare_snapshots(before, after, 1, 2)['changes'][0]['type'], 'added')

    def test_rejects_bad_ids_and_distinguishes_json_types(self):
        for rows in ([{'id': 1}, {'id': '1'}], [{'id': True}], [{'id': 'x', 'v': float('nan')} ]):
            with self.assertRaises(InconsistentSnapshot):
                compare_snapshots(rows, [])
        self.assertEqual(compare_snapshots([{'id': 1, 'v': True}], [{'id': 1, 'v': 1}])['counts']['changed'], 1)

    def test_offline_command(self):
        with tempfile.TemporaryDirectory() as root:
            old, new = Path(root) / 'old.json', Path(root) / 'new.json'
            old.write_text(json.dumps({'transactions': []}), encoding='utf-8')
            new.write_text(json.dumps({'transactions': [{'id': 'x'}]}), encoding='utf-8')
            output = io.StringIO()
            with patch('sys.argv', ['baselane-workflows', 'compare-transactions', '--before', str(old),
                                    '--after', str(new)]), redirect_stdout(output):
                main()
            self.assertEqual(json.loads(output.getvalue())['counts']['added'], 1)


if __name__ == '__main__':
    unittest.main()
