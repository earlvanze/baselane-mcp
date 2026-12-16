import base64
import io
import unittest
from unittest.mock import patch

from baselane_mcp.connector import _NoRedirect
from baselane_mcp.retag import RetagError
from baselane_mcp.tax_pdf import MAX_PDF_BYTES, tax_form_pdf


class TaxFormPDFTests(unittest.TestCase):
    def setUp(self):
        self.form = {'id': '123', 'bankId': 7, 'externalFormId': 'form-123'}
        self.calls = []

    def request(self, payload):
        self.calls.append(payload)
        if payload['operationName'] == 'tax':
            return {'data': {'taxForms': [self.form]}}
        return {'data': {'unitAPINonSensitiveToken': {'token': 'test-token', 'expiresIn': 60}}}

    @patch('baselane_mcp.tax_pdf.urllib.request.build_opener')
    def test_download_uses_bank_token_and_fixed_unit_origin(self, build):
        build.return_value.open.return_value = io.BytesIO(b'%PDF-example')
        result = tax_form_pdf(self.request, '123')
        self.assertEqual(base64.b64decode(result['pdf_base64']), b'%PDF-example')
        self.assertEqual(self.calls[1]['variables'], {'bankId': 7})
        self.assertIsInstance(build.call_args.args[0], _NoRedirect)
        req = build.return_value.open.call_args.args[0]
        self.assertEqual(req.full_url, 'https://api.unit.co/tax-forms/form-123/pdf')
        self.assertEqual(req.get_header('Authorization'), 'Bearer test-token')
        self.assertNotIn('token', result)

    @patch('baselane_mcp.tax_pdf.urllib.request.build_opener')
    def test_rejects_bad_metadata_before_requesting_token(self, build):
        self.form['externalFormId'] = '../other'
        with self.assertRaises(RetagError):
            tax_form_pdf(self.request, '123')
        self.assertEqual(len(self.calls), 1)
        build.assert_not_called()

    @patch('baselane_mcp.tax_pdf.urllib.request.build_opener')
    def test_rejects_invalid_or_oversized_pdf(self, build):
        for data in (b'<html>error</html>', b'%PDF-' + b'x' * MAX_PDF_BYTES):
            with self.subTest(length=len(data)):
                build.return_value.open.return_value = io.BytesIO(data)
                with self.assertRaises(RetagError):
                    tax_form_pdf(self.request, '123')

    def test_missing_form_never_requests_token(self):
        with self.assertRaises(RetagError):
            tax_form_pdf(self.request, '999')
        self.assertEqual(len(self.calls), 1)


if __name__ == '__main__':
    unittest.main()
