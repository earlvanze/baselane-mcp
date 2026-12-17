import copy
from contextlib import closing
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.connector import Connector
from baselane_mcp.manual_transactions import preview_manual_transaction, apply_manual_transaction, get_manual_receipt, list_manual_receipts, resolve_manual_receipt, list_manual_resolutions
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
        recovered = list_manual_receipts(self.connector)
        self.assertEqual(recovered['receipts'][0]['proposal'], p['proposal'])
        self.assertEqual(recovered['receipts'][0]['sha256'], p['sha256'])
        self.assertEqual(recovered['receipts'][0]['status'], 'verified')

    def test_optional_unit_and_entity_are_sent_and_verified(self):
        original = self.request
        def request(payload):
            if payload['operationName'] == 'createTransaction':
                self.assertEqual((payload['variables']['unitId'], payload['variables']['entityId']), ('unit', 12))
            result = original(payload)
            if payload['operationName'] == 'ManualTransactionRead':
                self.assertIn('unitId entityId', payload['query'])
                result['data']['transactionById'].update({'unitId': 'unit', 'entityId': 12})
            return result
        self.connector._request = request
        p = preview_manual_transaction('Example expense', '-10.50', '2026-01-31', 'property', 'category',
                                       'Accrual', 'reviewed invoice', 'unit', 12)
        self.assertEqual(p['proposal']['version'], 2)
        self.assertEqual(apply_manual_transaction(self.connector, p['proposal'], p['sha256'])['status'], 'verified')
        self.assertEqual(get_manual_receipt(self.connector, p['proposal'], p['sha256'])['status'], 'verified')

    def test_optional_field_readback_mismatch_is_uncertain(self):
        original = self.request
        def request(payload):
            result = original(payload)
            if payload['operationName'] == 'ManualTransactionRead':
                result['data']['transactionById'].update({'unitId': 'other', 'entityId': 12})
            return result
        self.connector._request = request
        p = preview_manual_transaction('Example expense', '-10.50', '2026-01-31', 'property', 'category',
                                       'Accrual', 'reviewed invoice', 'unit', 12)
        with self.assertRaises(UncertainWrite):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertEqual(get_manual_receipt(self.connector, p['proposal'], p['sha256'])['status'], 'applying')

    def test_entity_readback_mismatch_is_uncertain(self):
        original = self.request
        def request(payload):
            result = original(payload)
            if payload['operationName'] == 'ManualTransactionRead':
                result['data']['transactionById']['entityId'] = 13
            return result
        self.connector._request = request
        p = preview_manual_transaction('Example expense', '-10.50', '2026-01-31', 'property', 'category',
                                       'Accrual', 'reviewed invoice', entity_id=12)
        with self.assertRaises(UncertainWrite):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertEqual(get_manual_receipt(self.connector, p['proposal'], p['sha256'])['status'], 'applying')

    def test_optional_field_validation(self):
        for unit, entity in (('', None), (' unit ', None), (None, True), (None, 0), (None, 1 << 31)):
            with self.subTest(unit=unit, entity=entity), self.assertRaises(RetagError):
                preview_manual_transaction('Example expense', '-10.50', '2026-01-31', 'property', 'category',
                                           'Accrual', 'reviewed invoice', unit, entity)

    def test_created_entry_with_structured_note_is_verified(self):
        original = self.request
        def request(payload):
            result = original(payload)
            if payload['operationName'] == 'ManualTransactionRead':
                result['data']['transactionById']['note'] = {'text': 'Accrual'}
            return result
        self.connector._request = request
        p = preview()
        self.assertEqual(apply_manual_transaction(self.connector, p['proposal'], p['sha256'])['status'], 'verified')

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
        self.assertEqual(list_manual_receipts(self.connector)['receipts'][0]['proposal'], p['proposal'])
        other = preview('different note')
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, other['proposal'], other['sha256'])
        self.assertEqual(self.calls.count('createTransaction'), 1)

    def test_investigated_absence_allows_new_preview_and_preserves_original(self):
        original_request = self.request
        def timeout(payload):
            if payload['operationName'] == 'createTransaction': raise TimeoutError()
            return original_request(payload)
        self.connector._request = timeout
        p = preview()
        with self.assertRaises(UncertainWrite):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        key = list_manual_receipts(self.connector)['receipts'][0]['entry_key']
        for outcome, evidence, confirm in [('verified_not_created', 'checked', False), ('unknown', 'checked', True),
                                           ('verified_created', '', True)]:
            with self.assertRaises(RetagError):
                resolve_manual_receipt(self.connector, key, p['sha256'], outcome, evidence, confirm)
        resolve_manual_receipt(self.connector, key, p['sha256'], 'verified_not_created', 'Checked ledger', True)
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        later = preview_manual_transaction('Example expense', '-10.50', '2026-01-31', 'property', 'category', 'Accrual', 'newly reviewed invoice')
        self.connector._request = original_request
        self.assertEqual(apply_manual_transaction(self.connector, later['proposal'], later['sha256'])['status'], 'verified')
        old_receipt = get_manual_receipt(self.connector, p['proposal'], p['sha256'])
        self.assertEqual((old_receipt['sha256'], old_receipt['status'], old_receipt['evidence']),
                         (p['sha256'], 'resolved_not_created', 'Checked ledger'))
        self.assertEqual(get_manual_receipt(self.connector, later['proposal'], later['sha256'])['status'], 'verified')
        unattempted = preview('another note')
        self.assertEqual(get_manual_receipt(self.connector, unattempted['proposal'], unattempted['sha256'])['status'], 'not_found')
        resolution = list_manual_resolutions(self.connector)['resolutions'][0]
        self.assertEqual((resolution['proposal'], resolution['evidence']), (p['proposal'], 'Checked ledger'))
        with self.assertRaises(RetagError):
            resolve_manual_receipt(self.connector, key, p['sha256'], 'verified_created', 'checked', True)

    def test_confirmed_created_still_blocks_new_attempt(self):
        original_request = self.request
        def timeout(payload):
            if payload['operationName'] == 'createTransaction': raise TimeoutError()
            return original_request(payload)
        self.connector._request = timeout
        p = preview()
        with self.assertRaises(UncertainWrite):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        key = list_manual_receipts(self.connector)['receipts'][0]['entry_key']
        resolve_manual_receipt(self.connector, key, p['sha256'], 'verified_created', 'Checked transaction', True)
        later = preview('different note')
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, later['proposal'], later['sha256'])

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

    def test_invalid_duplicate_snapshot_blocks_creation(self):
        p = preview()
        for field, value in (('isManual', None), ('isDeleted', None), ('date', '2026-01-31Tinvalid')):
            with self.subTest(field=field):
                row = live_row(); row[field] = value; self.rows = [row]
                with self.assertRaises(RetagError):
                    apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
                self.assertNotIn('createTransaction', self.calls)
        self.rows = [live_row()]; self.rows[0]['date'] = '2026-01-31T23:00:00-05:00'
        with self.assertRaises(RetagError):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertNotIn('createTransaction', self.calls)

    def test_invalid_readback_date_leaves_uncertain_receipt(self):
        original = self.request
        def malformed(payload):
            result = original(payload)
            if payload['operationName'] == 'ManualTransactionRead':
                result['data']['transactionById']['date'] = '2026-01-31Tinvalid'
            return result
        self.connector._request = malformed
        p = preview()
        with self.assertRaises(UncertainWrite):
            apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        self.assertEqual(get_manual_receipt(self.connector, p['proposal'], p['sha256'])['status'], 'applying')

    def test_invalid_amount_and_dates(self):
        for amount in ('0', 'NaN', '1.001'):
            with self.subTest(amount=amount), self.assertRaises(RetagError):
                preview_manual_transaction('Expense', amount, '2026-01-01', 'p', 'c', 'note', 'evidence')
        with self.assertRaises(RetagError):
            preview_manual_transaction('Expense', '1.00', '20260101', 'p', 'c', 'note', 'evidence')

    def test_legacy_receipt_database_can_be_listed_and_migrated(self):
        self.connector.state_dir.mkdir(mode=0o700)
        path = self.connector.state_dir / 'manual-transactions.sqlite3'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE receipts (entry_key TEXT PRIMARY KEY, digest TEXT NOT NULL, status TEXT NOT NULL, transaction_id TEXT)')
            db.execute('INSERT INTO receipts VALUES (?, ?, ?, ?)', ('legacy', 'digest', 'applying', None))
        if os.name != 'nt':
            path.chmod(0o600)
        legacy = list_manual_receipts(self.connector)['receipts'][0]
        self.assertIsNone(legacy['proposal'])
        self.assertEqual(legacy['status'], 'applying')
        p = preview()
        apply_manual_transaction(self.connector, p['proposal'], p['sha256'])
        entries = list_manual_receipts(self.connector)['receipts']
        self.assertEqual(len(entries), 2)
        self.assertTrue(any(entry['proposal'] == p['proposal'] for entry in entries))
        self.assertTrue(any(entry['entry_key'] == 'legacy' and entry['proposal'] is None for entry in entries))
