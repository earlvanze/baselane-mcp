import unittest
from unittest.mock import patch

from baselane_mcp.rent_review import review_invoice_aging
from baselane_mcp.rent_review import review_lease_expirations
from baselane_mcp.rent_review import review_unit_leases
from baselane_mcp.rent_review import review_payment_dates
from baselane_mcp.rent_review import review_due_dates
from baselane_mcp.server import review_live_lease_expirations
from baselane_mcp.server import review_live_unit_leases
from baselane_mcp.server import review_live_rent_invoice_aging
from baselane_mcp.server import review_live_rent_payment_dates
from baselane_mcp.server import review_live_rent_due_dates


class RentReviewTests(unittest.TestCase):
    def test_invoice_reviews_group_units_across_pages_and_unknown_ids(self):
        rows = [
            {'id': 'a', 'state': 'OPEN', 'dueDate': '2026-02-01', 'invoiceCharge': {'paymentDate': '2026-02-01'}, 'amount': '10.10', 'propertyUnit': {'propertyId': 7, 'unitId': 2}},
            {'id': 'b', 'state': 'OPEN', 'dueDate': '2026-02-02', 'invoiceCharge': {'paymentDate': '2026-02-02'}, 'amount': '2.30', 'propertyUnit': {'propertyId': '7', 'unitId': '2'}},
            {'id': 'c', 'state': 'OPEN', 'dueDate': '2026-02-03', 'invoiceCharge': {'paymentDate': '2026-02-03'}, 'amount': '1.00', 'propertyUnit': {'propertyId': 8, 'unitId': 2}},
            {'id': 'd', 'state': 'OPEN', 'dueDate': '2026-02-04', 'invoiceCharge': {'paymentDate': '2026-02-04'}, 'amount': '3.00', 'propertyUnit': {'propertyId': 7}},
            {'id': 'e', 'state': 'OPEN', 'dueDate': '2026-02-05', 'invoiceCharge': {'paymentDate': '2026-02-05'}, 'amount': '4.00', 'propertyUnit': None},
        ]
        expected = [('7','2',2,'12.40'),('7',None,1,'3.00'),('8','2',1,'1.00'),(None,None,1,'4.00')]
        for review in (review_due_dates, review_payment_dates):
            result = review(rows, '2026-02-01', '2026-02-28', limit=1, include_amounts=True)
            self.assertEqual([(x['property_id'],x['unit_id'],x['invoice_count'],x['gross_invoice_amount']) for x in result['units']], expected)
            self.assertEqual(len(result['invoices']), 1)
            self.assertNotIn('gross_invoice_amount', review(rows, '2026-02-01', '2026-02-28')['units'][0])
        result = review_invoice_aging(rows, '2026-03-31', ['OPEN'], limit=1, include_amounts=True)
        self.assertEqual([(x['property_id'],x['unit_id'],x['matched'],x['gross_invoice_amount']) for x in result['unit_breakdown']], expected)
        self.assertEqual(sum(sum(x['bucket_counts'].values()) for x in result['unit_breakdown']), 5)
        self.assertNotIn('gross_invoice_amount', review_invoice_aging(rows, '2026-03-31', ['OPEN'])['unit_breakdown'][0])

    def test_unit_leases_counts_all_matches_and_excludes_unknown_unit(self):
        rows = [{'id': 'b', 'propertyUnitId': 7, 'state': 'ACTIVE'},
                {'id': 'a', 'propertyUnitId': '7', 'state': 'ENDED'},
                {'id': 'c', 'propertyUnitId': None}, {'id': 'd', 'propertyUnitId': '8'}]
        result = review_unit_leases(rows, '7', limit=1, offset=1)
        self.assertEqual((result['source_rows'], result['without_unit_id'], result['matched']), (4, 1, 2))
        self.assertEqual(result['leases'][0]['id'], 'b')
        self.assertEqual(result['states'], [{'state': 'ACTIVE', 'lease_count': 1},
                                            {'state': 'ENDED', 'lease_count': 1}])
        self.assertFalse(result['truncated'])
        for invalid in ([rows[0], rows[0]], [{'id': True}], ['bad']):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                review_unit_leases(invalid, '7')

    def test_live_unit_leases_checks_arguments_and_preserves_source_context(self):
        with patch('baselane_mcp.server.Connector.from_environment') as factory, \
             patch('baselane_mcp.server._all_leases') as collector:
            collector.return_value = {'leases': [{'id': 'a', 'propertyUnitId': 7}], 'pages_read': 2,
                                      'page_size': 20, 'note': 'source caveat'}
            result = review_live_unit_leases(['ACTIVE'], '7', page_size=20)
            collector.assert_called_once_with(factory.return_value._request, ['ACTIVE'], 20)
            self.assertEqual((result['matched'], result['pages_read']), (1, 2))
            self.assertIn('source caveat', result['note'])
            factory.reset_mock()
            with self.assertRaises(ValueError):
                review_live_unit_leases(['ACTIVE'], '')
            factory.assert_not_called()

    def test_date_reviews_filter_units_before_totals_and_pagination(self):
        rows = [
            {'id': 'a', 'dueDate': '2026-02-01', 'invoiceCharge': {'paymentDate': '2026-02-01'},
             'state': 'PAID', 'amount': '10.10', 'propertyUnit': {'propertyId': 7, 'unitId': 2}},
            {'id': 'b', 'dueDate': '2026-02-02', 'invoiceCharge': {'paymentDate': '2026-02-02'},
             'state': 'PAID', 'amount': '2.30', 'propertyUnit': {'propertyId': 7, 'unitId': '2'}},
            {'id': 'c', 'dueDate': '2026-02-03', 'invoiceCharge': {'paymentDate': '2026-02-03'},
             'amount': '99', 'propertyUnit': {'propertyId': 7, 'unitId': 3}},
            {'id': 'd', 'dueDate': '2026-02-04', 'invoiceCharge': {'paymentDate': '2026-02-04'},
             'amount': '99', 'propertyUnit': None},
        ]
        for review in (review_due_dates, review_payment_dates):
            with self.subTest(review=review.__name__):
                result = review(rows, '2026-02-01', '2026-02-28', limit=1, offset=1,
                                property_id='7', unit_id='2', include_amounts=True)
                self.assertEqual((result['source_rows'], result['matched'], result['unit_id']), (4, 2, '2'))
                self.assertEqual(result['gross_invoice_amount'], '12.40')
                self.assertEqual(result['invoices'][0]['id'], 'b')
                self.assertEqual(result['states'][0]['invoice_count'], 2)
                self.assertEqual(review(rows, '2026-02-01', '2026-02-28', property_id='8', unit_id='2')['matched'], 0)
                with self.assertRaises(ValueError):
                    review(rows, '2026-02-01', '2026-02-28', unit_id=' ')

    def test_live_date_unit_filter_validates_before_connecting(self):
        row = {'id': 'a', 'dueDate': '2026-02-01', 'invoiceCharge': {'paymentDate': '2026-02-01'},
               'propertyUnit': {'propertyId': 7, 'unitId': 2}}
        for reviewer, collector_name in ((review_live_rent_due_dates, '_invoices_by_due_date'),
                                         (review_live_rent_payment_dates, '_invoices_by_payment_date')):
            with self.subTest(reviewer=reviewer.__name__), \
                    patch('baselane_mcp.server.Connector.from_environment') as factory, \
                    patch('baselane_mcp.server.' + collector_name) as collector:
                collector.return_value = {'invoices': [row], 'count': 1, 'windows_read': 1, 'note': 'source caveat'}
                self.assertEqual(reviewer('2026-02-01', '2026-02-28', unit_id='2')['matched'], 1)
                self.assertEqual(reviewer('2026-02-01', '2026-02-28', unit_id='3')['matched'], 0)
                factory.reset_mock()
                with self.assertRaises(ValueError):
                    reviewer('2026-02-01', '2026-02-28', unit_id=' ')
                factory.assert_not_called()

    def test_date_reviews_break_down_current_invoice_states_across_all_pages(self):
        rows = [
            {'id': 'a', 'state': 'PAID', 'dueDate': '2026-02-01', 'invoiceCharge': {'paymentDate': '2026-02-01'}, 'amount': '10.10', 'propertyUnit': {'propertyId': 7}},
            {'id': 'b', 'state': 'OUTSTANDING', 'dueDate': '2026-02-02', 'invoiceCharge': {'paymentDate': '2026-02-02'}, 'amount': '-1.25', 'propertyUnit': {'propertyId': 7}},
            {'id': 'c', 'state': None, 'dueDate': '2026-02-03', 'invoiceCharge': {'paymentDate': '2026-02-03'}, 'amount': '0.20', 'propertyUnit': None},
        ]
        for review in (review_due_dates, review_payment_dates):
            with self.subTest(review=review.__name__):
                result = review(rows, '2026-02-01', '2026-02-28', limit=1, include_amounts=True)
                self.assertEqual(result['states'], [
                    {'state': 'OUTSTANDING', 'invoice_count': 1, 'gross_invoice_amount': '-1.25'},
                    {'state': 'PAID', 'invoice_count': 1, 'gross_invoice_amount': '10.10'},
                    {'state': None, 'invoice_count': 1, 'gross_invoice_amount': '0.20'},
                ])
                self.assertTrue(result['truncated'])
                selected = review(rows, '2026-02-01', '2026-02-28', property_id='7')
                self.assertEqual([x['state'] for x in selected['states']], ['OUTSTANDING', 'PAID'])
                self.assertNotIn('gross_invoice_amount', selected['states'][0])
                self.assertEqual(review([], '2026-02-01', '2026-02-28')['states'], [])

    def test_due_date_review_groups_all_matches_with_pagination_and_property_filter(self):
        rows = [
            {'id': 'b', 'dueDate': '2026-02-01T23:00:00-05:00', 'amount': '10.10', 'propertyUnit': {'propertyId': 7}},
            {'id': 'a', 'dueDate': '2026-01-31', 'amount': '-1.25', 'propertyUnit': None},
            {'id': 'c', 'dueDate': '2026-02-02', 'amount': '0.20', 'propertyUnit': {'propertyId': '7'}},
        ]
        result = review_due_dates(rows, '2026-01-01', '2026-02-28', limit=1, include_amounts=True)
        self.assertEqual(result['gross_invoice_amount'], '9.05')
        self.assertEqual([x['gross_invoice_amount'] for x in result['months']], ['-1.25', '10.30'])
        self.assertEqual([x['invoice_count'] for x in result['properties']], [2, 1])
        self.assertEqual(result['invoices'][0]['id'], 'a')
        self.assertTrue(result['truncated'])
        selected = review_due_dates(rows, '2026-01-01', '2026-02-28', property_id='7', offset=1)
        self.assertEqual((selected['source_rows'], selected['matched'], selected['invoices'][0]['id']), (3, 2, 'c'))
        self.assertNotIn('gross_invoice_amount', selected)

    def test_due_date_review_rejects_bad_dates_duplicates_and_amounts(self):
        valid = {'id': 'a', 'dueDate': '2026-02-01', 'amount': '1.00'}
        for rows in ([valid, valid], [{'id': 'b'}], [{'id': 'b', 'dueDate': '2026-03-01'}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                review_due_dates(rows, '2026-02-01', '2026-02-28')
        with self.assertRaises(ValueError):
            review_due_dates([{**valid, 'amount': '1.001'}], '2026-02-01', '2026-02-28', include_amounts=True)

    def test_live_due_date_review_uses_collector_and_validates_before_connecting(self):
        row = {'id': 'a', 'dueDate': '2026-02-01', 'amount': '12.30'}
        with patch('baselane_mcp.server.Connector.from_environment') as factory, \
             patch('baselane_mcp.server._invoices_by_due_date') as collector:
            collector.return_value = {'invoices': [row], 'count': 1, 'windows_read': 2, 'note': 'source caveat'}
            result = review_live_rent_due_dates('2026-02-01', '2026-02-28', lease_id='7', state='PAID', include_amounts=True)
            collector.assert_called_once_with(factory.return_value._request, '2026-02-01', '2026-02-28', '7', 'PAID')
            self.assertEqual((result['matched'], result['windows_read'], result['gross_invoice_amount']), (1, 2, '12.30'))
            self.assertIn('source caveat', result['note'])
            factory.reset_mock()
            with self.assertRaises(ValueError):
                review_live_rent_due_dates('2026-02-01', '2026-02-28', lease_id=' ')
            factory.assert_not_called()

    def test_payment_date_review_groups_all_matches_independent_of_page(self):
        rows = [
            {'id': 'b', 'amount': '10.10', 'propertyUnit': {'propertyId': 7},
             'invoiceCharge': {'paymentDate': '2026-02-01T23:00:00-05:00'}},
            {'id': 'a', 'amount': '-1.25', 'propertyUnit': None,
             'invoiceCharge': {'paymentDate': '2026-01-30'}},
            {'id': 'c', 'amount': '0.20', 'propertyUnit': {'propertyId': '7'},
             'invoiceCharge': {'paymentDate': '2026-02-02'}},
        ]
        result = review_payment_dates(rows, '2026-01-01', '2026-02-28', limit=1, include_amounts=True)
        self.assertEqual(result['gross_invoice_amount'], '9.05')
        self.assertEqual(result['months'], [
            {'month': '2026-01', 'invoice_count': 1, 'gross_invoice_amount': '-1.25'},
            {'month': '2026-02', 'invoice_count': 2, 'gross_invoice_amount': '10.30'}])
        self.assertEqual(result['properties'], [
            {'property_id': '7', 'invoice_count': 2, 'gross_invoice_amount': '10.30'},
            {'property_id': None, 'invoice_count': 1, 'gross_invoice_amount': '-1.25'}])
        self.assertTrue(result['truncated'])
        self.assertEqual(result['invoices'][0]['id'], 'a')
        selected = review_payment_dates(rows, '2026-01-01', '2026-02-28', property_id='7', offset=1)
        self.assertEqual((selected['source_rows'], selected['matched'], selected['invoices'][0]['id']), (3, 2, 'c'))

    def test_payment_date_review_rejects_bad_source_data(self):
        valid = {'id': 'a', 'amount': '1.00', 'invoiceCharge': {'paymentDate': '2026-02-01'}}
        for rows in ([valid, valid], [{'id': 'b', 'invoiceCharge': None}],
                     [{'id': 'b', 'invoiceCharge': {'paymentDate': '2026-03-01'}}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                review_payment_dates(rows, '2026-02-01', '2026-02-28')
        with self.assertRaises(ValueError):
            review_payment_dates([{**valid, 'amount': '1.001'}], '2026-02-01', '2026-02-28', include_amounts=True)

    def test_live_payment_date_review_uses_collector_and_validates_before_connecting(self):
        row = {'id': 'a', 'invoiceCharge': {'paymentDate': '2026-02-01'}}
        with patch('baselane_mcp.server.Connector.from_environment') as factory, \
             patch('baselane_mcp.server._invoices_by_payment_date') as collector:
            collector.return_value = {'invoices': [row], 'count': 1, 'windows_read': 2, 'note': 'source caveat'}
            result = review_live_rent_payment_dates('2026-02-01', '2026-02-28', lease_id='7', state='PAID')
            collector.assert_called_once_with(factory.return_value._request, '2026-02-01', '2026-02-28', '7', 'PAID')
            self.assertEqual((result['matched'], result['windows_read'], result['baselane_filter_state']), (1, 2, 'PAID'))
            self.assertIn('source caveat', result['note'])
            factory.reset_mock()
            with self.assertRaises(ValueError):
                review_live_rent_payment_dates('2026-02-01', '2026-02-28', lease_id=' ')
            factory.assert_not_called()

    def test_optional_gross_aging_amounts_cover_all_matches(self):
        rows = [
            {'id': 'a', 'state': 'OPEN', 'dueDate': '2026-03-01', 'amount': '10.10', 'propertyUnit': {'propertyId': 7}},
            {'id': 'b', 'state': 'OPEN', 'dueDate': '2026-03-02', 'amount': 0.2, 'propertyUnit': {'propertyId': 7}},
            {'id': 'c', 'state': 'OPEN', 'dueDate': '2026-01-01', 'amount': '-1.25', 'propertyUnit': None},
            {'id': 'd', 'state': 'PAID', 'dueDate': '2026-01-01', 'amount': None},
        ]
        result = review_invoice_aging(rows, '2026-03-31', ['OPEN'], limit=1, include_amounts=True)
        self.assertEqual(result['gross_invoice_amount'], '9.05')
        self.assertEqual(result['gross_amount_by_bucket'], {'1_30': '10.30', '31_60': '0.00', '61_90': '-1.25', 'over_90': '0.00'})
        self.assertEqual([x['gross_invoice_amount'] for x in result['property_breakdown']], ['10.30', '-1.25'])
        self.assertEqual(result['property_breakdown'][0]['gross_amount_by_bucket']['1_30'], '10.30')
        self.assertEqual(len(result['invoices']), 1)
        self.assertNotIn('gross_invoice_amount', review_invoice_aging(rows, '2026-03-31', ['OPEN']))

    def test_optional_gross_aging_rejects_missing_or_inexact_amounts(self):
        for value in (None, True, 'NaN', 'Infinity', '1.001', '1e100', {}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                review_invoice_aging([{'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01', 'amount': value}],
                                     '2026-03-31', ['OPEN'], include_amounts=True)
        with self.assertRaises(ValueError):
            review_invoice_aging([], '2026-03-31', ['OPEN'], include_amounts=1)

    def test_live_aging_amounts_are_forwarded(self):
        row = {'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01', 'amount': '12.30'}
        with patch('baselane_mcp.server.Connector.from_environment'), \
             patch('baselane_mcp.server._invoices', return_value={'invoices': [row], 'count': 1}):
            result = review_live_rent_invoice_aging('2026-03-31', 'OPEN', include_amounts=True)
            self.assertEqual(result['gross_invoice_amount'], '12.30')

    def test_expiring_leases_inclusive_sorted_paginated_and_undated(self):
        rows = [{'id': 'b', 'endDate': '2026-03-31T23:59:59-05:00'},
                {'id': 'a', 'endDate': '2026-03-01'}, {'id': 'c', 'endDate': None},
                {'id': 'd', 'endDate': '2026-04-01'}]
        result = review_lease_expirations(rows, '2026-03-01', '2026-03-31', 1, 0)
        self.assertEqual((result['matched'], result['without_end_date'], result['truncated']), (2, 1, True))
        self.assertEqual(result['leases'][0]['id'], 'a')
        self.assertEqual(review_lease_expirations(rows, '2026-03-01', '2026-03-31', 1, 1)['leases'][0]['id'], 'b')

    def test_expiring_leases_rejects_bad_inputs_and_incomplete_data(self):
        for rows in ([{'id': 'a'}], [{'id': 'a', 'endDate': ''}],
                     [{'id': 'a', 'endDate': None}, {'id': 'a', 'endDate': None}],
                     [{'id': True, 'endDate': None}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                review_lease_expirations(rows, '2026-03-01', '2026-03-31')
        for start, end, limit, offset in [('2026-04-01', '2026-03-31', 1, 0),
                                           ('bad', '2026-03-31', 1, 0),
                                           ('2026-03-01', '2026-03-31', True, 0),
                                           ('2026-03-01', '2026-03-31', 1, -1)]:
            with self.subTest(start=start, limit=limit, offset=offset), self.assertRaises(ValueError):
                review_lease_expirations([], start, end, limit, offset)

    def test_live_expirations_use_complete_lease_collector(self):
        source = {'leases': [{'id': 'a', 'endDate': '2026-03-10'}], 'pages_read': 2,
                  'page_size': 50, 'note': 'Pagination is not a point-in-time guarantee.'}
        with patch('baselane_mcp.server.Connector.from_environment') as connector, patch('baselane_mcp.server._all_leases', return_value=source) as collect:
            result = review_live_lease_expirations(['ACTIVE'], '2026-03-01', '2026-03-31', page_size=50)
            collect.assert_called_once_with(connector.return_value._request, ['ACTIVE'], 50)
            self.assertEqual((result['matched'], result['pages_read'], result['requested_states']), (1, 2, ['ACTIVE']))
            connector.reset_mock()
            with self.assertRaises(ValueError):
                review_live_lease_expirations(['ACTIVE'], 'bad', '2026-03-31')
            connector.assert_not_called()

    def test_age_buckets_paging_and_current_state(self):
        rows = [dict(id=str(n), state='OPEN', dueDate=day) for n, day in enumerate(
            ['2026-03-31', '2026-03-01', '2026-02-28', '2026-01-30', '2026-01-29', '2025-12-31', '2025-12-30'])]
        rows.append(dict(id='paid', state='PAID', dueDate='2025-01-01'))
        result = review_invoice_aging(rows, '2026-03-31', ['OPEN'], limit=2, offset=1)
        self.assertEqual(result['bucket_counts'], {'1_30': 1, '31_60': 2, '61_90': 2, 'over_90': 1})
        self.assertEqual(result['matched'], 6)
        self.assertEqual([item['invoice']['id'] for item in result['invoices']], ['5', '4'])
        self.assertTrue(result['truncated'])

    def test_invalid_or_duplicate_records_fail(self):
        for rows in ([{'id': 'a', 'state': 'OPEN', 'dueDate': None}],
                     [{'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01'}] * 2,
                     [{'id': 'a', 'state': None, 'dueDate': '2026-01-01'}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                review_invoice_aging(rows, '2026-03-31', ['OPEN'])
        for states in ([], ['OPEN', 'OPEN'], [None]):
            with self.subTest(states=states), self.assertRaises(ValueError):
                review_invoice_aging([], '2026-03-31', states)

    def test_property_breakdown_covers_all_matches_not_only_page(self):
        rows = [
            {'id': 'a', 'state': 'OPEN', 'dueDate': '2026-03-01', 'propertyUnit': {'propertyId': 7}},
            {'id': 'b', 'state': 'OPEN', 'dueDate': '2026-01-01', 'propertyUnit': {'propertyId': '7'}},
            {'id': 'c', 'state': 'OPEN', 'dueDate': '2026-02-01', 'propertyUnit': None},
            {'id': 'd', 'state': 'OPEN', 'dueDate': '2026-03-01', 'propertyUnit': {'propertyId': True}},
            {'id': 'e', 'state': 'PAID', 'dueDate': '2026-01-01', 'propertyUnit': {'propertyId': 'other'}},
        ]
        result = review_invoice_aging(rows, '2026-03-31', ['OPEN'], limit=1, offset=1)
        self.assertEqual(result['matched'], 4)
        self.assertEqual(result['property_breakdown'], [
            {'property_id': '7', 'matched': 2, 'bucket_counts': {'1_30': 1, '31_60': 0, '61_90': 1, 'over_90': 0}},
            {'property_id': None, 'matched': 2, 'bucket_counts': {'1_30': 1, '31_60': 1, '61_90': 0, 'over_90': 0}},
        ])
        selected = review_invoice_aging(rows, '2026-03-31', ['OPEN'], property_id='7', limit=1, offset=1)
        self.assertEqual((selected['property_id'], selected['source_rows'], selected['matched']), ('7', 5, 2))
        self.assertEqual(len(selected['invoices']), 1)
        self.assertEqual(selected['property_breakdown'], result['property_breakdown'][:1])
        self.assertEqual(review_invoice_aging(rows, '2026-03-31', ['OPEN'], property_id='missing')['matched'], 0)
        with self.assertRaises(ValueError):
            review_invoice_aging(rows, '2026-03-31', ['OPEN'], property_id=' ')

    def test_live_property_filter_is_local_and_checked_before_request(self):
        rows = [{'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01', 'propertyUnit': {'propertyId': 7}},
                {'id': 'b', 'state': 'OPEN', 'dueDate': '2026-01-01', 'propertyUnit': None}]
        response = {'invoices': rows, 'count': 2, 'windows_read': 1, 'note': 'Window note.'}
        with patch('baselane_mcp.server.Connector.from_environment') as connector, \
             patch('baselane_mcp.server._invoices', return_value=response) as direct, \
             patch('baselane_mcp.server._invoices_by_due_date', return_value=response) as windowed:
            for start in (None, '2026-01-01'):
                result = review_live_rent_invoice_aging('2026-03-31', 'OPEN', due_date_start=start, property_id='7')
                self.assertEqual((result['baselane_count'], result['source_rows'], result['matched']), (2, 2, 1))
            direct.assert_called_once_with(connector.return_value._request, state='OPEN')
            windowed.assert_called_once_with(connector.return_value._request, '2026-01-01', '2026-03-31', state='OPEN')
            connector.reset_mock()
            with self.assertRaises(ValueError):
                review_live_rent_invoice_aging('2026-03-31', 'OPEN', property_id=' ')
            connector.assert_not_called()

    def test_unit_aging_filter_applies_before_counts_and_amounts(self):
        rows = [
            {'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01', 'amount': '5.10', 'propertyUnit': {'propertyId': 7, 'unitId': 2}},
            {'id': 'b', 'state': 'OPEN', 'dueDate': '2026-02-01', 'amount': '2.30', 'propertyUnit': {'propertyId': 7, 'unitId': '2'}},
            {'id': 'c', 'state': 'OPEN', 'dueDate': '2026-01-01', 'amount': '100.00', 'propertyUnit': {'propertyId': 7, 'unitId': 3}},
            {'id': 'd', 'state': 'OPEN', 'dueDate': '2026-01-01', 'amount': '100.00', 'propertyUnit': {'propertyId': 7, 'unitId': True}},
            {'id': 'e', 'state': 'OPEN', 'dueDate': '2026-01-01', 'amount': '100.00', 'propertyUnit': None},
        ]
        result = review_invoice_aging(rows, '2026-03-31', ['OPEN'], limit=1, property_id='7', unit_id='2', include_amounts=True)
        self.assertEqual((result['unit_id'], result['source_rows'], result['matched'], result['gross_invoice_amount']), ('2', 5, 2, '7.40'))
        self.assertEqual(result['property_breakdown'][0]['matched'], 2)
        self.assertTrue(result['truncated'])
        with patch('baselane_mcp.server.Connector.from_environment') as connector, \
             patch('baselane_mcp.server._invoices', return_value={'invoices': rows, 'count': len(rows)}):
            live = review_live_rent_invoice_aging('2026-03-31', 'OPEN', unit_id='2', include_amounts=True)
            self.assertEqual((live['matched'], live['baselane_count'], live['gross_invoice_amount']), (2, 5, '7.40'))
            connector.reset_mock()
            with self.assertRaises(ValueError):
                review_live_rent_invoice_aging('2026-03-31', 'OPEN', unit_id=' ')
            connector.assert_not_called()

    def test_live_wrapper_reports_upstream_count_and_validates_before_request(self):
        row = {'id': 'a', 'state': 'AWAITING_VERIFICATION', 'dueDate': '2026-01-01'}
        with patch('baselane_mcp.server.Connector.from_environment') as connector, \
             patch('baselane_mcp.server._invoices', return_value={'invoices': [row], 'count': 1}) as query:
            result = review_live_rent_invoice_aging('2026-03-31', 'PAYMENT_OUTSTANDING')
            self.assertEqual(result['baselane_count'], 1)
            self.assertEqual(result['matched'], 1)
            self.assertEqual(result['states'], ['AWAITING_VERIFICATION'])
            self.assertEqual(result['baselane_filter_state'], 'PAYMENT_OUTSTANDING')
            query.assert_called_once_with(connector.return_value._request, state='PAYMENT_OUTSTANDING')
            with self.assertRaises(ValueError):
                review_live_rent_invoice_aging('invalid', 'OPEN')
            self.assertEqual(query.call_count, 1)
            query.return_value = {'invoices': [], 'count': 0}
            self.assertEqual(review_live_rent_invoice_aging('2026-03-31', 'PAYMENT_OUTSTANDING')['states'], [])

    def test_live_aging_filters_individual_states_across_unfiltered_invoices(self):
        rows = [{'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01', 'amount': '10'},
                {'id': 'b', 'state': 'LATE', 'dueDate': '2026-02-01', 'amount': '20'},
                {'id': 'c', 'state': 'PAID', 'dueDate': '2026-01-01', 'amount': '30'}]
        response = {'invoices': rows, 'count': 3, 'windows_read': 1, 'note': 'Window completeness is unverified.'}
        with patch('baselane_mcp.server.Connector.from_environment') as connector, \
             patch('baselane_mcp.server._invoices', return_value=response) as direct, \
             patch('baselane_mcp.server._invoices_by_due_date', return_value=response) as windowed:
            for start in (None, '2026-01-01'):
                result = review_live_rent_invoice_aging('2026-03-31', due_date_start=start,
                            invoice_states=['OPEN', 'LATE'], include_amounts=True)
                self.assertEqual(result['matched'], 2)
                self.assertEqual(result['gross_invoice_amount'], '30.00')
                self.assertEqual(result['states'], ['LATE', 'OPEN', 'PAID'])
                self.assertEqual(result['invoice_states_filter'], ['OPEN', 'LATE'])
                self.assertIsNone(result['baselane_filter_state'])
            direct.assert_called_once_with(connector.return_value._request, state=None)
            windowed.assert_called_once_with(connector.return_value._request, '2026-01-01', '2026-03-31', state=None)
            connector.reset_mock()
            for kwargs in ({}, {'invoice_states': []}, {'invoice_states': ['OPEN', 'OPEN']},
                           {'state': ' ', 'invoice_states': ['OPEN']}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    review_live_rent_invoice_aging('2026-03-31', **kwargs)
            connector.assert_not_called()

    def test_live_aging_rejects_mismatched_counts(self):
        row = {'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01'}
        with patch('baselane_mcp.server.Connector.from_environment'), \
             patch('baselane_mcp.server._invoices') as direct, \
             patch('baselane_mcp.server._invoices_by_due_date') as windowed:
            for start, query in ((None, direct), ('2026-01-01', windowed)):
                for count in (-1, 0, 2):
                    with self.subTest(start=start, count=count):
                        query.return_value = {'invoices': [row], 'count': count}
                        with self.assertRaisesRegex(ValueError, 'invoice count does not match'):
                            review_live_rent_invoice_aging('2026-03-31', 'OPEN', due_date_start=start)

    def test_live_aging_uses_checked_windows_when_start_date_is_supplied(self):
        rows = [{'id': 'a', 'state': 'AWAITING_VERIFICATION', 'dueDate': '2026-01-01'},
                {'id': 'b', 'state': 'OTHER', 'dueDate': '2026-03-31'}]
        response = {'invoices': rows, 'count': 2, 'windows_read': 2, 'note': 'Window completeness is unverified.'}
        with patch('baselane_mcp.server.Connector.from_environment') as connector, \
             patch('baselane_mcp.server._invoices_by_due_date', return_value=response) as query:
            result = review_live_rent_invoice_aging('2026-03-31', 'PAYMENT_OUTSTANDING', due_date_start='2026-01-01')
            query.assert_called_once_with(connector.return_value._request, '2026-01-01', '2026-03-31',
                                          state='PAYMENT_OUTSTANDING')
            self.assertEqual((result['matched'], result['baselane_count'], result['windows_read']), (1, 2, 2))
            self.assertEqual(result['states'], ['AWAITING_VERIFICATION', 'OTHER'])
            self.assertEqual(result['due_date_start'], '2026-01-01')
            self.assertIn('excludes invoices due before', result['note'])
            connector.reset_mock()
            for start in ('invalid', '2026-04-01'):
                with self.subTest(start=start), self.assertRaises(ValueError):
                    review_live_rent_invoice_aging('2026-03-31', 'OPEN', due_date_start=start)
            connector.assert_not_called()

    def test_live_aging_checks_requested_lease_in_both_read_modes(self):
        row = {'id': 'a', 'state': 'OPEN', 'dueDate': '2026-01-01', 'leaseId': 42}
        response = {'invoices': [row], 'count': 1, 'windows_read': 1, 'note': 'Window note.'}
        with patch('baselane_mcp.server.Connector.from_environment') as connector, \
             patch('baselane_mcp.server._invoices', return_value=response) as direct, \
             patch('baselane_mcp.server._invoices_by_due_date', return_value=response) as windowed:
            for start in (None, '2026-01-01'):
                result = review_live_rent_invoice_aging('2026-03-31', 'OPEN', due_date_start=start, lease_id='42')
                self.assertEqual((result['lease_id'], result['matched']), ('42', 1))
                with self.assertRaisesRegex(ValueError, 'outside the requested lease'):
                    review_live_rent_invoice_aging('2026-03-31', 'OPEN', due_date_start=start, lease_id='other')
            direct.assert_any_call(connector.return_value._request, state='OPEN', lease_id='42')
            windowed.assert_any_call(connector.return_value._request, '2026-01-01', '2026-03-31',
                                     state='OPEN', lease_id='42')
            connector.reset_mock()
            with self.assertRaises(ValueError):
                review_live_rent_invoice_aging('2026-03-31', 'OPEN', lease_id=' ')
            connector.assert_not_called()
