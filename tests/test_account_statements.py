import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.account_statements import list_statements, review_statement_months, save_statement_pdf
from baselane_mcp.retag import RetagError
from fake_http import FakeResponse


class AccountStatementTests(unittest.TestCase):
    def setUp(self):
        self.rows = [{'id': f's{i}', 'bankAccountId': account, 'period': period, 'unitStatementId': unit, 'bankPartner': 'EXAMPLE'}
                     for i, (account, period, unit) in enumerate([(1, '2030-01', 'u-1'), (1, '2030-02', 'u-2'),
                                                                 (1, '2030-04', None), (2, '2030-01', 'u-4')])]
        self.accounts = [{'id': 1, 'userInstitutionId': 7, 'subAccounts': [{'id': 2, 'userInstitutionId': 8}]},
                         {'id': 2, 'userInstitutionId': 8, 'subAccounts': []}]
        self.total = None
        self.calls = []

    def request(self, payload):
        self.calls.append(payload)
        name, variables = payload['operationName'], payload['variables']
        if name == 'statements':
            start = (variables['page'] - 1) * variables['pageSize']
            return {'data': {'statements': {'data': self.rows[start:start + variables['pageSize']],
                                            'total': len(self.rows) if self.total is None else self.total}}}
        if name == 'StatementAccounts':
            return {'data': {'bankAccounts': self.accounts}}
        return {'data': {'unitAPINonSensitiveToken': {'token': 'test-token', 'expiresIn': 60}}}

    def names(self):
        return [call['operationName'] for call in self.calls]

    def test_lists_one_account_and_pages_the_result(self):
        result = list_statements(self.request, '1', offset=1, limit=1)
        self.assertEqual((result['total'], result['truncated']), (3, True))
        self.assertEqual(result['statements'], [{'statement_id': 's1', 'bank_account_id': '1', 'period': '2030-02',
                                                 'bank_partner': 'EXAMPLE', 'downloadable': True}])
        self.assertEqual(list_statements(self.request)['total'], 4)

    def test_reads_every_page(self):
        self.rows = [{**self.rows[0], 'id': f'r{i}'} for i in range(450)]
        self.assertEqual(list_statements(self.request, limit=1)['total'], 450)
        self.assertEqual(len(self.calls), 3)

    def test_incomplete_or_invalid_lists_are_rejected(self):
        self.total = 9
        with self.assertRaises(RetagError):
            list_statements(self.request)
        self.total = None
        for bad in ({'period': '2030-13'}, {'bankAccountId': None}):
            with self.subTest(bad=bad), patch.dict(self.rows[0], bad), self.assertRaises(RetagError):
                list_statements(self.request)

    def test_missing_months_and_gaps_are_separate(self):
        result = review_statement_months(self.request, '1', ['2030-01', '2029-12'])
        self.assertEqual([(r['period'], r['downloadable']) for r in result['missing']], [('2030-02', True), ('2030-04', False)])
        self.assertEqual(result['not_offered'], ['2030-03'])
        self.assertEqual(result['saved_but_not_listed'], ['2029-12'])
        with self.assertRaises(ValueError):
            review_statement_months(self.request, '1', ['January'])
        with self.assertRaises(RetagError):
            review_statement_months(self.request, '99', [])

    @patch('baselane_mcp.tax_pdf.urllib.request.build_opener')
    def test_saves_a_private_file_with_the_accounts_bank_token(self, build):
        build.return_value.open.return_value = FakeResponse(b'%PDF-example')
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            path = Path(root) / 'statement.pdf'
            result = save_statement_pdf(self.request, 's3', str(path))
            self.assertEqual(path.read_bytes(), b'%PDF-example')
            self.assertEqual((result['bank_account_id'], result['period']), ('2', '2030-01'))
            self.assertEqual(self.calls[-1]['variables'], {'bankId': 8})
            req = build.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, 'https://api.unit.co/statements/u-4/pdf')
            self.assertNotIn('test-token', repr(result))
            if os.name != 'nt':
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.calls.clear()
            with self.assertRaises(FileExistsError):
                save_statement_pdf(self.request, 's3', str(path))
            self.assertEqual(self.calls, [])

    @patch('baselane_mcp.tax_pdf.urllib.request.build_opener')
    def test_cut_off_download_is_not_saved(self, build):
        build.return_value.open.return_value = FakeResponse(b'%PDF-', declared=28)
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            with self.assertRaisesRegex(RetagError, 'incomplete'):
                save_statement_pdf(self.request, 's3', str(Path(root) / 'statement.pdf'))
            self.assertEqual(os.listdir(root), [])

    def test_only_usable_document_ids_are_downloadable(self):
        for value in ('', 'a b', '../x', {}, None):
            with self.subTest(value=value), patch.dict(self.rows[0], {'unitStatementId': value}):
                self.assertFalse(list_statements(self.request, limit=1)['statements'][0]['downloadable'])

    @patch('baselane_mcp.tax_pdf.urllib.request.build_opener')
    def test_unavailable_or_unmapped_statement_never_requests_a_token(self, build):
        self.accounts[1]['userInstitutionId'] = 9
        with tempfile.TemporaryDirectory() as root, patch('baselane_mcp.connector.windows_private', return_value=True):
            for statement_id in ('s2', 's3', 'unknown'):
                with self.subTest(statement_id=statement_id), self.assertRaises(RetagError):
                    save_statement_pdf(self.request, statement_id, str(Path(root) / 'statement.pdf'))
            self.assertEqual(os.listdir(root), [])
        self.assertNotIn('unitAPINonSensitiveToken', self.names())
        build.assert_not_called()


if __name__ == '__main__':
    unittest.main()
