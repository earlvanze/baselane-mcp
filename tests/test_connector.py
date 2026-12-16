import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.connector import Connector
from baselane_mcp.retag import RetagError, UncertainWrite


class ConnectorTests(unittest.TestCase):
    def setUp(self):
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def test_receipt_blocks_uncertain_retry_and_verified_readback(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            c = Connector(headers, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}
            c.read = lambda _: dict(live)
            p = c.preview('a', 'property', 'evidence')
            calls = []
            def timeout(payload):
                calls.append(payload)
                raise TimeoutError()
            c._request = timeout
            with self.assertRaises(UncertainWrite): c.apply(p['proposal'], p['sha256'])
            with self.assertRaises(RetagError): c.apply(p['proposal'], p['sha256'])
            self.assertEqual(len(calls), 1)
            if os.name != 'nt':
                self.assertEqual((base / 'state' / 'retag-receipts.sqlite3').stat().st_mode & 0o777, 0o600)

    def test_verified_write_records_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            c = Connector(headers, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}
            c.read = lambda _: dict(live)
            def send(payload):
                live['propertyId'] = 'property'
                return {'data': {'updateTransactions': [{'id': 'a'}]}}
            c._request = send
            p = c.preview('a', 'property', 'evidence')
            self.assertEqual(c.apply(p['proposal'], p['sha256'])['status'], 'verified')
            with self.assertRaises(RetagError): c.apply(p['proposal'], p['sha256'])

    def test_uncertain_property_retag_blocks_category_retag(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o600)
            c = Connector(headers, base / 'state')
            live = {'id': 'a', 'date': '2026-02-01', 'amount': '-10', 'bankAccountId': 'one',
                    'propertyId': None, 'tagId': 'tag', 'pending': False, 'isDeleted': False}
            c.read = lambda _: dict(live)
            prop = c.preview('a', 'property', 'evidence')
            category = c.preview_category('a', 'new-category', 'evidence')
            calls = []
            def timeout(payload):
                calls.append(payload)
                raise TimeoutError()
            c._request = timeout
            with self.assertRaises(UncertainWrite): c.apply(prop['proposal'], prop['sha256'])
            with self.assertRaises(RetagError): c.apply_category(category['proposal'], category['sha256'])
            self.assertEqual(len(calls), 1)

    @unittest.skipIf(os.name == 'nt', 'POSIX mode validation')
    def test_private_configuration_validation(self):
        with tempfile.TemporaryDirectory() as root:
            base = Path(root); headers = base / 'headers.json'; headers.write_text('{}'); headers.chmod(0o644)
            c = Connector(headers, base / 'state')
            with self.assertRaises(RetagError): c._request({})


if __name__ == '__main__': unittest.main()
