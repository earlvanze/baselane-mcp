import json
import unittest
from unittest.mock import MagicMock, patch

from baselane_mcp.statements import download_browser_statement, list_browser_statements


def opener(targets):
    obj = MagicMock()
    obj.open.return_value.__enter__.return_value.read.return_value = json.dumps(targets).encode()
    return obj


def socket(value):
    obj = MagicMock()
    obj.__enter__.return_value.recv.return_value = json.dumps({'id': 1, 'result': {'result': {'value': value}}})
    return obj


TARGET = {'type': 'page', 'url': 'https://app.baselane.com/banking/statements', 'id': 'tab1'}
FP = 'a' * 64


class StatementTests(unittest.TestCase):
    def test_selects_exact_page_and_returns_only_valid_rows(self):
        value = {'status': 'ok', 'statements': [{'fingerprint': FP, 'text': 'Account statement January'}]}
        ws = socket(value)
        with patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener([TARGET])), patch('baselane_mcp.statements.connect', return_value=ws) as connect:
            self.assertEqual(list_browser_statements()['statements'], value['statements'])
            self.assertEqual(connect.call_args.args[0], 'ws://127.0.0.1:9222/devtools/page/tab1')
            self.assertIn('Runtime.evaluate', ws.__enter__.return_value.send.call_args.args[0])

    def test_rejects_multiple_tabs_and_foreign_host(self):
        for targets, expected in [([TARGET, TARGET], 'multiple_statements_tabs'), ([dict(TARGET, url='https://app.baselane.com.evil.test/banking/statements')], 'no_statements_tab')]:
            with self.subTest(expected=expected), patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener(targets)), patch('baselane_mcp.statements.connect') as connect:
                self.assertEqual(list_browser_statements()['error'], expected)
                connect.assert_not_called()

    def test_download_requires_valid_fingerprint_and_confirmation(self):
        for fp, confirm in [(FP, False), ('bad', True)]:
            with self.assertRaises(ValueError):
                download_browser_statement(fp, confirm)
        ws = socket({'status': 'requested', 'fingerprint': FP})
        with patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener([TARGET])), patch('baselane_mcp.statements.connect', return_value=ws):
            self.assertEqual(download_browser_statement(FP, True)['status'], 'requested')

    def test_rejects_unexpected_or_duplicate_rows(self):
        row = {'fingerprint': FP, 'text': 'statement'}
        for rows in [[row, row], [dict(row, secret='token')]]:
            with self.subTest(rows=rows), patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener([TARGET])), patch('baselane_mcp.statements.connect', return_value=socket({'status': 'ok', 'statements': rows})):
                self.assertEqual(list_browser_statements()['error'], 'browser_request_failed')

    def test_download_failure_is_uncertain(self):
        with patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener([TARGET])), patch('baselane_mcp.statements.connect', side_effect=TimeoutError):
            self.assertIn('unknown', download_browser_statement(FP, True)['note'])
