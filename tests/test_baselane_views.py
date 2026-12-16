import unittest

from baselane_mcp.baselane_views import cash_flow, tax_forms, leases, invoice_summary, invoices
from baselane_mcp.baselane_views import tax_entities, unmapped_tax_accounts
from baselane_mcp.retag import RetagError


class BaselaneViewsTests(unittest.TestCase):
    def test_native_reads_use_expected_operations(self):
        calls = []
        def request(payload):
            calls.append(payload)
            fields = {'CashFlow': ('cashFlow', {}), 'tax': ('taxForms', []),
                      'Leases': ('leases', {'totalCount': 0, 'leases': []}),
                      'InvoiceSummary': ('invoiceSummary', {})}
            field, value = fields[payload['operationName']]
            return {'data': {field: value}}
        self.assertEqual(cash_flow(request, {'from': '2026-01-01'})['cash_flow'], {})
        self.assertEqual(tax_forms(request)['tax_forms'], [])
        self.assertEqual(leases(request, ['SCHEDULED'], 2, 20)['total_count'], 0)
        self.assertEqual(invoice_summary(request)['invoice_summary'], {})
        self.assertEqual(calls[2]['variables']['input'], {'state': ['SCHEDULED'], 'page': 2, 'pageLimit': 20})

    def test_errors_and_incomplete_data_fail_closed(self):
        for response in ({'errors': [{'message': 'failed'}]}, {'data': {'leases': {}}}, {'data': None}):
            with self.subTest(response=response), self.assertRaises(RetagError):
                leases(lambda _: response, ['SCHEDULED'], 1, 10)

    def test_invalid_filters_and_paging_do_not_issue_request(self):
        def request(_):
            self.fail('unexpected request')
        with self.assertRaises(ValueError):
            cash_flow(request, {'unexpected': 'value'})
        for states, page, size in (([], 1, 10), (['SCHEDULED'], 0, 10), (['SCHEDULED'], 1, True)):
            with self.subTest(states=states, page=page, size=size), self.assertRaises(ValueError):
                leases(request, states, page, size)

    def test_invoices_filter_and_response_validation(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'invoiceList': {'invoices': [], 'count': 0, 'amount': 0}}}
        self.assertEqual(invoices(request, lease_id='lease-1')['count'], 0)
        self.assertEqual(calls[0]['variables']['input'], {'dateType': 'DUE_DATE', 'leaseId': 'lease-1'})
        with self.assertRaises(ValueError):
            invoices(request, invoice_id=' ')
        with self.assertRaises(RetagError):
            invoices(lambda _: {'data': {'invoiceList': {'invoices': []}}})

    def test_tax_mapping_reads_and_rejects_missing_accounts(self):
        def request(payload):
            if payload['operationName'] == 'GetTaxEntities':
                return {'data': {'getTaxEntities': []}}
            return {'data': {'getUnmappedExternalAccounts': {'accounts': [], 'taxYear': 2026}}}
        self.assertEqual(tax_entities(request)['tax_entities'], [])
        self.assertEqual(unmapped_tax_accounts(request)['unmapped_accounts']['accounts'], [])
        with self.assertRaises(RetagError):
            unmapped_tax_accounts(lambda _: {'data': {'getUnmappedExternalAccounts': {}}})
