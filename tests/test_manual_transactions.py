import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.connector import Connector
from baselane_mcp.manual_transactions import preview_manual_transaction, apply_manual_transaction, get_manual_receipt
from baselane_mcp.retag import RetagError, UncertainWrite


def preview(note='Accrual'):
    return preview_manual_transaction('Example expense', '-10.50', '2026-01-31', 'property', 'category', note, 'reviewed invoice')


def live_row(note='Accrual'):
    return {'id': '123', 'merchantName': 'Example expense', 'amount': -10.5, 'date': '2026-01-31', 'propertyId': 'property', 'tagId': 'category', 'bankAccountId': None, 'isManual': True, 'isDeleted': False, 'note': note}


class ManualTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start(); self.addCleanup(mock.stop)
        self.connector = Connector(base / 'headers', base / 'state')
        self.calls = []
        self.rows = []
        self.connector._request = self.request

    def request(self, payload):
        op = payload['operationName']; self.calls.append(op)
        if op == 'Transactions':
            return {'data': {'transactions': {'total': len(self.rows), 'data': copy.deepcopy(self.rows)}}}
        if op == 'createTransaction':
            assert payload['variables']['bankAccountId'] is None
            assert payload['variables']['amount'] == -10.5
            self.rows.append(live_row())
            return {'data': {'createTransaction': {'id': '123'}}}
        if op == 'ManualTransactionRead':
            return {'data': {'transactionById': copy.deepcopy(self.rows[0])}}
        raise AssertionError(op)

    def test_create_and_verify_replay_blocked(self):
        p = preview()
        self.assertEqual(apply_manual_transaction(self.connector, **{'proposal': p['proposal'], 'digest': p['sha256']})['status'], 'verified')
        self.assertEqual(get_manual_receipt(self.connector, p['proposal'], p['sha256'])['transaction_id'], '123')
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertEqual(self.calls.count('createTransaction'), 1)

    def test_existing_entry_and_changed_proposal_blocked(self):
        p = preview(); self.rows = [live_row()]
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertNotIn('createTransaction', self.calls)
        p['proposal']['amount'] = '-11.00'
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])

    def test_uncertain_write_is_durable_and_note_cannot_bypass(self):
        original = self.request
        def fail(payload):
            if payload['operationName'] == 'createTransaction':
                self.calls.append('createTransaction'); raise TimeoutError()
            return original(payload)
        self.connector._request = fail
        p = preview()
        with self.assertRaises(UncertainWrite):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertEqual(get_manual_receipt(self.connector, p['proposal'], p['sha256'])['status'], 'applying')
        other = preview('different note')
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, other['proposal'], other['sha256'])
        self.assertEqual(self.calls.count('createTransaction'), 1)

    def test_mismatch_and_incomplete_snapshot_fail_closed(self):
        p = preview(); self.rows = [{'id': 'incomplete'}]
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertNotIn('createTransaction', self.calls)
        self.rows = []
        original = self.request
        def mismatch(payload):
            result = original(payload)
            if payload['operationName'] == 'ManualTransactionRead':
                result['data']['transactionById']['note'] = 'wrong'
            return result
        self.connector._request = mismatch
        with self.assertRaises(UncertainWrite):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertEqual(get_manual_receipt(self.connector, p['proposal'], p['sha256'])['status'], 'applying')

    def test_invalid_amount_and_dates(self):
        for amount in ('0', 'NaN', '1.001'):
            with self.subTest(amount=amount), self.assertRaises(RetagError):
                preview_manual_transaction('Expense', amount, '2026-01-01', 'p', 'c', 'note', 'evidence')
        with self.assertRaises(RetagError):
            preview_manual_transaction('Expense', '1.00', '20260101', 'p', 'c', 'note', 'evidence')
