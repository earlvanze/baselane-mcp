import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.connector import Connector
from baselane_mcp.retag import RetagError, UncertainWrite
from baselane_mcp.splitting import preview_split


def parent():
    return {'id': 'a', 'date': '2026-02-01', 'amount': '-10.00', 'bankAccountId': 'one',
            'propertyId': 'property', 'tagId': 'old', 'pending': False, 'isDeleted': False,
            'merchantName': 'Parent', 'note': None, 'parentId': None, 'isSplit': False, 'splitTransactions': []}


def components():
    return [{'amount': '-6.25', 'property_id': 'property', 'category_id': '1', 'merchant_name': 'First'},
            {'amount': '-3.75', 'property_id': 'property', 'category_id': '2', 'merchant_name': 'Second'}]


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start(); self.addCleanup(mock.stop)
        self.connector = Connector(headers, base / 'state')
        self.live = parent(); self.calls = []
        self.connector.read_split_parent = lambda _: copy.deepcopy(self.live)
        self.connector.read = lambda _: copy.deepcopy(self.live)

    def send(self, payload):
        self.calls.append(payload)
        self.live['isSplit'] = True
        self.live['amount'] = -10.0
        self.live['splitTransactions'] = [
            {'id': str(i), 'amount': item['amount'], 'date': item['date'], 'merchantName': item['merchantName'],
             'propertyId': item['propertyId'], 'tagId': item['tagId'], 'parentId': 'a', 'isDeleted': False}
            for i, item in enumerate(payload['variables']['transactionSplitInputs'], 1)]
        return {'data': {'createOrUpdateSplitTx': {'id': 'a'}}}

    def test_apply_and_verify_children(self):
        self.connector._request = self.send
        p = self.connector.preview_split('a', components(), 'reviewed')
        result = self.connector.apply_split(p['proposal'], p['sha256'])
        self.assertEqual(result['status'], 'verified')
        variables = self.calls[0]['variables']
        self.assertEqual(variables['splitType'], 'AMOUNT')
        self.assertEqual([x['amount'] for x in variables['transactionSplitInputs']], [-6.25, -3.75])
        self.assertEqual(self.connector.retag_receipts(['a'])['receipts'][0]['status'], 'verified')
        with self.assertRaises(RetagError):
            self.connector.apply_split(p['proposal'], p['sha256'])
        self.assertEqual(len(self.calls), 1)

    def test_invalid_sums_signs_precision_and_existing_split(self):
        for bad in ('-6.24', '6.25', '-6.251', 'NaN'):
            items = components(); items[0]['amount'] = bad
            with self.subTest(bad=bad), self.assertRaises(RetagError):
                preview_split(lambda _: parent(), 'a', items, 'reviewed')
        for change in ({'isSplit': True}, {'parentId': 'other'}, {'splitTransactions': [{'isDeleted': True}]}):
            live = parent(); live.update(change)
            with self.subTest(change=change), self.assertRaises(RetagError):
                preview_split(lambda _: live, 'a', components(), 'reviewed')

    def test_parent_drift_stops_before_send(self):
        self.connector._request = self.send
        p = self.connector.preview_split('a', components(), 'reviewed')
        self.live['tagId'] = 'changed'
        with self.assertRaises(RetagError):
            self.connector.apply_split(p['proposal'], p['sha256'])
        self.assertEqual(self.calls, [])

    def test_split_date_validation(self):
        self.connector._request = self.send
        self.live['date'] = '2026-02-01Tinvalid'
        with self.assertRaises(RetagError):
            self.connector.preview_split('a', components(), 'reviewed')
        self.assertEqual(self.calls, [])
        self.live['date'] = '2026-02-01T23:00:00-05:00'
        p = self.connector.preview_split('a', components(), 'reviewed')
        def malformed(payload):
            result = self.send(payload)
            self.live['splitTransactions'][0]['date'] = '2026-02-01Tinvalid'
            return result
        self.connector._request = malformed
        with self.assertRaises(UncertainWrite):
            self.connector.apply_split(p['proposal'], p['sha256'])
        self.assertEqual(self.connector.retag_receipts(['a'])['receipts'][0]['status'], 'applying')

    def test_unexpected_child_or_timeout_leaves_hard_stop(self):
        for mode in ('bad child', 'timeout'):
            with self.subTest(mode=mode):
                # Each run needs independent receipt state.
                self.setUp()
                def send(payload):
                    if mode == 'timeout':
                        self.calls.append(payload)
                        raise TimeoutError()
                    response = self.send(payload)
                    self.live['splitTransactions'][0]['tagId'] = 'wrong'
                    return response
                self.connector._request = send
                p = self.connector.preview_split('a', components(), 'reviewed')
                with self.assertRaises(UncertainWrite):
                    self.connector.apply_split(p['proposal'], p['sha256'])
                self.assertEqual(self.connector.retag_receipts(['a'])['receipts'][0]['status'], 'applying')
                self.assertEqual(self.connector.list_retag_receipts()['receipts'][0]['proposal'], p['proposal'])
                # A different retag of the same parent cannot bypass the receipt.
                self.live = parent()
                retag = self.connector.preview('a', 'new-property', 'reviewed')
                with self.assertRaises(RetagError):
                    self.connector.apply(retag['proposal'], retag['sha256'])
                self.assertEqual(len(self.calls), 1)


if __name__ == '__main__':
    unittest.main()
