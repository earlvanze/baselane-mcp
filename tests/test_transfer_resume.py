import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import server, transfer_review, transfers
from baselane_mcp.connector import Connector
from baselane_mcp.transfers import (TransferAuthenticationRequired, TransferError, TransferStateError, build_transfer_plan,
                                    execute_transfer, get_transfer_state, record_transfer_reconciliation, resume_transfer)

CHALLENGE = {'errors': [{'extensions': {'code': 'OTP_REQUIRED'}}], 'data': {'createTransfer': None}}


class ResumeTests(unittest.TestCase):
    def setUp(self):
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start()
            self.addCleanup(mock.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'transfers.json'
        self.plan = self.make()
        self.token = self.plan['confirmation_token']
        self.balance, self.filters = '20.00', []
        self.sent, self.replies, self.rows, self.scheduled = [], [CHALLENGE], {'1': [], '2': []}, []

    def make(self, **extra):
        return build_transfer_plan(from_transfer_account_id=101, to_transfer_account_id=102, amount='10.00', bookkeeping_note='Example',
                                   property_id=103, tag_id=104, transfer_date=date.today().isoformat(), **extra)

    def receipt(self):
        return {'data': {'createTransfer': {'id': '9', 'amount': 10, 'type': 'INTERNAL_TRANSFER', 'transferDate': self.plan['transfer_date'],
                                            'fromTransferAccountId': 101, 'toTransferAccountId': 102}}}

    def graphql(self, payload):
        operation = payload['operationName']
        if operation == 'BankAccountsActive':
            return {'data': {'bankAccounts': [
                {'id': i, 'transferAccountId': t, 'isExternal': False, 'isBankConnected': True, 'availableBalance': self.balance}
                for i, t in (('1', 101), ('2', 102))]}}
        if operation == 'GetScheduledPayments':
            return {'data': {'scheduledPayments': self.scheduled}}
        if operation == 'scheduledOneTimePaymentDetails':
            return {'data': {operation: {'id': '7', 'amount': 10, 'transferDate': self.plan['transfer_date'], 'fromTransferAccountId': 101}}}
        if operation == 'createTransfer':
            self.sent.append(payload)
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        self.filters.append(payload['variables']['input']['filter'])
        rows = self.rows[payload['variables']['input']['filter']['bankAccountId']]
        return {'data': {'transactions': {'total': len(rows), 'data': rows}}}

    def row(self, account, amount, pending=False, day=None):
        self.rows[account].append({'id': f'r{account}', 'date': (day or date.today()).isoformat(), 'amount': amount,
                                   'bankAccountId': int(account), 'pending': pending})

    def submit(self, plan=None):
        plan = plan or self.plan
        return execute_transfer(plan=plan, confirmation_token=plan['confirmation_token'], graphql_runner=self.graphql, state_path=self.path)

    def challenge(self):
        with self.assertRaises(TransferAuthenticationRequired):
            self.submit()

    def resume(self, separate=()):
        return resume_transfer(confirmation_token=self.token, graphql_runner=self.graphql, state_path=self.path, separate_ids=separate,
                               find_matches=lambda p, e, day: transfer_review.find_possible_matches(p, e, self.graphql, day))

    def status(self):
        return get_transfer_state(confirmation_token=self.token, state_path=self.path)['status']

    def test_resume_sends_the_same_request_once(self):
        self.challenge()
        self.assertEqual(self.status(), 'awaiting_bank_code')
        self.replies = [self.receipt()]
        self.assertEqual(self.resume()['status'], 'submitted')
        self.assertEqual(self.sent[0], self.sent[1])
        with self.assertRaises(TransferStateError):
            self.resume()
        self.assertEqual((self.submit()['status'], len(self.sent)), ('already_submitted', 2))

    def test_possible_matches_stop_until_confirmed_separate(self):
        cases = {'posted source': lambda: self.row('1', -10), 'pending source': lambda: self.row('1', -10, pending=True),
                 'destination only': lambda: self.row('2', 10), 'day before': lambda: self.row('1', -10, day=date.today() - timedelta(days=1)),
                 'scheduled': lambda: self.scheduled.append({'transferId': '7', 'amount': 10, 'transferDate': self.plan['transfer_date']})}
        self.challenge()
        for name, add in cases.items():
            with self.subTest(name):
                self.rows, self.scheduled = {'1': [], '2': []}, []
                add()
                result = self.resume()
                self.assertEqual((result['status'], len(result['matching_ids'])), ('possible_match_found', 1))
                self.assertEqual(self.resume(['other'])['status'], 'possible_match_found')
        self.assertEqual((len(self.sent), self.status()), (1, 'awaiting_bank_code'))

    def test_every_match_must_be_confirmed(self):
        self.challenge()
        self.row('1', -10)
        self.row('2', 10)
        found = self.resume()['matching_ids']
        self.assertEqual(found, ['r1', 'r2'])
        self.assertEqual(self.resume(found[:1])['matching_ids'], ['r2'])
        self.replies = [self.receipt()]
        self.assertEqual(self.resume(found)['status'], 'submitted')

    def test_match_is_reported_even_when_the_balance_is_used_up(self):
        self.challenge()
        self.row('1', -10)
        self.balance = '0.00'
        self.assertEqual(self.resume()['status'], 'possible_match_found')
        with self.assertRaisesRegex(TransferError, 'insufficient'):
            self.resume(['r1'])
        self.assertEqual((len(self.sent), self.status()), (1, 'awaiting_bank_code'))

    def test_hidden_and_deleted_rows_are_checked(self):
        self.challenge()
        self.filters = []
        self.replies = [self.receipt()]
        self.resume()
        self.assertEqual(len(self.filters), 2)
        for used in self.filters:
            self.assertFalse({'isHidden', 'isDeleted'} & set(used))

    def test_date_is_checked_again_after_the_match_search(self):
        self.challenge()
        with patch.object(transfers, 'date', wraps=date) as clock:
            clock.today.return_value = date.today()
            def slow(*_):
                clock.today.return_value = date.today() + timedelta(days=1)
                return []
            with self.assertRaisesRegex(TransferStateError, 'date has passed'):
                resume_transfer(confirmation_token=self.token, graphql_runner=self.graphql, state_path=self.path, find_matches=slow)
        self.assertEqual((len(self.sent), self.status()), (1, 'awaiting_bank_code'))

    def test_waiting_transfer_is_saved_as_uncertain_for_older_versions(self):
        self.challenge()
        saved = json.loads(self.path.read_text())['transfers'][self.token]
        self.assertEqual(saved['status'], 'verification_failed')
        del saved['challenged_on']  # an older version's record cannot be resumed
        self.path.write_text(json.dumps({'version': 1, 'transfers': {self.token: saved}}))
        with self.assertRaises(TransferStateError):
            self.resume()

    def test_unrelated_rows_do_not_stop_it(self):
        self.challenge()
        self.row('1', -11)
        self.row('1', 10)
        self.row('2', 10, day=date.today() - timedelta(days=3))
        self.replies = [self.receipt()]
        self.assertEqual(self.resume()['status'], 'submitted')

    def test_incomplete_check_sends_nothing(self):
        self.challenge()
        self.rows['1'] = [{'id': 'x'}]
        with self.assertRaisesRegex(TransferStateError, 'nothing was sent'):
            self.resume()
        self.assertEqual((len(self.sent), self.status()), (1, 'awaiting_bank_code'))

    def test_second_challenge_keeps_waiting_and_a_timeout_does_not(self):
        self.challenge()
        first = json.loads(self.path.read_text())
        self.replies = [CHALLENGE]
        with self.assertRaises(TransferAuthenticationRequired):
            self.resume()
        self.assertEqual(json.loads(self.path.read_text()), first)
        self.replies = [TimeoutError()]
        with self.assertRaises(TransferStateError):
            self.resume()
        self.assertEqual(self.status(), 'verification_failed')
        with self.assertRaises(TransferStateError):
            self.resume()
        self.assertEqual(len(self.sent), 3)

    def test_waiting_transfer_blocks_resubmission_and_identical_plans(self):
        self.challenge()
        for plan in (self.plan, self.make(intent_id='again')):
            with self.assertRaises(TransferStateError):
                self.submit(plan)
        self.assertEqual(len(self.sent), 1)

    def test_expired_plan_is_refused_but_can_be_closed(self):
        self.challenge()
        with patch.object(transfers, 'date', wraps=date) as clock:
            clock.today.return_value = date.today() + timedelta(days=1)
            with self.assertRaisesRegex(TransferStateError, 'date has passed'):
                self.resume()
        record_transfer_reconciliation(confirmation_token=self.token, outcome='verified_not_submitted', evidence='checked', confirm=True,
                                       state_path=self.path)
        self.assertEqual((self.status(), len(self.sent)), ('reconciled_not_submitted', 1))

    def test_server_tool_asks_for_the_code_step_then_finishes(self):
        fields = {k: v for k, v in self.plan.items() if k not in ('type', 'confirmation_token')}
        connector = Connector(None, self.path.parent)
        connector._request = self.graphql
        with patch.object(server.Connector, 'from_environment', return_value=connector):
            result = server.submit_cash_transfer(**fields, confirmation_token=self.token, confirm=True)
            self.assertEqual(result['status'], 'verification_required')
            with self.assertRaises(ValueError):
                server.resume_cash_transfer(self.token)
            self.row('1', -10)
            found = server.resume_cash_transfer(self.token, True)
            self.assertIn('Nothing was sent', found['note'])
            self.replies = [self.receipt()]
            self.assertEqual(server.resume_cash_transfer(self.token, True, found['matching_ids'])['status'], 'submitted')


if __name__ == '__main__':
    unittest.main()
