import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.retag import preview, apply, preview_category, apply_category, preview_metadata, apply_note, apply_merchant, RetagError, UncertainWrite
from baselane_mcp.retag import preview_review_status, apply_review_status


def row():
    return {'id': 'a', 'date': '2026-02-01', 'amount': '-10.00', 'bankAccountId': 'one',
            'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}


class RetagTests(unittest.TestCase):
    def test_review_status_exact_change_drift_and_uncertainty(self):
        for before in (False, True):
            live = dict(row(), isReviewedByUser=before)
            read = lambda _: dict(live)
            p = preview_review_status(read, 'a', not before, 'review evidence')
            receipts = []
            def send(payload):
                self.assertEqual(payload['variables']['input'], [{'id': 'a', 'isReviewedByUser': not before}])
                live['isReviewedByUser'] = not before
                return {'data': {'updateTransactions': [{'id': 'a'}]}}
            result = apply_review_status(read, send, receipts.append, p['proposal'], p['sha256'])
            self.assertEqual(result['after']['isReviewedByUser'], not before)
            self.assertEqual([x['status'] for x in receipts], ['applying', 'verified'])
            with self.assertRaises(RetagError):
                apply_review_status(read, send, receipts.append, p['proposal'], p['sha256'])
            for invalid in (None, 1, 'true'):
                with self.assertRaises(RetagError):
                    preview_review_status(read, 'a', invalid, 'evidence')
            live['isReviewedByUser'] = before
            p = preview_review_status(read, 'a', not before, 'review evidence')
            def timeout(_):
                raise TimeoutError()
            with self.assertRaises(UncertainWrite):
                apply_review_status(read, timeout, receipts.append, p['proposal'], p['sha256'])
            self.assertEqual(receipts[-1]['status'], 'applying')
            live['isReviewedByUser'] = None
            with self.assertRaises(RetagError):
                preview_review_status(read, 'a', True, 'evidence')

    def test_structured_note_preview_and_verified_readback(self):
        live = dict(row(), note={'text': 'before', 'format': 'plain'})
        read = lambda _: dict(live)
        proposal = preview_metadata(read, 'a', 'note', 'after', 'evidence')
        self.assertEqual(proposal['proposal']['before']['note']['text'], 'before')
        live['note']['format'] = 'changed'
        with self.assertRaises(RetagError):
            apply_note(read, lambda _: self.fail('unexpected write'), lambda _: None, proposal['proposal'], proposal['sha256'])
        live['note']['format'] = 'plain'
        receipts = []
        def send(_):
            live['note'] = {'text': 'after'}
            return {'data': {'updateTransactions': [{'id': 'a'}]}}
        self.assertEqual(apply_note(read, send, receipts.append, proposal['proposal'], proposal['sha256'])['status'], 'verified')
        self.assertEqual([r['status'] for r in receipts], ['applying', 'verified'])
        with self.assertRaises(RetagError):
            preview_metadata(read, 'a', 'note', 'after', 'evidence')
        live['note'] = {'text': None}
        with self.assertRaises(RetagError):
            preview_metadata(read, 'a', 'note', 'new', 'evidence')

    def test_metadata_change_is_exact_and_verified(self):
        for field, value, apply_fn in (('note', '', apply_note), ('merchantName', 'New merchant', apply_merchant)):
            with self.subTest(field=field):
                live = dict(row(), note='Old note', merchantName='Old merchant')
                receipts = []; calls = []
                proposal = preview_metadata(lambda _: dict(live), 'a', field, value, 'evidence')
                def send(payload):
                    calls.append(payload)
                    live[field] = value
                    return {'data': {'updateTransactions': [{'id': 'a'}]}}
                result = apply_fn(lambda _: dict(live), send, receipts.append, proposal['proposal'], proposal['sha256'])
                self.assertEqual(calls[0]['variables']['input'], [{'id': 'a', field: value}])
                self.assertEqual(result['after'][field], value)
                self.assertEqual([x['status'] for x in receipts], ['applying', 'verified'])

    def test_metadata_drift_bad_fields_and_uncertainty(self):
        live = dict(row(), note='before', merchantName='merchant')
        p = preview_metadata(lambda _: dict(live), 'a', 'note', 'after', 'evidence')
        live['note'] = 'changed'
        with self.assertRaises(RetagError):
            apply_note(lambda _: dict(live), lambda _: self.fail('unexpected write'), lambda _: None, p['proposal'], p['sha256'])
        live['note'] = 'before'; receipts = []
        def timeout(_): raise TimeoutError()
        with self.assertRaises(UncertainWrite):
            apply_note(lambda _: dict(live), timeout, receipts.append, p['proposal'], p['sha256'])
        self.assertEqual(receipts[-1]['status'], 'applying')
        for field, value in (('amount', '1'), ('merchantName', ''), ('note', None)):
            with self.subTest(field=field), self.assertRaises(RetagError):
                preview_metadata(lambda _: dict(live), 'a', field, value, 'evidence')

    def test_metadata_null_readback_is_not_literal_none(self):
        for field, apply_fn in (('note', apply_note), ('merchantName', apply_merchant)):
            with self.subTest(field=field):
                live = dict(row(), note='before', merchantName='merchant')
                proposal = preview_metadata(lambda _: dict(live), 'a', field, 'None', 'evidence')
                receipts = []
                def send(_):
                    live[field] = None
                    return {'data': {'updateTransactions': [{'id': 'a'}]}}
                with self.assertRaises(UncertainWrite):
                    apply_fn(lambda _: dict(live), send, receipts.append, proposal['proposal'], proposal['sha256'])
                self.assertEqual(receipts[-1]['status'], 'applying')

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
