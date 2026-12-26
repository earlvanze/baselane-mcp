import unittest
from unittest.mock import patch

from baselane_mcp import scheduled
from baselane_mcp.scheduled import IncompleteScheduledPayments, list_scheduled_payments


def row(i, amount, day, **extra):
    return {'transferId': i, 'name': f'Payee {i}', 'amount': amount, 'transferDate': day,
            'paymentMethodType': 'TRANSFER_OUT', 'invitationPending': False, **extra}


class ScheduledTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row(3, 60, '2030-01-09'), row(1, 100.10, '2030-01-02', totalNumberOfPayments=0),
                     row(2, 50, '2030-01-02', recurringPaymentId=7, totalNumberOfPayments=12, totalProcessedTransfers=4,
                         recurrencePattern={'type': 'MONTHLY', 'interval': 1}, toTransferAccountId=20)]
        self.source = {1: 10, 2: 10, 3: 20}
        self.changed = {}
        self.requests = []
        patcher = patch.object(scheduled, 'list_active_transfer_accounts', return_value=[
            {'transfer_account_id': 10, 'available_balance': 120.0}, {'transfer_account_id': 20, 'available_balance': 60}])
        self.accounts = patcher.start()
        self.addCleanup(patcher.stop)

    def graphql(self, payload):
        self.requests.append(payload)
        if payload['operationName'] == 'GetScheduledPayments':
            return {'data': {'scheduledPayments': self.rows}}
        i = int(payload['variables']['transferId'])
        r = next(r for r in self.rows if r['transferId'] == i)
        account = self.source[i]
        return {'data': {'scheduledOneTimePaymentDetails': {
            'id': str(i), 'status': 'SCHEDULED', 'amount': r['amount'], 'transferDate': r['transferDate'],
            'fromTransferAccountId': account, 'fromTransferAccount': {'id': account, 'name': f'Account {account}'}, **self.changed}}}

    def test_lists_in_date_order_with_shortfall_per_account(self):
        result = list_scheduled_payments(self.graphql)
        self.assertEqual([p['transfer_id'] for p in result['payments']], ['1', '2', '3'])
        self.assertEqual(result['payments'][1]['recurring_payment_id'], '7')
        self.assertIsNone(result['payments'][0]['payments_total'])
        self.assertEqual(result['payments'][1]['to_transfer_account_id'], '20')
        first, second = result['accounts']
        self.assertEqual((first['available_balance'], first['scheduled_total'], first['shortfall'], first['first_short_date']),
                         ('120.00', '150.10', '30.10', '2030-01-02'))
        self.assertEqual((second['shortfall'], second['first_short_date']), ('0.00', None))

    def test_through_date_is_inclusive_and_skips_later_details(self):
        result = list_scheduled_payments(self.graphql, '2030-01-02')
        self.assertEqual(result['count'], 2)
        self.assertEqual(len(self.requests), 3)

    def test_unknown_balance_is_not_reported_as_covered(self):
        self.source[3] = 99
        entry = list_scheduled_payments(self.graphql)['accounts'][1]
        self.assertIsNone(entry['available_balance'])
        self.assertIsNone(entry['shortfall'])

    def test_empty_schedule(self):
        self.rows = []
        result = list_scheduled_payments(self.graphql)
        self.assertEqual((result['count'], result['accounts']), (0, []))
        self.accounts.assert_not_called()

    def test_only_paying_account_balances_must_be_valid(self):
        self.accounts.return_value.append({'transfer_account_id': 30, 'available_balance': 'n/a'})
        self.assertEqual(list_scheduled_payments(self.graphql)['count'], 3)
        self.accounts.return_value[0]['available_balance'] = 'n/a'
        with self.assertRaises(IncompleteScheduledPayments):
            list_scheduled_payments(self.graphql)

    def test_rejects_bad_dates(self):
        for value in ('2030-1-2', '01/02/2030', 5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                list_scheduled_payments(self.graphql, value)
        self.assertEqual(self.requests, [])

    def test_rejects_incomplete_or_changed_data(self):
        for changed in ({'amount': 1}, {'transferDate': '2030-02-01'}, {'id': '9'},
                        {'fromTransferAccountId': None, 'fromTransferAccount': None}):
            self.changed = changed
            with self.subTest(changed=changed), self.assertRaises(IncompleteScheduledPayments):
                list_scheduled_payments(self.graphql)
        self.changed = {}
        for rows in (None, [row(1, 5, 'soon')], [row(1, 'x', '2030-01-02')], [row(1, 5, '2030-01-02')] * 2):
            self.rows = rows
            with self.subTest(rows=rows), self.assertRaises(IncompleteScheduledPayments):
                list_scheduled_payments(self.graphql)
        with self.assertRaises(IncompleteScheduledPayments):
            list_scheduled_payments(lambda payload: {'errors': [{'message': 'no'}]})

    def test_queries_never_ask_for_payee_bank_numbers(self):
        for query in (scheduled.SCHEDULED_PAYMENTS_QUERY, scheduled.SCHEDULED_PAYMENT_SOURCE_QUERY):
            self.assertNotIn('accountNumber', query)
            self.assertNotIn('routingNumber', query)
            self.assertNotIn('mutation', query)


if __name__ == '__main__':
    unittest.main()
