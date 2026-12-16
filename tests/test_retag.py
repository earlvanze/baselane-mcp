import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.retag import preview, apply, preview_category, apply_category, RetagError, UncertainWrite


def row():
    return {'id': 'a', 'date': '2026-02-01', 'amount': '-10.00', 'bankAccountId': 'one',
            'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}


class RetagTests(unittest.TestCase):
    def test_category_only_and_property_readback(self):
        live = row(); receipts = []; calls = []
        def send(payload):
            calls.append(payload)
            live['tagId'] = 'new-category'
            return {'data': {'updateTransactions': [{'id': 'a'}]}}
        p = preview_category(lambda _: dict(live), 'a', 'new-category', 'evidence')
        result = apply_category(lambda _: dict(live), send, receipts.append, p['proposal'], p['sha256'])
        self.assertEqual(result['after']['propertyId'], None)
        self.assertEqual(calls[0]['variables']['input'], [{'id': 'a', 'tagId': 'new-category'}])
        self.assertEqual([r['status'] for r in receipts], ['applying', 'verified'])

    def test_category_rejects_drift_and_detects_collateral_change(self):
        live = row(); receipts = []; calls = []
        p = preview_category(lambda _: dict(live), 'a', 'new-category', 'evidence')
        live['propertyId'] = 'changed'
        with self.assertRaises(RetagError):
            apply_category(lambda _: dict(live), calls.append, receipts.append, p['proposal'], p['sha256'])
        self.assertFalse(calls)
        live['propertyId'] = None
        def send(payload):
            live.update(tagId='new-category', propertyId='unexpected')
            return {'data': {'updateTransactions': [{'id': 'a'}]}}
        with self.assertRaises(UncertainWrite):
            apply_category(lambda _: dict(live), send, receipts.append, p['proposal'], p['sha256'])
        self.assertEqual(receipts[-1]['status'], 'applying')

    def test_apply_previews_saves_before_write_and_verifies(self):
        live = row(); receipts = []; calls = []
        def read(_): return dict(live)
        def send(payload):
            self.assertEqual(receipts[-1]['status'], 'applying')
            calls.append(payload)
            live['propertyId'] = 'p'
            return {'data': {'updateTransactions': [{'id': 'a'}]}}
        p = preview(read, 'a', 'p', 'verified evidence')
        result = apply(read, send, receipts.append, p['proposal'], p['sha256'])
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(len(calls), 1)
        self.assertEqual(set(calls[0]['variables']['input'][0]), {'id', 'propertyId'})

    def test_drift_or_receipt_failure_never_submits(self):
        live = row(); sent = []
        p = preview(lambda _: dict(live), 'a', 'p', 'evidence')
        live['tagId'] = 'changed'
        with self.assertRaises(RetagError):
            apply(lambda _: dict(live), sent.append, lambda _: None, p['proposal'], p['sha256'])
        self.assertFalse(sent)
        live['tagId'] = 'tag'
        def fail(_): raise OSError('receipt unavailable')
        with self.assertRaises(OSError):
            apply(lambda _: dict(live), sent.append, fail, p['proposal'], p['sha256'])
        self.assertFalse(sent)

    def test_timeout_is_uncertain_and_never_retried(self):
        live = row(); receipts = []; calls = []
        def send(payload):
            calls.append(payload)
            raise TimeoutError()
        p = preview(lambda _: dict(live), 'a', 'p', 'evidence')
        with self.assertRaises(UncertainWrite):
            apply(lambda _: dict(live), send, receipts.append, p['proposal'], p['sha256'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(receipts[-1]['status'], 'applying')


if __name__ == '__main__': unittest.main()
