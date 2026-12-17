import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import saved_leases, server


class SavedLeaseTests(unittest.TestCase):
    def test_capture_paginates_actual_collector_and_keeps_scope(self):
        rows = [{'id': str(i), 'state': 'ACTIVE', 'endDate': '2027-01-01',
                 'tenantProfileId': 'tenant', 'propertyUnitId': '1'} for i in range(205)]
        calls = []

        def request(payload):
            filters = payload['variables']['input']
            calls.append(filters)
            start = (filters['page'] - 1) * filters['pageLimit']
            return {'data': {'leases': {'totalCount': len(rows),
                                       'leases': rows[start:start + filters['pageLimit']]}}}

        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            result = saved_leases.save(state, 'all', request, ['ACTIVE'], 100, 'tenant')
            self.assertEqual(result['leases'], 205)
            self.assertEqual([call['page'] for call in calls], [1, 2, 3])
            self.assertTrue(all(call['tenantProfileId'] == 'tenant' for call in calls))
            self.assertEqual(saved_leases.review_unit(state, 'all', '1', limit=10, offset=200)['matched'], 205)

    def test_capture_compare_and_review_offline(self):
        old = [{'id': 'a', 'state': 'ACTIVE', 'endDate': '2027-01-01', 'propertyUnitId': '1'},
               {'id': 'b', 'state': 'ACTIVE', 'endDate': None, 'propertyUnitId': '2'}]
        new = [{'id': 'a', 'state': 'ACTIVE', 'endDate': '2027-02-01', 'propertyUnitId': '1'},
               {'id': 'c', 'state': 'ACTIVE', 'endDate': '2027-03-01', 'propertyUnitId': '1'}]
        sources = [{'leases': rows, 'total_count': len(rows), 'pages_read': 1, 'page_size': 100}
                   for rows in (old, new, new)]
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch('baselane_mcp.saved_leases.all_leases', side_effect=sources):
                saved_leases.save(state, 'before', object(), ['PENDING', 'ACTIVE'])
                saved_leases.save(state, 'after', object(), ['ACTIVE', 'PENDING'])
                saved_leases.save(state, 'other', object(), ['ACTIVE'])
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                self.assertEqual(server.list_saved_lease_snapshots()['total'], 3)
                review = server.review_saved_lease_expirations('before', '2027-01-01', '2027-12-31')
                self.assertEqual((review['matched'], review['without_end_date']), (1, 1))
                self.assertEqual(server.review_saved_unit_leases('after', '1')['matched'], 2)
                diff = server.compare_saved_lease_snapshots('before', 'after', limit=1, offset=1)
                self.assertEqual(diff['counts'], {'added': 1, 'removed': 1, 'changed': 1})
                self.assertEqual(len(diff['changes']), 1)
                with self.assertRaisesRegex(ValueError, 'scopes'):
                    server.compare_saved_lease_snapshots('before', 'other')
                with self.assertRaises(ValueError):
                    server.delete_saved_lease_snapshot('before')
                self.assertTrue(server.delete_saved_lease_snapshot('before', confirm=True)['deleted'])
            if os.name != 'nt':
                self.assertEqual((state / 'leases' / 'snapshots' / 'after.json').stat().st_mode & 0o077, 0)

    def test_capture_rejects_bad_data_and_existing_name(self):
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            invalid = {'leases': [{'id': 'a'}, {'id': 'a'}], 'total_count': 2, 'pages_read': 1, 'page_size': 100}
            with patch('baselane_mcp.saved_leases.all_leases', return_value=invalid):
                with self.assertRaises(ValueError):
                    saved_leases.save(state, 'bad', object(), ['ACTIVE'])
            self.assertEqual(saved_leases.list_saved(state)['total'], 0)
            valid = {'leases': [], 'total_count': 0, 'pages_read': 1, 'page_size': 100}
            with patch('baselane_mcp.saved_leases.all_leases', return_value=valid) as collector:
                saved_leases.save(state, 'good', object(), ['ACTIVE'])
                with self.assertRaises(FileExistsError):
                    saved_leases.save(state, 'good', object(), ['ACTIVE'])
                self.assertEqual(collector.call_count, 1)
