import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.retag import preview, apply, RetagError, UncertainWrite


def row():
    return {'id': 'a', 'date': '2026-02-01', 'amount': '-10.00', 'bankAccountId': 'one',
            'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}


class RetagTests(unittest.TestCase):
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
