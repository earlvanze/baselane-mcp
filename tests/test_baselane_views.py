import unittest
from unittest.mock import patch

from baselane_mcp.baselane_views import cash_flow, tax_forms, leases, all_leases, invoice_summary, invoices, invoices_by_due_date
from baselane_mcp.baselane_views import invoices_by_payment_date
from baselane_mcp.baselane_views import current_workspace, tax_entities, entities, unmapped_tax_accounts, active_tenants, tenant_screenings, card_summary, all_cards, lease_agreements, lease_agreement_detail, lease_agreement_documents
from baselane_mcp.baselane_views import prepare_tax_receipts_package, prepare_tax_account_mappings
from baselane_mcp.baselane_views import prepare_tenant_archive, prepare_tenant_profile_update
from baselane_mcp.baselane_views import prepare_invoice_paid_status
from baselane_mcp.baselane_views import bank_interest
from baselane_mcp.graphql_mutation import prepare
from baselane_mcp.retag import RetagError, ResponseTooLarge
from baselane_mcp.server import get_live_workspace, prepare_saved_tax_receipts_package
from baselane_mcp.service import InconsistentSnapshot


class BaselaneViewsTests(unittest.TestCase):
    def test_bank_interest_summary_checks_fields(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'bankSummary': {'lastMonthInterest': '1.00',
                    'currentMonthAccruedInterest': '0.25', 'lifetimeInterest': '2.00'}}}
        self.assertEqual(bank_interest(request)['bank_interest']['lifetimeInterest'], '2.00')
        self.assertEqual(calls[0]['operationName'], 'BankInterestSummary')
        for value in (None, {}, {'lastMonthInterest': True, 'currentMonthAccruedInterest': 0, 'lifetimeInterest': 0}):
            with self.subTest(value=value), self.assertRaises(RetagError):
                bank_interest(lambda _: {'data': {'bankSummary': value}})

    def test_entity_directory_returns_associations_and_checks_shape(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'entities': {'data': [{'id': '1', 'accounts': [], 'properties': []}],
                                          'unassignedPropertyCount': 2}}}
        result = entities(request)
        self.assertEqual(result['entities'][0]['id'], '1')
        self.assertEqual(result['unassigned_property_count'], 2)
        self.assertEqual(calls[0]['operationName'], 'EntityDirectory')
        for value in (None, {}, {'data': [None], 'unassignedPropertyCount': 0},
                      {'data': [{}], 'unassignedPropertyCount': 0},
                      {'data': [{'id': 1}, {'id': '1'}], 'unassignedPropertyCount': 0},
                      {'data': [], 'unassignedPropertyCount': True},
                      {'data': [], 'unassignedPropertyCount': -1}):
            with self.subTest(value=value), self.assertRaises(RetagError):
                entities(lambda _: {'data': {'entities': value}})

    def test_all_cards_checks_pages_and_restarts_after_oversized_response(self):
        calls = []
        def request(payload):
            v = payload['variables']
            calls.append((v['page'], v['pageSize'], v['filter']['includeHiddenCards']))
            if v['pageSize'] > 2:
                raise ResponseTooLarge('too large')
            ids = ['1', '2', '3'][(v['page'] - 1) * 2:v['page'] * 2]
            return {'data': {'cardSummary': {'data': [{'id': i} for i in ids],
                     'page': v['page'], 'pageSize': v['pageSize'], 'total': 3}}}
        result = all_cards(request, 4, True)
        self.assertEqual([row['id'] for row in result['cards']], ['1', '2', '3'])
        self.assertEqual(calls, [(1, 4, True), (1, 2, True), (2, 2, True)])
        self.assertEqual(result['pages_read'], 2)

    def test_all_cards_rejects_inconsistent_pages(self):
        def run(second):
            def request(payload):
                page = payload['variables']['page']
                data = {'data': [{'id': '1'}], 'page': 1, 'pageSize': 1, 'total': 2} if page == 1 else second
                return {'data': {'cardSummary': data}}
            return all_cards(request, 1, False)
        for value in (
            {'data': [{'id': '1'}], 'page': 2, 'pageSize': 1, 'total': 2},
            {'data': [{'id': '2'}], 'page': 1, 'pageSize': 1, 'total': 2},
            {'data': [], 'page': 2, 'pageSize': 1, 'total': 2},
            {'data': [{'id': '2'}], 'page': 2, 'pageSize': 1, 'total': 3},
            {'data': [{'id': None}], 'page': 2, 'pageSize': 1, 'total': 2},
        ):
            with self.subTest(value=value), self.assertRaises(RetagError):
                run(value)

    def test_lease_agreement_inventory_and_invalid_response(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'leaseAgreements': [{'id': '1', 'state': 'DRAFT'}]}}
        self.assertEqual(lease_agreements(request)['lease_agreements'][0]['id'], '1')
        self.assertEqual(calls[0]['operationName'], 'getLeaseAgreements')
        self.assertEqual(calls[0]['variables'], {})
        for value in (None, {}, [None]):
            with self.subTest(value=value), self.assertRaises(RetagError):
                lease_agreements(lambda _: {'data': {'leaseAgreements': value}})

    def test_lease_document_inventory_checks_entity_and_omits_metadata(self):
        row = {'id': 'doc1', 'documentEntityId': '123', 'documentEntityType': 'LEASE',
               'name': 'lease.pdf', 'fileExtension': 'pdf', 'size': 100, 'isUploaded': True,
               'isDeleted': False, 'createdAt': None, 'updatedAt': None, 'metadata': {'token': 'private'}}
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'fetchDocuments': [row]}}
        result = lease_agreement_documents(request, '123')['documents']
        self.assertEqual(result[0]['id'], 'doc1')
        self.assertNotIn('metadata', result[0])
        self.assertEqual(calls[0]['variables'], {'entityId': '123'})
        for bad in (None, '', ' 123', True, 'x' * 257):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                lease_agreement_documents(request, bad)
        for data in (None, {}, [None], [{**row, 'documentEntityId': 'other'}],
                     [{k:v for k,v in row.items() if k != 'name'}],
                     [{**row, 'name': {'token': 'private'}}]):
            with self.subTest(data=data), self.assertRaises(RetagError):
                lease_agreement_documents(lambda _: {'data': {'fetchDocuments': data}}, '123')

    def test_lease_agreement_detail_validates_identity_and_omits_service_token(self):
        calls = []
        row = {'id': '123', 'state': 'SIGNED', 'isSigned': True, 'manuallyUploaded': False,
               'isMigrated': None, 'documentName': 'lease.pdf', 'serviceToken': 'private'}
        def request(payload):
            calls.append(payload)
            return {'data': {'leaseAgreement': row}}
        result = lease_agreement_detail(request, '123')['lease_agreement']
        self.assertEqual(result['isSigned'], True)
        self.assertNotIn('serviceToken', result)
        self.assertNotIn('serviceToken', calls[0]['query'])
        self.assertEqual(calls[0]['variables'], {'id': '123'})
        for bad in (None, '', ' 123', True, 'x' * 257):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                lease_agreement_detail(request, bad)
        for bad_row in ({}, {**row, 'id': 'other'}, {**row, 'isSigned': 'yes'},
                        {**row, 'documentName': {}}, {k:v for k,v in row.items() if k != 'isMigrated'}):
            with self.subTest(bad_row=bad_row), self.assertRaises(RetagError):
                lease_agreement_detail(lambda _: {'data': {'leaseAgreement': bad_row}}, '123')

    def test_card_summary_forwards_paging_and_fails_closed(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'cardSummary': {'data': [{'last4Digits': '1234'}], 'page': 2, 'pageSize': 9, 'total': 10}}}
        self.assertEqual(card_summary(request, 2, 9, True)['card_summary']['total'], 10)
        self.assertEqual(calls[0]['variables'], {'page': 2, 'pageSize': 9, 'filter': {'includeHiddenCards': True}})
        for page, size, hidden in ((0, 9, False), (1, 0, False), (True, 9, False), (1, 9, 1)):
            with self.subTest(page=page, size=size, hidden=hidden), self.assertRaises(ValueError):
                card_summary(request, page, size, hidden)
        for value in (None, {}, {'data': [None], 'page': 1, 'pageSize': 9, 'total': 1}):
            with self.subTest(value=value), self.assertRaises(RetagError):
                card_summary(lambda _: {'data': {'cardSummary': value}}, 1, 9, False)

    def test_tenant_screening_inventory_and_invalid_response(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'getTenantScreenings': [{'id': '1', 'applications': []}]}}
        self.assertEqual(tenant_screenings(request)['tenant_screenings'][0]['id'], '1')
        self.assertEqual(calls[0]['operationName'], 'GetTenantScreenings')
        self.assertEqual(calls[0]['variables'], {'input': {'applicationLinkActive': None}})
        for value in (None, {}, [None]):
            with self.subTest(value=value), self.assertRaises(RetagError):
                tenant_screenings(lambda _: {'data': {'getTenantScreenings': value}})

    def test_tenant_archive_proposal_and_id_validation(self):
        result = prepare_tenant_archive(42, 'review-1')
        proposal = result['proposal']
        self.assertEqual(proposal['operationName'], 'archiveTenantProfile')
        self.assertEqual(proposal['variables'], {'tenantProfileId': 42})
        self.assertIn('archiveTenantProfile(tenantProfileId: $tenantProfileId)', proposal['query'])
        self.assertEqual(result['sha256'], prepare(proposal['query'], proposal['variables'], 'review-1')['sha256'])
        for value in (True, 0, -1, 2**53, 1.5, '42', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                prepare_tenant_archive(value)

    def test_tenant_profile_update_proposal_and_validation(self):
        result = prepare_tenant_profile_update('42', 'Alex', 'Example', None, 'alex@example.test', 'review-1')
        proposal = result['proposal']
        self.assertEqual(proposal['operationName'], 'updateTenantProfile')
        self.assertEqual(proposal['variables'], {'id': '42', 'firstName': 'Alex', 'lastName': 'Example',
                                                  'phoneNumber': None, 'email': 'alex@example.test'})
        self.assertEqual(result['sha256'], prepare(proposal['query'], proposal['variables'], 'review-1')['sha256'])
        self.assertIn('may clear', result['note'])
        for value in ('', ' 42', '42 ', 'x' * 257, 42, None):
            with self.subTest(id=value), self.assertRaises(ValueError):
                prepare_tenant_profile_update(value, None, None, None, None)
        for value in (True, 123, [], 'x' * 1025):
            with self.subTest(field=value), self.assertRaises(ValueError):
                prepare_tenant_profile_update('42', value, None, None, None)

    def test_invoice_paid_status_proposal_and_validation(self):
        result = prepare_invoice_paid_status('invoice-1', True, '2026-01-02', None, 'review-1')
        proposal = result['proposal']
        self.assertEqual(proposal['operationName'], 'updateInvoicePaidStatus')
        self.assertEqual(proposal['variables'], {'id': 'invoice-1', 'invoiceMarkedPaid': True,
                         'paymentCompletedDate': '2026-01-02', 'offlineDepositDate': None})
        self.assertEqual(result['sha256'], prepare(proposal['query'], proposal['variables'], 'review-1')['sha256'])
        self.assertIn('null dates may clear', result['note'])
        self.assertFalse(prepare_invoice_paid_status('invoice-1', False, None, None)['proposal']['variables']['invoiceMarkedPaid'])
        for invoice_id in ('', ' id', 'id ', 'x' * 257, None, 1):
            with self.subTest(invoice_id=invoice_id), self.assertRaises(ValueError):
                prepare_invoice_paid_status(invoice_id, True, None, None)
        for status in (0, 1, 'true', None):
            with self.subTest(status=status), self.assertRaises(ValueError):
                prepare_invoice_paid_status('id', status, None, None)
        for invalid in ('2026-02-29', '20260101', 42):
            with self.subTest(date=invalid), self.assertRaises(ValueError):
                prepare_invoice_paid_status('id', True, invalid, None)

    def test_active_tenants_returns_directory_and_rejects_incomplete_response(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'landLordTenantSummary': {'activeTenants': [{'id': '1', 'email': 'tenant@example.test'}]}}}
        self.assertEqual(active_tenants(request)['active_tenants'][0]['id'], '1')
        self.assertEqual(calls[0]['operationName'], 'activeTenantProfiles')
        for value in (None, {}, {'activeTenants': None}, {'activeTenants': [None]}):
            with self.subTest(value=value), self.assertRaises(RetagError):
                active_tenants(lambda _: {'data': {'landLordTenantSummary': value}})

    def test_current_workspace_requires_a_valid_identity_and_name(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'currentWorkspace': {'id': 'example-id', 'name': 'Example workspace'}}}
        self.assertEqual(current_workspace(request), {'workspace': {'id': 'example-id', 'name': 'Example workspace'}})
        self.assertEqual(calls[0]['operationName'], 'currentWorkspace')
        with patch('baselane_mcp.server.Connector.from_environment') as factory:
            factory.return_value._request.side_effect = request
            self.assertEqual(get_live_workspace()['workspace']['id'], 'example-id')
        for value in (None, {}, {'id': True, 'name': 'Example'}, {'id': '', 'name': 'Example'},
                      {'id': 'x'}, {'id': 'x', 'name': 7}):
            with self.subTest(value=value), self.assertRaises(RetagError):
                current_workspace(lambda _: {'data': {'currentWorkspace': value}})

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

    def test_tenant_filter_is_forwarded_across_pages_and_checked(self):
        calls = []
        def request(payload):
            filters = payload['variables']['input']
            calls.append(filters)
            return {'data': {'leases': {'totalCount': 2, 'leases': [
                {'id': str(filters['page']), 'tenantProfileId': 42}]}}}
        result = all_leases(request, ['SCHEDULED'], 1, '42')
        self.assertEqual(result['total_count'], 2)
        self.assertEqual([x['tenantProfileId'] for x in calls], ['42', '42'])
        with self.assertRaises(RetagError):
            leases(request, ['SCHEDULED'], 1, 1, 'other')
        for invalid in ('', ' 42', True):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                leases(lambda _: self.fail('unexpected request'), ['SCHEDULED'], 1, 1, invalid)

    def test_errors_and_incomplete_data_fail_closed(self):
        for response in ({'errors': [{'message': 'failed'}]}, {'data': {'leases': {}}}, {'data': None}):
            with self.subTest(response=response), self.assertRaises(RetagError):
                leases(lambda _: response, ['SCHEDULED'], 1, 10)

    def test_all_leases_reads_pages_and_rejects_inconsistencies(self):
        def responder(pages):
            def request(payload):
                page = payload['variables']['input']['page']
                return {'data': {'leases': pages[page - 1]}}
            return request
        pages = [{'totalCount': 3, 'leases': [{'id': 'a'}, {'id': 'b'}]},
                 {'totalCount': 3, 'leases': [{'id': 'c'}]}]
        result = all_leases(responder(pages), ['SCHEDULED'], 2)
        self.assertEqual((len(result['leases']), result['total_count'], result['pages_read']), (3, 3, 2))
        self.assertEqual(all_leases(responder([{'totalCount': 0, 'leases': []}]), ['SCHEDULED'])['leases'], [])
        for second in ({'totalCount': 4, 'leases': [{'id': 'c'}]},
                       {'totalCount': 3, 'leases': []}, {'totalCount': 3, 'leases': [{'id': 'a'}]},
                       {'totalCount': 3, 'leases': [{}]}):
            with self.subTest(second=second), self.assertRaises(RetagError):
                all_leases(responder([pages[0], second]), ['SCHEDULED'], 2)

    def test_all_leases_restarts_with_smaller_pages_after_oversized_response(self):
        calls = []
        rows = [{'id': str(n)} for n in range(5)]
        def request(payload):
            data = payload['variables']['input']
            page, size = data['page'], data['pageLimit']
            calls.append((page, size))
            if (page, size) == (2, 4):
                raise ResponseTooLarge('too large')
            start = (page - 1) * size
            return {'data': {'leases': {'totalCount': len(rows), 'leases': rows[start:start + size]}}}
        result = all_leases(request, ['SCHEDULED'], 4)
        self.assertEqual(calls, [(1, 4), (2, 4), (1, 2), (2, 2), (3, 2)])
        self.assertEqual(result['leases'], rows)
        self.assertEqual(result['page_size'], 2)
        with self.assertRaises(ResponseTooLarge):
            all_leases(lambda _: (_ for _ in ()).throw(ResponseTooLarge('too large')), ['SCHEDULED'], 1)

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
        invoices(request, state='PAYMENT_OUTSTANDING', start_date='2026-01-01', end_date='2026-01-31',
                 date_type='PAYMENT_DATE')
        self.assertEqual(calls[1]['variables']['input'], {'dateType': 'PAYMENT_DATE', 'state': 'PAYMENT_OUTSTANDING',
                                                         'fromDate': '2026-01-01', 'toDate': '2026-01-31'})
        for kwargs in ({'date_type': 'OTHER'}, {'start_date': '20260101'},
                       {'start_date': '2026-02-01', 'end_date': '2026-01-01'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                invoices(request, **kwargs)
        self.assertEqual(len(calls), 2)
        with self.assertRaises(ValueError):
            invoices(request, invoice_id=' ')
        with self.assertRaises(RetagError):
            invoices(lambda _: {'data': {'invoiceList': {'invoices': []}}})

    def test_invoice_list_rejects_invalid_counts_and_rows_but_accepts_partial_results(self):
        def response(count, rows):
            return lambda _: {'data': {'invoiceList': {'invoices': rows, 'count': count}}}

        self.assertEqual(invoices(response(2, [{'id': 'one'}]))['count'], 2)
        for count, rows in ((-1, []), (0, [{'id': 'one'}]), (1, [None]), (True, [])):
            with self.subTest(count=count, rows=rows), self.assertRaises(RetagError):
                invoices(response(count, rows))

    def test_invoice_lookup_rejects_mismatched_requested_ids(self):
        def response(row):
            return lambda _: {'data': {'invoiceList': {'invoices': [row], 'count': 1}}}
        good = {'id': 'invoice-1', 'leaseId': 'lease-1'}
        self.assertEqual(invoices(response(good), invoice_id='invoice-1', lease_id='lease-1')['count'], 1)
        for row, filters in (({'id': 'other'}, {'invoice_id': 'invoice-1'}),
                             ({'id': None}, {'invoice_id': 'invoice-1'}),
                             ({'leaseId': 'other'}, {'lease_id': 'lease-1'}),
                             ({'leaseId': None}, {'lease_id': 'lease-1'}),
                             (None, {'invoice_id': 'invoice-1'})):
            with self.subTest(row=row, filters=filters), self.assertRaises(RetagError):
                invoices(response(row), **filters)

    def test_invoice_date_filters_validate_returned_dates(self):
        def response(row):
            return lambda _: {'data': {'invoiceList': {'invoices': [row], 'count': 1}}}

        due = {'dueDate': '2026-01-15T12:00:00Z'}
        paid = {'invoiceCharge': {'paymentDate': '2026-01-15'}}
        self.assertEqual(invoices(response(due), start_date='2026-01-15')['count'], 1)
        self.assertEqual(invoices(response(paid), end_date='2026-01-15', date_type='PAYMENT_DATE')['count'], 1)
        for row, filters in ((due, {'end_date': '2026-01-14'}),
                             (paid, {'start_date': '2026-01-16', 'date_type': 'PAYMENT_DATE'}),
                             ({}, {'start_date': '2026-01-01'}),
                             ({'invoiceCharge': None}, {'end_date': '2026-01-31', 'date_type': 'PAYMENT_DATE'})):
            with self.subTest(row=row, filters=filters), self.assertRaises(RetagError):
                invoices(response(row), **filters)

    def test_invoice_date_windows_split_oversized_reads(self):
        calls = []
        def request(payload):
            data = payload['variables']['input']
            calls.append((data['fromDate'], data['toDate']))
            if data['fromDate'] != data['toDate']:
                raise ResponseTooLarge('too large')
            rows = [{'id': data['fromDate'], 'dueDate': data['fromDate']}]
            return {'data': {'invoiceList': {'invoices': rows, 'count': len(rows), 'amount': 0}}}
        result = invoices_by_due_date(request, '2026-01-01', '2026-01-03', state='PAYMENT_OUTSTANDING')
        self.assertEqual(result['windows_read'], 3)
        self.assertEqual([row['id'] for row in result['invoices']], ['2026-01-01', '2026-01-02', '2026-01-03'])
        self.assertEqual(calls, [('2026-01-01', '2026-01-03'), ('2026-01-01', '2026-01-02'),
                                 ('2026-01-01', '2026-01-01'), ('2026-01-02', '2026-01-02'),
                                 ('2026-01-03', '2026-01-03')])
        with self.assertRaises(ResponseTooLarge):
            invoices_by_due_date(lambda _: (_ for _ in ()).throw(ResponseTooLarge('too large')),
                                 '2026-01-01', '2026-01-01')

    def test_payment_date_windows_split_and_validate_records(self):
        calls = []
        def request(payload):
            data = payload['variables']['input']
            calls.append(data)
            if data['fromDate'] != data['toDate']:
                raise ResponseTooLarge('too large')
            row = {'id': data['fromDate'], 'invoiceCharge': {'paymentDate': data['fromDate']}}
            return {'data': {'invoiceList': {'invoices': [row], 'count': 1}}}
        result = invoices_by_payment_date(request, '2026-01-01', '2026-01-02')
        self.assertEqual(result['windows_read'], 2)
        self.assertEqual([row['id'] for row in result['invoices']], ['2026-01-01', '2026-01-02'])
        self.assertTrue(all(call['dateType'] == 'PAYMENT_DATE' for call in calls))
        for charge in (None, {}, {'paymentDate': '2026-01-02'}, []):
            with self.subTest(charge=charge), self.assertRaises(RetagError):
                invoices_by_payment_date(lambda _: {'data': {'invoiceList': {
                    'invoices': [{'id': 'a', 'invoiceCharge': charge}], 'count': 1}}},
                    '2026-01-01', '2026-01-01')
        duplicated = {'id': 'a', 'invoiceCharge': {'paymentDate': '2026-01-01'}}
        with self.assertRaises(RetagError):
            invoices_by_payment_date(lambda _: {'data': {'invoiceList': {
                'invoices': [duplicated, duplicated], 'count': 2}}}, '2026-01-01', '2026-01-01')

    def test_payment_date_tool_routes_filters(self):
        from baselane_mcp.server import list_live_rent_invoices_by_payment_date
        with patch('baselane_mcp.server.Connector.from_environment') as connector, \
             patch('baselane_mcp.server._invoices_by_payment_date', return_value={'count': 0}) as collect:
            self.assertEqual(list_live_rent_invoices_by_payment_date('2026-01-01', '2026-01-02', 'lease', 'PAID'), {'count': 0})
            collect.assert_called_once_with(connector.return_value._request, '2026-01-01', '2026-01-02', 'lease', 'PAID')

    def test_invoice_date_windows_reject_inconsistent_results(self):
        for rows, count in (([{'id': 'a', 'dueDate': '2026-01-01'}], 2),
                            ([{'id': 'a', 'dueDate': '2026-01-02'}], 1),
                            ([{'id': 'a', 'dueDate': None}], 1),
                            ([{'id': 'a', 'dueDate': '2026-01-01'},
                              {'id': 'a', 'dueDate': '2026-01-01'}], 2)):
            with self.subTest(rows=rows), self.assertRaises(RetagError):
                invoices_by_due_date(lambda _: {'data': {'invoiceList': {'invoices': rows, 'count': count}}},
                                     '2026-01-01', '2026-01-01')
        with self.assertRaises(ValueError):
            invoices_by_due_date(lambda _: self.fail('unexpected request'), '2026-01-02', '2026-01-01')
        wrong_lease = {'id': 'a', 'dueDate': '2026-01-01', 'leaseId': 'other'}
        with self.assertRaisesRegex(RetagError, 'outside the requested lease'):
            invoices_by_due_date(lambda _: {'data': {'invoiceList': {'invoices': [wrong_lease], 'count': 1}}},
                                 '2026-01-01', '2026-01-01', lease_id='expected')

    def test_invoice_date_windows_split_truncated_results(self):
        calls = []
        def request(payload):
            data = payload['variables']['input']
            start, end = data['fromDate'], data['toDate']
            calls.append((start, end))
            rows = [{'id': start, 'dueDate': start}]
            return {'data': {'invoiceList': {'invoices': rows, 'count': 2 if start != end else 1}}}
        result = invoices_by_due_date(request, '2026-01-01', '2026-01-02')
        self.assertEqual(calls, [('2026-01-01', '2026-01-02'), ('2026-01-01', '2026-01-01'),
                                 ('2026-01-02', '2026-01-02')])
        self.assertEqual([row['id'] for row in result['invoices']], ['2026-01-01', '2026-01-02'])
        self.assertEqual(result['windows_read'], 2)
        def changed_count(payload):
            data = payload['variables']['input']
            if data['fromDate'] != data['toDate']:
                return {'data': {'invoiceList': {'invoices': [], 'count': 3}}}
            return {'data': {'invoiceList': {'invoices': [{'id': data['fromDate'], 'dueDate': data['fromDate']}], 'count': 1}}}
        with self.assertRaises(RetagError):
            invoices_by_due_date(changed_count, '2026-01-01', '2026-01-02')
        with self.assertRaises(RetagError):
            invoices_by_due_date(lambda _: {'data': {'invoiceList': {'invoices': [], 'count': 1}}},
                                 '2026-01-01', '2026-01-01')
        with self.assertRaises(RetagError):
            invoices_by_due_date(lambda _: {'data': {'invoiceList': {'invoices': [{'id': 'a'}], 'count': 0}}},
                                 '2026-01-01', '2026-01-02')

    def test_tax_mapping_reads_and_rejects_missing_accounts(self):
        def request(payload):
            if payload['operationName'] == 'GetTaxEntities':
                return {'data': {'getTaxEntities': []}}
            return {'data': {'getUnmappedExternalAccounts': {'accounts': [], 'taxYear': 2026}}}
        self.assertEqual(tax_entities(request)['tax_entities'], [])
        self.assertEqual(unmapped_tax_accounts(request)['unmapped_accounts']['accounts'], [])
        with self.assertRaises(RetagError):
            unmapped_tax_accounts(lambda _: {'data': {'getUnmappedExternalAccounts': {}}})

    def test_receipts_package_preview_is_exact_and_validates_inputs(self):
        preview = prepare_tax_receipts_package(['t1', 't2'], '2026-01-01', '2026-12-31', ['e1'])
        proposal = preview['proposal']
        self.assertEqual(proposal['variables']['input'], {'trxIds': ['t1', 't2'], 'fromDate': '2026-01-01',
                                                          'toDate': '2026-12-31', 'entityIds': ['e1']})
        self.assertEqual(prepare(proposal['query'], proposal['variables'])['sha256'], preview['sha256'])
        for ids, start, end in (([], '2026-01-01', '2026-12-31'), (['t', 't'], '2026-01-01', '2026-12-31'),
                                (['t'], '2026-12-31', '2026-01-01')):
            with self.subTest(ids=ids, start=start, end=end), self.assertRaises(ValueError):
                prepare_tax_receipts_package(ids, start, end)

    def test_saved_receipts_preview_filters_all_rows_and_preserves_exact_ids(self):
        rows = [dict(id=str(n), date='2026-03-01', propertyId='p', tagId='c', pending=False,
                     isDocumentUploaded=True) for n in range(501)]
        rows += [dict(id='other', date='2026-03-01', propertyId='p', tagId='c', pending=True,
                      isDocumentUploaded=True),
                 dict(id='missing', date='2026-03-01', propertyId='p', tagId='c', pending=False,
                      isDocumentUploaded=False)]
        with patch('baselane_mcp.server._local_state', return_value='private'), \
             patch('baselane_mcp.server._load_snapshots', return_value=[rows]):
            preview = prepare_saved_tax_receipts_package('snapshot', '2026-01-01', '2026-12-31',
                                                         'p', 'c', ['entity'])
        package = preview['proposal']['variables']['input']
        self.assertEqual(package['trxIds'], [str(n) for n in range(501)])
        self.assertEqual(package['entityIds'], ['entity'])
        self.assertEqual(preview['selection']['transaction_count'], 501)
        self.assertEqual(prepare(preview['proposal']['query'], preview['proposal']['variables'])['sha256'],
                         preview['sha256'])

    def test_saved_receipts_preview_rejects_missing_status_and_empty_selection(self):
        row = dict(id='one', date='2026-03-01', pending=False, isDocumentUploaded=False)
        with patch('baselane_mcp.server._local_state', return_value='private'), \
             patch('baselane_mcp.server._load_snapshots', return_value=[[row]]):
            with self.assertRaisesRegex(ValueError, 'no posted transactions'):
                prepare_saved_tax_receipts_package('snapshot', '2026-01-01', '2026-12-31')
            del row['isDocumentUploaded']
            with self.assertRaises(InconsistentSnapshot):
                prepare_saved_tax_receipts_package('snapshot', '2026-01-01', '2026-12-31')

    def test_tax_mapping_preview_and_validation(self):
        mapping = {'externalBankAccountId': 12, 'taxEntityId': 34, 'taxEntityMappingType': 'CUSTOM'}
        preview = prepare_tax_account_mappings([mapping])
        proposal = preview['proposal']
        self.assertEqual(proposal['variables'], {'mappings': [mapping]})
        self.assertEqual(prepare(proposal['query'], proposal['variables'])['sha256'], preview['sha256'])
        for invalid in ([], [mapping, mapping], [{**mapping, 'taxEntityId': True}],
                        [{**mapping, 'taxEntityMappingType': 'OTHER'}], [{'taxEntityId': 1}]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                prepare_tax_account_mappings(invalid)
