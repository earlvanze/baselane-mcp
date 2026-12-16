import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.connector import Connector
from baselane_mcp.retag import RetagError, UncertainWrite
from baselane_mcp.server import apply_manual_transaction_deletion


class ManualDeleteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        headers = root / 'headers.json'
        headers.write_text('{}'); headers.chmod(0o600)
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start(); self.addCleanup(mock.stop)
        self.connector = Connector(headers, root / 'state')
        self.row = {'id': 'a', 'date': '2026-01-01', 'amount': '-10', 'bankAccountId': None,
                    'propertyId': 'p', 'tagId': 'c', 'pending': False, 'isDeleted': False,
                    'isManual': True, 'parentId': None, 'isSplit': False, 'splitTransactions': [],
                    'merchantName': 'Example', 'note': 'Duplicate'}
        self.connector.read_split_parent = lambda _: dict(self.row)
        self.calls = []

    def send(self, payload):
        self.calls.append(payload)
        self.row['isDeleted'] = True
        return {'data': {'updateTransactions': [{'id': 'a', 'isDeleted': True}]}}

    def test_structured_note_is_preserved_in_deletion_preview(self):
        self.row['note'] = {'text': 'Duplicate', 'format': 'plain'}
        self.connector._request = self.send
        proposal = self.connector.preview_manual_delete('a', 'reviewed')
        self.row['note']['format'] = 'changed'
        with self.assertRaises(RetagError):
            self.connector.apply_manual_delete(proposal['proposal'], proposal['sha256'])
        self.assertFalse(self.calls)
        self.row['note']['format'] = 'plain'
        self.assertEqual(self.connector.apply_manual_delete(proposal['proposal'], proposal['sha256'])['status'], 'verified')

    def test_exact_approval_deletes_and_verifies(self):
        proposal = self.connector.preview_manual_delete('a', 'duplicate entry')
        self.connector._request = self.send
        receipt = self.connector.apply_manual_delete(proposal['proposal'], proposal['sha256'])
        self.assertEqual(receipt['status'], 'verified')
        self.assertEqual(self.calls[0]['variables']['input'], [{'id': 'a', 'isDeleted': True, 'isReviewedByUser': True}])
        self.assertEqual(self.connector.retag_receipts(['a'])['receipts'][0]['status'], 'verified')
        with self.assertRaises(RetagError):
            self.connector.apply_manual_delete(proposal['proposal'], proposal['sha256'])
        self.assertEqual(len(self.calls), 1)

    def test_rejects_bank_or_split_entries_and_changed_preview(self):
        for field, value in [('isManual', False), ('bankAccountId', '1'), ('parentId', 'parent'),
                             ('isSplit', True), ('splitTransactions', [{'id': 'child'}])]:
            with self.subTest(field=field):
                original = self.row[field]; self.row[field] = value
                with self.assertRaises(RetagError):
                    self.connector.preview_manual_delete('a', 'reviewed')
                self.row[field] = original
        proposal = self.connector.preview_manual_delete('a', 'reviewed')
        self.row['note'] = 'changed'
        self.connector._request = self.send
        with self.assertRaises(RetagError):
            self.connector.apply_manual_delete(proposal['proposal'], proposal['sha256'])
        self.assertEqual(self.calls, [])
        with self.assertRaises(ValueError):
            apply_manual_transaction_deletion(proposal['proposal'], proposal['sha256'])

    def test_timeout_preserves_uncertain_receipt_and_blocks_retag(self):
        proposal = self.connector.preview_manual_delete('a', 'reviewed')
        self.connector._request = lambda _: (_ for _ in ()).throw(TimeoutError())
        with self.assertRaises(UncertainWrite):
            self.connector.apply_manual_delete(proposal['proposal'], proposal['sha256'])
        self.assertEqual(self.connector.retag_receipts(['a'])['receipts'][0]['status'], 'applying')
        self.connector.read = lambda _: dict(self.row)
        retag = self.connector.preview('a', 'other', 'reviewed')
        with self.assertRaises(RetagError):
            self.connector.apply(retag['proposal'], retag['sha256'])


if __name__ == '__main__':
    unittest.main()
