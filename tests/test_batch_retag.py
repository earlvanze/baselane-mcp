import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.connector import Connector
from baselane_mcp.retag import RetagError, UncertainWrite


def make_row(identifier):
    return {'id': identifier, 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
            'propertyId': None, 'tagId': 'old', 'pending': False, 'isDeleted': False}


def change(identifier, kind='property'):
    return {'transaction_id': identifier, 'kind': kind, 'target_id': 'new', 'evidence': 'reviewed'}


class BatchRetagTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start(); self.addCleanup(mock.stop)
        self.connector = Connector(headers, base / 'state')
        self.live = {i: make_row(i) for i in ('a', 'b', 'c')}
        self.connector.read = lambda i: dict(self.live[i])
        self.calls = []

    def send(self, payload):
        update = payload['variables']['input'][0]
        self.calls.append(update)
        self.live[update['id']].update(update)
        return {'data': {'updateTransactions': [{'id': update['id']}]}}

    def test_mixed_batch_verifies_each_and_rejects_reuse(self):
        self.connector._request = self.send
        p = self.connector.preview_batch([change('a'), change('b', 'category')])
        result = self.connector.apply_batch(p['proposal'], p['sha256'])
        self.assertEqual(result['status'], 'verified')
        self.assertEqual(self.calls, [{'id': 'a', 'propertyId': 'new'}, {'id': 'b', 'tagId': 'new'}])
        self.assertEqual([x['status'] for x in result['results']], ['verified', 'verified'])
        with self.assertRaises(RetagError):
            self.connector.apply_batch(p['proposal'], p['sha256'])
        self.assertEqual(len(self.calls), 2)

    def test_all_rows_preflighted_before_first_write(self):
        self.connector._request = self.send
        p = self.connector.preview_batch([change('a'), change('b')])
        self.live['b']['amount'] = '-11'
        with self.assertRaises(RetagError):
            self.connector.apply_batch(p['proposal'], p['sha256'])
        self.assertEqual(self.calls, [])

    def test_unresolved_later_receipt_blocks_entire_batch(self):
        p = self.connector.preview_batch([change('a'), change('b')])
        individual = self.connector.preview('b', 'different', 'reviewed')
        def timeout(payload):
            self.calls.append(payload)
            raise TimeoutError()
        self.connector._request = timeout
        with self.assertRaises(UncertainWrite):
            self.connector.apply(individual['proposal'], individual['sha256'])
        self.calls.clear(); self.connector._request = self.send
        with self.assertRaises(RetagError):
            self.connector.apply_batch(p['proposal'], p['sha256'])
        self.assertEqual(self.calls, [])

    def test_timeout_reports_partial_result_and_stops(self):
        p = self.connector.preview_batch([change('a'), change('b'), change('c')])
        def send(payload):
            if payload['variables']['input'][0]['id'] == 'b':
                self.calls.append(payload)
                raise TimeoutError()
            return self.send(payload)
        self.connector._request = send
        result = self.connector.apply_batch(p['proposal'], p['sha256'])
        self.assertEqual(result['status'], 'halted')
        self.assertEqual([r['status'] for r in result['results']], ['verified', 'uncertain', 'not_submitted'])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([r['status'] for r in self.connector.retag_receipts(['a', 'b', 'c'])['receipts']],
                         ['verified', 'applying', 'not_found'])
        retry = self.connector.preview('b', 'new', 'reviewed')
        with self.assertRaises(RetagError):
            self.connector.apply(retry['proposal'], retry['sha256'])
        self.assertEqual(len(self.calls), 2)

    def test_duplicate_and_tampered_proposals_are_rejected(self):
        with self.assertRaises(RetagError):
            self.connector.preview_batch([change('a'), change('a', 'category')])
        p = self.connector.preview_batch([change('a')])
        p['proposal']['items'][0]['proposal']['new_property_id'] = 'tampered'
        self.connector._request = self.send
        with self.assertRaises(RetagError):
            self.connector.apply_batch(p['proposal'], p['sha256'])
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
