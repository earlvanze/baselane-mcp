import os
import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import saved_leases, server


class SavedLeaseTests(unittest.TestCase):
    def test_export_saved_leases_offline_without_overwrite(self):
        rows = [{'id': str(i), 'propertyName': '=unsafe' if i == 0 else 'Example',
                 'tenantProfile': {'status': 'ACTIVE'}} for i in range(205)]
        source = {'leases': rows, 'total_count': len(rows), 'pages_read': 3, 'page_size': 100}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            with patch('baselane_mcp.saved_leases.all_leases', return_value=source), \
                    patch('baselane_mcp.saved_leases.current_workspace', return_value={'workspace': {'id': 'one'}}):
                saved_leases.save(state, 'leases', object(), ['ACTIVE'])
            path = Path(root) / 'leases.csv'
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                self.assertEqual(server.export_saved_lease_snapshot_csv('leases', str(path))['leases'], 205)
                with path.open(encoding='utf-8', newline='') as handle:
                    exported = list(csv.DictReader(handle))
                self.assertEqual(len(exported), 205)
                self.assertEqual(exported[0]['propertyName'], "'=unsafe")
                self.assertEqual(json.loads(exported[0]['tenantProfile']), {'status': 'ACTIVE'})
                with self.assertRaises(FileExistsError):
                    server.export_saved_lease_snapshot_csv('leases', str(path))
                with self.assertRaises(ValueError):
                    server.export_saved_lease_snapshot_csv('leases', 'relative.csv')
            if os.name != 'nt':
                self.assertEqual(path.stat().st_mode & 0o077, 0)

    def test_capture_paginates_actual_collector_and_keeps_scope(self):
        rows = [{'id': str(i), 'state': 'ACTIVE', 'endDate': '2027-01-01',
                 'tenantProfileId': 'tenant', 'propertyUnitId': '1'} for i in range(205)]
        calls = []

        def request(payload):
            if payload['operationName'] == 'currentWorkspace':
                return {'data': {'currentWorkspace': {'id': 'workspace', 'name': 'Example'}}}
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
            with patch('baselane_mcp.saved_leases.all_leases', side_effect=sources), \
                    patch('baselane_mcp.saved_leases.current_workspace', return_value={'workspace': {'id': 'one'}}):
                saved_leases.save(state, 'before', object(), ['PENDING', 'ACTIVE'])
                saved_leases.save(state, 'after', object(), ['ACTIVE', 'PENDING'])
                saved_leases.save(state, 'other', object(), ['ACTIVE'])
            with patch.dict(os.environ, {'BASELANE_STATE_DIR': str(state)}, clear=True), \
                    patch.object(server.Connector, 'from_environment', side_effect=AssertionError('unexpected network')):
                self.assertEqual(server.list_saved_lease_snapshots()['total'], 3)
                info = server.inspect_saved_lease_snapshot('before')
                self.assertEqual(info['lease_count'], 2)
                self.assertEqual(info['requested_states'], ['ACTIVE', 'PENDING'])
                self.assertTrue(info['workspace_recorded'])
                self.assertNotIn('leases', info)
                fingerprint = server.fingerprint_saved_snapshot('before', 'leases')
                path = state / 'leases' / 'snapshots' / 'before.json'
                self.assertEqual(fingerprint['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
                self.assertTrue(server.fingerprint_saved_snapshot('before', 'leases', fingerprint['sha256'])['matches_expected'])
                self.assertFalse(server.fingerprint_saved_snapshot('before', 'leases', '0' * 64)['matches_expected'])
                path.write_bytes(path.read_bytes() + b' ')
                self.assertFalse(server.fingerprint_saved_snapshot('before', 'leases', fingerprint['sha256'])['matches_expected'])
                review = server.review_saved_lease_expirations('before', '2027-01-01', '2027-12-31')
                self.assertEqual((review['matched'], review['without_end_date']), (1, 1))
                self.assertEqual(server.review_saved_unit_leases('after', '1')['matched'], 2)
                diff = server.compare_saved_lease_snapshots('before', 'after', limit=1, offset=1)
                self.assertTrue(diff['workspace_verified'])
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
            with patch('baselane_mcp.saved_leases.all_leases', return_value=invalid), \
                    patch('baselane_mcp.saved_leases.current_workspace', return_value={'workspace': {'id': 'one'}}):
                with self.assertRaises(ValueError):
                    saved_leases.save(state, 'bad', object(), ['ACTIVE'])
            self.assertEqual(saved_leases.list_saved(state)['total'], 0)
            valid = {'leases': [], 'total_count': 0, 'pages_read': 1, 'page_size': 100}
            with patch('baselane_mcp.saved_leases.all_leases', return_value=valid) as collector, \
                    patch('baselane_mcp.saved_leases.current_workspace', return_value={'workspace': {'id': 'one'}}):
                saved_leases.save(state, 'good', object(), ['ACTIVE'])
                with self.assertRaises(FileExistsError):
                    saved_leases.save(state, 'good', object(), ['ACTIVE'])
                self.assertEqual(collector.call_count, 1)

    def test_workspace_changes_and_legacy_capture(self):
        source = {'leases': [], 'total_count': 0, 'pages_read': 1, 'page_size': 100}
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            state = Path(root) / 'state'
            workspace = lambda value: {'workspace': {'id': value}}
            with patch('baselane_mcp.saved_leases.all_leases', return_value=source), \
                    patch('baselane_mcp.saved_leases.current_workspace', side_effect=[workspace('one'), workspace('two')]):
                with self.assertRaisesRegex(ValueError, 'changed during'):
                    saved_leases.save(state, 'changed', object(), ['ACTIVE'])
            self.assertEqual(saved_leases.list_saved(state)['total'], 0)
            with patch('baselane_mcp.saved_leases.all_leases', return_value=source), \
                    patch('baselane_mcp.saved_leases.current_workspace', side_effect=[workspace('one'), workspace('one'), workspace('two'), workspace('two')]):
                saved_leases.save(state, 'one', object(), ['ACTIVE'])
                saved_leases.save(state, 'two', object(), ['ACTIVE'])
            with self.assertRaisesRegex(ValueError, 'different workspaces'):
                saved_leases.compare(state, 'one', 'two', allow_unverified_workspace=True)
            path = state / 'leases' / 'snapshots' / 'one.json'
            capture = json.loads(path.read_text())
            capture['version'] = 1
            del capture['workspace_id']
            path.write_text(json.dumps(capture))
            self.assertEqual(saved_leases.review_unit(state, 'one', '1')['matched'], 0)
            self.assertFalse(saved_leases.inspect(state, 'one')['workspace_recorded'])
            with self.assertRaisesRegex(ValueError, 'older lease snapshot'):
                saved_leases.compare(state, 'one', 'two')
            self.assertFalse(saved_leases.compare(state, 'one', 'two', allow_unverified_workspace=True)['workspace_verified'])
