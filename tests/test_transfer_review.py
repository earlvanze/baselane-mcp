import unittest
from datetime import date, timedelta
from unittest.mock import patch

from baselane_mcp import transfer_review
from baselane_mcp.transfer_review import review_transfer

PLAN = {'from_transfer_account_id': 10, 'to_transfer_account_id': 20, 'amount': '40.00', 'transfer_date': '2030-01-10'}
ELIGIBILITY = {'available_balance': '100.00', 'source': {'bank_account_id': '1'}, 'destination': {'bank_account_id': '2'}}


class TransferReviewTests(unittest.TestCase):
    def setUp(self):
        self.payments, self.rows = [], {'1': [], '2': []}
        patcher = patch.object(transfer_review, 'list_scheduled_payments', side_effect=lambda g: {'payments': self.payments})
        self.scheduled = patcher.start()
        self.addCleanup(patcher.stop)
        clock = patch.object(transfer_review, 'date', wraps=date)
        clock.start().today.side_effect = lambda: self.today
        self.addCleanup(clock.stop)
        self.today = date(2030, 1, 10)

    def graphql(self, payload):
        account = payload['variables']['input']['filter']['bankAccountId']
        return {'data': {'transactions': {'total': len(self.rows[account]), 'data': self.rows[account][:transfer_review.PAGE_SIZE]}}}

    def row(self, account, amount, day='2030-01-05', pending=False):
        self.rows[account].append({'id': f'{account}{len(self.rows[account])}', 'date': day, 'amount': amount,
                                   'bankAccountId': int(account), 'pending': pending})

    def pay(self, amount, source='10'):
        self.payments.append({'transfer_id': '5', 'date': '2030-01-12', 'amount': amount, 'payee': 'Example', 'from_transfer_account_id': source})

    def review(self, plan=PLAN):
        return review_transfer(plan, ELIGIBILITY, self.graphql)

    def test_scheduled_payments_are_compared_with_the_remaining_balance(self):
        self.pay('60.00')
        self.pay('500.00', source='99')
        self.assertEqual(self.review()['warnings'], [])
        self.pay('0.01')
        warning = self.review()['warnings'][0]
        self.assertEqual((warning['warning'], warning['shortfall'], warning['balance_after_transfer']),
                         ('scheduled_payments_not_covered', '0.01', '60.00'))

    def test_repeat_needs_both_recent_legs(self):
        self.row('1', -40)
        self.assertEqual(self.review()['warnings'], [])
        self.row('2', 40)
        warning = self.review()['warnings'][0]
        self.assertEqual((warning['warning'], warning['source_transaction_ids'], warning['destination_transaction_ids']),
                         ('same_amount_recently_moved', ['10'], ['20']))

    def test_old_or_different_transfers_do_not_warn(self):
        self.row('1', -40, '2030-01-02')
        self.row('1', -41)
        self.row('2', 40)
        result = self.review()
        self.assertEqual((result['warnings'], result['not_checked']), ([], []))

    def test_future_transfer_is_compared_with_recent_history(self):
        today = self.today
        self.row('1', -40, (today - timedelta(days=1)).isoformat())
        self.row('2', 40, today.isoformat())
        plan = {**PLAN, 'transfer_date': (today + timedelta(days=14)).isoformat()}
        self.assertEqual([w['warning'] for w in self.review(plan)['warnings']], ['same_amount_recently_moved'])

    def test_failed_checks_are_reported_not_hidden(self):
        self.scheduled.side_effect = RuntimeError('unavailable')
        self.rows['1'] = [{'id': '1', 'date': '2030-01-05', 'amount': -1, 'bankAccountId': 9, 'pending': False}]
        result = self.review()
        self.assertEqual((result['warnings'], result['not_checked']), ([], ['scheduled_payments', 'recent_transfers']))

    def test_pending_rows_are_ignored(self):
        self.row('1', -40, pending=True)
        self.row('2', 40, pending=True)
        result = self.review()
        self.assertEqual((result['warnings'], result['not_checked']), ([], []))

    def test_only_truncated_recent_history_is_unchecked(self):
        for _ in range(transfer_review.PAGE_SIZE):
            self.row('1', -1)
        self.assertEqual(self.review()['not_checked'], [])
        self.row('1', -1)
        self.assertEqual(self.review()['not_checked'], ['recent_transfers'])


if __name__ == '__main__':
    unittest.main()
