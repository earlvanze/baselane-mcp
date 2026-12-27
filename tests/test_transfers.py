import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.transfers import build_transfer_plan, check_transfer_eligibility, execute_transfer, list_active_transfer_accounts, list_transfer_states, get_transfer_state, record_transfer_reconciliation, TransferError, TransferStateError, TransferValidationError, TransferAuthenticationRequired, is_bank_otp_challenge, _write_state


def write_private(path, value):
    path.write_text(json.dumps(value))
    if os.name != 'nt':
        path.chmod(0o600)


def plan():
    return build_transfer_plan(from_transfer_account_id=101, to_transfer_account_id=102, amount='10.00',
        bookkeeping_note='Example transfer', property_id=103, tag_id=104, transfer_date=date.today().isoformat())


def accounts():
    return {'data': {'bankAccounts': [
        {'id': '1', 'transferAccountId': 101, 'isExternal': False, 'isBankConnected': True, 'availableBalance': '20.00'},
        {'id': '2', 'transferAccountId': 102, 'isExternal': False, 'isBankConnected': True, 'availableBalance': '0.00'}]}}


class TransferTests(unittest.TestCase):
    def setUp(self):
        # CI's Windows temporary directory inherits a shared ACL; exercise the
        # transfer logic independently of that runner-specific ACL.
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def test_eligibility_is_read_only_and_masks_account_numbers(self):
        response = accounts()
        response['data']['bankAccounts'][0]['accountNumber'] = '12345'
        calls = []
        def runner(request):
            calls.append(request)
            return response
        result = check_transfer_eligibility(plan(), runner)
        self.assertEqual([call['operationName'] for call in calls], ['BankAccountsActive'])
        self.assertEqual(result['source']['account_number'], '••••2345')
        self.assertEqual(result['available_balance'], '20.00')
        self.assertEqual(result['destination']['transfer_account_id'], 102)

    def test_eligibility_rejects_missing_account_and_unusable_balance(self):
        for balance in (None, 'NaN', '9.99'):
            with self.subTest(balance=balance):
                response = accounts()
                response['data']['bankAccounts'][0]['availableBalance'] = balance
                with self.assertRaises(TransferValidationError):
                    check_transfer_eligibility(plan(), lambda _: response)
        response = accounts()
        response['data']['bankAccounts'].pop()
        with self.assertRaises(TransferValidationError):
            check_transfer_eligibility(plan(), lambda _: response)

    @unittest.skipUnless(os.name == 'nt', 'Windows ACL check')
    def test_windows_acl_rejection_stops_submission(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.json'
            p, calls = plan(), []
            with patch('baselane_mcp.connector.windows_private', return_value=False):
                with self.assertRaises(RuntimeError):
                    execute_transfer(plan=p, confirmation_token=p['confirmation_token'],
                                     graphql_runner=calls.append, state_path=path)
            self.assertEqual(calls, [])
            self.assertFalse(path.exists())

    @unittest.skipIf(os.name == 'nt', 'POSIX permissions and symbolic links')
    def test_insecure_receipt_and_symlink_block_submission_before_network(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.json'
            p = plan()
            for kind in ('public', 'symlink', 'dangling'):
                with self.subTest(kind=kind):
                    path.unlink(missing_ok=True)
                    if kind == 'public':
                        write_private(path, {'transfers': {}})
                        path.chmod(0o644)
                    else:
                        target = Path(root) / 'target'
                        if kind == 'symlink':
                            write_private(target, {'transfers': {}})
                        else:
                            target.unlink(missing_ok=True)
                        path.symlink_to(target)
                    calls = []
                    with self.assertRaises((OSError, RuntimeError)):
                        execute_transfer(plan=p, confirmation_token=p['confirmation_token'],
                                         graphql_runner=calls.append, state_path=path)
                    self.assertEqual(calls, [])

    @unittest.skipIf(os.name == 'nt', 'POSIX permissions')
    def test_insecure_lock_blocks_submission_before_network(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.json'
            lock = Path(root) / 'state.json.lock'
            lock.touch(mode=0o600)
            lock.chmod(0o644)
            p, calls = plan(), []
            with self.assertRaises(RuntimeError):
                execute_transfer(plan=p, confirmation_token=p['confirmation_token'],
                                 graphql_runner=calls.append, state_path=path)
            self.assertEqual(calls, [])
            self.assertFalse(path.exists())

    def test_failed_receipt_write_removes_temporary_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.json'
            write_private(path, {'transfers': {}})
            before = path.read_bytes()
            with patch('baselane_mcp.transfers.os.replace', side_effect=OSError('failure')):
                with self.assertRaises(OSError):
                    _write_state(path, {'transfers': {'example': {}}})
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(list(Path(root).iterdir()), [path])

    def test_otp_challenge_is_visible_but_blocks_retry(self):
        with tempfile.TemporaryDirectory() as root:
            p = plan(); calls = []; path = Path(root) / 'state.json'
            def run(payload):
                if payload['operationName'] == 'BankAccountsActive': return accounts()
                calls.append(payload)
                return {'errors': [{'extensions': {'code': 'OTP_REQUIRED'}}], 'data': {'createTransfer': None}}
            kw = dict(plan=p, confirmation_token=p['confirmation_token'], graphql_runner=run, state_path=path)
            with self.assertRaises(TransferAuthenticationRequired) as caught: execute_transfer(**kw)
            self.assertTrue(caught.exception.cash_movement_may_require_reconciliation)
            receipt = json.loads(path.read_text())['transfers'][p['confirmation_token']]
            self.assertEqual((receipt['status'], receipt['challenge_type']), ('verification_failed', 'bank_otp'))
            with self.assertRaises(TransferStateError): execute_transfer(**kw)
            self.assertEqual(len(calls), 1)

    def test_ambiguous_challenge_is_not_classified(self):
        error = {'extensions': {'code': 'OTP_REQUIRED'}}
        for result in ({'errors': [error, error]}, {'errors': [error], 'data': {'createTransfer': {'id': 'x'}}},
                       {'errors': [dict(error, path=['anotherField'])]}, {'errors': [{'message': 'OTP_REQUIRED'}]}):
            self.assertFalse(is_bank_otp_challenge(result))

    def test_receipt_discovery_is_paginated_and_does_not_change_state(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'transfers.json'
            self.assertEqual(list_transfer_states(state_path=path)['total'], 0)
            payload = {'transfers': {
                'BASELANE-TRANSFER-b': {'status': 'submitting', 'plan': {'amount': '10.00'}},
                'BASELANE-TRANSFER-a': {'status': 'submitted', 'receipt': {'transfer_id': 'example'}}}}
            write_private(path, payload)
            before = path.read_bytes()
            first = list_transfer_states(state_path=path, limit=1)
            second = list_transfer_states(state_path=path, limit=1, offset=1)
            self.assertEqual((first['total'], first['truncated']), (2, True))
            self.assertEqual(first['transfers'][0]['confirmation_token'], 'BASELANE-TRANSFER-a')
            self.assertEqual(second['transfers'][0]['status'], 'submitting')
            self.assertFalse(second['truncated'])
            self.assertEqual(path.read_bytes(), before)
            for arguments in ({'limit': 0}, {'offset': True}):
                with self.assertRaises(TransferValidationError):
                    list_transfer_states(state_path=path, **arguments)

    def test_incomplete_or_conflicting_account_response_stops_before_mutation(self):
        conflicting = accounts()
        conflicting['data']['bankAccounts'].append(
            {'id': 'different', 'transferAccountId': 101, 'isExternal': False,
             'isBankConnected': True, 'availableBalance': '100.00'})
        for response in ({'data': {}}, conflicting):
            with self.subTest(response=response), tempfile.TemporaryDirectory() as root:
                calls = []
                def run(payload):
                    calls.append(payload['operationName'])
                    return response
                p = plan()
                with self.assertRaises(TransferError):
                    execute_transfer(plan=p, confirmation_token=p['confirmation_token'],
                                     graphql_runner=run, state_path=Path(root) / 'state.json')
                self.assertEqual(calls, ['BankAccountsActive'])
                self.assertFalse((Path(root) / 'state.json').exists())

    def test_ambiguous_or_invalid_account_id_blocks_preview_and_submission(self):
        ambiguous = accounts()
        ambiguous['data']['bankAccounts'].append(
            {'id': '3', 'transferAccountId': '0101', 'isExternal': False,
             'isBankConnected': True, 'availableBalance': '100.00'})
        invalid = accounts()
        invalid['data']['bankAccounts'].append(
            {'id': '3', 'transferAccountId': 101.9, 'isExternal': False,
             'isBankConnected': True, 'availableBalance': '100.00'})
        for response in (ambiguous, invalid):
            with self.subTest(response=response), tempfile.TemporaryDirectory() as root:
                calls = []
                def run(request):
                    calls.append(request['operationName'])
                    return response
                p = plan()
                with self.assertRaises(TransferError):
                    check_transfer_eligibility(p, run)
                with self.assertRaises(TransferError):
                    execute_transfer(plan=p, confirmation_token=p['confirmation_token'],
                                     graphql_runner=run, state_path=Path(root) / 'state.json')
                self.assertEqual(calls, ['BankAccountsActive', 'BankAccountsActive'])
                self.assertFalse((Path(root) / 'state.json').exists())

    def test_consistent_nested_and_top_level_account_is_merged(self):
        child = {'id': '2', 'transferAccountId': 102, 'isExternal': False,
                 'isBankConnected': True, 'availableBalance': '10.00'}
        response = {'data': {'bankAccounts': [{'id': '1', 'subAccounts': [child]}, dict(child)]}}
        listed = list_active_transfer_accounts(lambda _: response)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['mfa_bank_account_id'], '1')

    def test_missing_transfer_receipt_does_not_imply_retry_is_safe(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.json'
            token = plan()['confirmation_token']
            missing = get_transfer_state(confirmation_token=token, state_path=path)
            self.assertEqual(missing['status'], 'not_found')
            self.assertTrue(missing['cash_movement_may_require_reconciliation'])
            self.assertFalse(missing['retry_safe'])
            self.assertIn('does not establish', missing['note'])
            write_private(path, {'transfers': {token: {'status': 'unexpected'}}})
            unknown = get_transfer_state(confirmation_token=token, state_path=path)
            self.assertTrue(unknown['cash_movement_may_require_reconciliation'])
            self.assertFalse(unknown['retry_safe'])
            for invalid in (None, '', 'BASELANE-TRANSFER-a'):
                with self.subTest(invalid=invalid), self.assertRaises(TransferValidationError):
                    get_transfer_state(confirmation_token=invalid, state_path=path)

    def test_unrecognized_receipt_state_blocks_submission(self):
        with tempfile.TemporaryDirectory() as root:
            p = plan(); path = Path(root) / 'state.json'; calls = []
            write_private(path, {'transfers': {p['confirmation_token']: {'status': 'unexpected'}}})
            with self.assertRaises(TransferStateError):
                execute_transfer(plan=p, confirmation_token=p['confirmation_token'], graphql_runner=calls.append, state_path=path)
            self.assertEqual(calls, [])

    def test_damaged_other_receipt_blocks_new_intent_before_network(self):
        original = plan()
        inputs = {k: v for k, v in original.items() if k not in ('confirmation_token', 'type')}
        separate = build_transfer_plan(**inputs, intent_id='another_intent')
        for item in ({'status': 'unexpected', 'plan': original},
                     {'status': 'submitting', 'plan': {'confirmation_token': original['confirmation_token']}},
                     {'status': 'verification_failed', 'plan': dict(original, amount='11.00')}):
            with self.subTest(item=item), tempfile.TemporaryDirectory() as root:
                path = Path(root) / 'state.json'
                write_private(path, {'version': 1, 'transfers': {original['confirmation_token']: item}})
                before = path.read_bytes()
                calls = []
                with self.assertRaises(TransferStateError):
                    execute_transfer(plan=separate, confirmation_token=separate['confirmation_token'],
                                     graphql_runner=calls.append, state_path=path)
                self.assertEqual(calls, [])
                self.assertEqual(path.read_bytes(), before)

    def test_graphql_errors_block_retry_even_with_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            p = plan(); calls = []
            def run(payload):
                if payload['operationName'] == 'BankAccountsActive': return accounts()
                calls.append(payload)
                return {'errors': [{'message': 'partial failure'}], 'data': {'createTransfer': {'id': 'example'}}}
            kw = dict(plan=p, confirmation_token=p['confirmation_token'], graphql_runner=run, state_path=Path(root) / 'state.json')
            with self.assertRaises(TransferStateError): execute_transfer(**kw)
            with self.assertRaises(TransferStateError): execute_transfer(**kw)
            self.assertEqual(len(calls), 1)

    def test_submit_once_and_replay_returns_receipt(self):
        with tempfile.TemporaryDirectory() as root:
            p = plan(); calls = []
            def run(payload):
                calls.append(payload)
                if payload['operationName'] == 'BankAccountsActive': return accounts()
                return {'data': {'createTransfer': {'id': 'transfer-a', 'fromTransferAccountId': 101,
                    'toTransferAccountId': 102, 'amount': '10.00', 'type': 'INTERNAL_TRANSFER', 'transferDate': p['transfer_date']}}}
            kw = dict(plan=p, confirmation_token=p['confirmation_token'], graphql_runner=run, state_path=Path(root) / 'state.json')
            self.assertEqual(execute_transfer(**kw)['status'], 'submitted')
            self.assertEqual(execute_transfer(**kw)['status'], 'already_submitted')
            self.assertEqual(len([c for c in calls if c['operationName'] == 'createTransfer']), 1)

    def test_timeout_blocks_retry(self):
        with tempfile.TemporaryDirectory() as root:
            p = plan(); calls = []
            def run(payload):
                if payload['operationName'] == 'BankAccountsActive': return accounts()
                calls.append(payload); raise TimeoutError()
            kw = dict(plan=p, confirmation_token=p['confirmation_token'], graphql_runner=run, state_path=Path(root) / 'state.json')
            with self.assertRaises(TransferStateError): execute_transfer(**kw)
            with self.assertRaises(TransferStateError): execute_transfer(**kw)
            self.assertEqual(len(calls), 1)

    def test_reconciled_transfer_allows_separately_approved_identical_intent(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.json'; original = plan(); calls = []
            def timeout(payload):
                if payload['operationName'] == 'BankAccountsActive': return accounts()
                calls.append(payload); raise TimeoutError()
            def execute(p, runner):
                return execute_transfer(plan=p, confirmation_token=p['confirmation_token'], graphql_runner=runner, state_path=path)
            with self.assertRaises(TransferStateError): execute(original, timeout)
            inputs = {k: v for k, v in original.items() if k not in ('confirmation_token', 'type')}
            separate = build_transfer_plan(**inputs, intent_id='separate_action')
            with self.assertRaisesRegex(TransferStateError, 'unresolved receipt'): execute(separate, timeout)
            self.assertEqual(len(calls), 1)
            for outcome, evidence, confirm in [('verified_not_submitted', 'checked', False),
                                               ('unknown', 'checked', True), ('verified_submitted', '', True)]:
                with self.assertRaises(TransferValidationError):
                    record_transfer_reconciliation(confirmation_token=original['confirmation_token'], outcome=outcome,
                                                   evidence=evidence, confirm=confirm, state_path=path)
            record_transfer_reconciliation(confirmation_token=original['confirmation_token'], outcome='verified_not_submitted',
                                           evidence='Checked bank transfer history', confirm=True, state_path=path)
            receipt = get_transfer_state(confirmation_token=original['confirmation_token'], state_path=path)
            self.assertEqual(receipt['reconciliation']['evidence'], 'Checked bank transfer history')
            self.assertEqual(list_transfer_states(state_path=path)['transfers'][0]['reconciliation'], receipt['reconciliation'])
            with self.assertRaises(TransferStateError): execute(original, timeout)
            def success(payload):
                if payload['operationName'] == 'BankAccountsActive': return accounts()
                calls.append(payload)
                return {'data': {'createTransfer': {'id': 'new', 'fromTransferAccountId': 101,
                    'toTransferAccountId': 102, 'amount': '10.00', 'type': 'INTERNAL_TRANSFER', 'transferDate': original['transfer_date']}}}
            self.assertEqual(execute(separate, success)['status'], 'submitted')
            self.assertNotIn('intent_id', calls[-1]['variables']['input'])
            with self.assertRaises(TransferStateError):
                record_transfer_reconciliation(confirmation_token=original['confirmation_token'], outcome='verified_submitted',
                                               evidence='checked', confirm=True, state_path=path)

    def test_tampered_plan_and_insufficient_funds_block(self):
        with tempfile.TemporaryDirectory() as root:
            p = plan(); p['amount'] = '15.00'; calls = []
            with self.assertRaises(TransferValidationError):
                execute_transfer(plan=p, confirmation_token=p['confirmation_token'], graphql_runner=calls.append, state_path=Path(root) / 'state.json')
            self.assertEqual(calls, [])
            p = plan()
            def low(payload):
                response = accounts(); response['data']['bankAccounts'][0]['availableBalance'] = '1.00'; return response
            with self.assertRaises(TransferValidationError):
                execute_transfer(plan=p, confirmation_token=p['confirmation_token'], graphql_runner=low, state_path=Path(root) / 'state2.json')


if __name__ == '__main__': unittest.main()
