import os
import tempfile
import sqlite3
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.graphql_mutation import PAYMENT_FLAG, _prepare, get_receipt, prepare, receipts, resolve_receipt, submit
from baselane_mcp.server import get_graphql_mutation_receipt


class GraphqlMutationTests(unittest.TestCase):
    def setUp(self):
        private_acl = patch('baselane_mcp.connector.windows_private', return_value=True)
        private_acl.start()
        self.addCleanup(private_acl.stop)
        self.enterContext(patch.dict(os.environ))
        os.environ.pop(PAYMENT_FLAG, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.preview = prepare('mutation Change($id: ID!) { change(id: $id) { id } }', {'id': 'example'})

    def submit(self, request, **overrides):
        args = {'proposal': self.preview['proposal'], 'sha256': self.preview['sha256'], 'confirm': True}
        args.update(overrides)
        return submit(request, self.state, **args)

    def test_submit_once_and_recover_receipt(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'change': {'id': 'example'}}}
        self.assertEqual(self.submit(request)['status'], 'submitted')
        self.assertEqual(calls, [self.preview['proposal']])
        with self.assertRaisesRegex(ValueError, 'receipt already exists'):
            self.submit(request)
        self.assertEqual(len(calls), 1)
        self.assertEqual(receipts(self.state)['receipts'][0], {**self.preview, 'status': 'submitted'})

    def test_payment_mutations_are_refused_by_default(self):
        for query in ('mutation { initiatePayeeTransfer(input: {}) { id } }',
                      'mutation { addRecurringPayment(input: {}) { id } }',
                      'mutation { cancelUpcomingPayment(id: 1) }',
                      'mutation { updatePayeePaymentMethod(id: 1) { id } }',
                      'mutation { requestCheckStopPayment(id: 1) { id } }',
                      'mutation { orderCheckBook(id: 1) { id } }',
                      'mutation { change { id } harmless: addPayee(input: {}) { id } }',
                      'mutation { ... on Mutation { deletePayee(id: 1) } }',
                      'mutation { ...F } fragment F on Mutation { cancelRecurringPayments(id: 1) }',
                      'mutation($go: Boolean = false) { change { id } addPayee(input: {}) @include(if: $go) { id } }'):
            with self.subTest(query=query):
                with self.assertRaisesRegex(ValueError, 'external payment'):
                    prepare(query)
                preview = _prepare(query)
                with self.assertRaisesRegex(ValueError, 'external payment'):
                    self.submit(lambda _: self.fail('unexpected request'), **preview)
        self.assertEqual(receipts(self.state)['receipts'], [])

    def test_only_the_exact_flag_value_enables_payments(self):
        for value in ('', '0', 'true', 'yes', ' 1'):
            with self.subTest(value=value), patch.dict(os.environ, {PAYMENT_FLAG: value}):
                with self.assertRaisesRegex(ValueError, 'external payment'):
                    prepare('mutation { addPayee(input: {}) { id } }')

    def test_enabled_payment_needs_confirmation_and_is_sent_once_with_a_key(self):
        os.environ[PAYMENT_FLAG] = '1'
        preview = prepare('mutation P($amount: Float) { initiatePayeeTransfer(amount: $amount) { id } }', {'amount': 10})
        self.assertIn('approval', preview.pop('external_payment'))
        fail = lambda _: self.fail('unexpected request')
        with self.assertRaisesRegex(ValueError, 'explicit confirmation'):
            self.submit(fail, **preview, confirm=False)
        changed = {**preview['proposal'], 'variables': {'amount': 11}}
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.submit(fail, proposal=changed, sha256=preview['sha256'])
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'initiatePayeeTransfer': {'id': 'example'}}}
        self.assertEqual(self.submit(request, **preview)['status'], 'submitted')
        headers = calls[0].pop('requestHeaders')
        self.assertEqual(list(headers), ['x-idempotency-key'])
        uuid.UUID(headers['x-idempotency-key'])
        self.assertEqual(calls, [preview['proposal']])
        with self.assertRaisesRegex(ValueError, 'receipt already exists'):
            self.submit(fail, **preview)

    def test_turning_payments_off_stops_an_approved_preview(self):
        with patch.dict(os.environ, {PAYMENT_FLAG: '1'}):
            preview = prepare('mutation { addPayee(input: {}) { id } }')
        preview.pop('external_payment')
        with self.assertRaisesRegex(ValueError, 'external payment'):
            self.submit(lambda _: self.fail('unexpected request'), **preview)

    def test_enabled_payment_must_be_the_only_action(self):
        os.environ[PAYMENT_FLAG] = '1'
        for query in ('mutation { addPayee(input: {}) { id } change { id } }',
                      'mutation { a: initiatePayeeTransfer(input: {}) { id } b: initiatePayeeTransfer(input: {}) { id } }',
                      'mutation { addPayee(input: {}) { id } ...F } fragment F on Mutation { change { id } }'):
            with self.subTest(query=query), self.assertRaisesRegex(ValueError, 'only action'):
                prepare(query)

    def test_enabled_payment_may_use_a_response_fragment(self):
        os.environ[PAYMENT_FLAG] = '1'
        self.assertIn('external_payment', prepare('mutation { ...A } fragment A on Mutation { addPayee(input: {}) { ...R } } '
                                                  'fragment R on Payee { id name }'))

    def test_uncertain_payment_blocks_other_payments_until_resolved(self):
        os.environ[PAYMENT_FLAG] = '1'
        first, second = (prepare('mutation($id: Float!) { cancelUpcomingPayment(id: $id) }', {'id': n}) for n in (1, 2))
        first.pop('external_payment'), second.pop('external_payment')
        def timeout(_):
            raise TimeoutError
        with self.assertRaisesRegex(RuntimeError, 'uncertain'):
            self.submit(timeout, **first)
        with self.assertRaisesRegex(ValueError, 'earlier payment action'):
            self.submit(lambda _: self.fail('unexpected request'), **second)
        ok = lambda _: {'data': {'change': {'id': 'example'}}}
        self.assertEqual(self.submit(ok)['status'], 'submitted')
        resolve_receipt(self.state, first['sha256'], 'verified_not_applied', 'checked the schedule', True)
        self.assertEqual(self.submit(lambda _: {'data': {'cancelUpcomingPayment': True}}, **second)['status'], 'submitted')

    def test_payment_names_in_results_or_variables_are_allowed(self):
        for query in ('mutation { updateInvoicePaidStatus(id: 1) { id payments { id } } }',
                      'mutation { ...F } fragment F on Mutation { change { paymentStatus } }',
                      'mutation { change { ...R } } fragment R on Result { hasPaymentMethod }',
                      'mutation($payment: String) { change(note: $payment) { id } }'):
            with self.subTest(query=query):
                prepare(query)

    def test_timeout_keeps_receipt_and_blocks_retry(self):
        def request(_):
            raise TimeoutError('private response')
        with self.assertRaisesRegex(RuntimeError, 'outcome is uncertain') as error:
            self.submit(request)
        self.assertNotIn('private response', str(error.exception))
        self.assertEqual(receipts(self.state)['receipts'][0]['status'], 'applying')
        with self.assertRaisesRegex(ValueError, 'receipt already exists'):
            self.submit(lambda _: self.fail('unexpected retry'))

    def test_bad_confirmation_or_proposal_never_submits(self):
        request = lambda _: self.fail('unexpected request')
        for overrides in ({'confirm': False}, {'sha256': 'wrong'},
                          {'sha256': 'ü' * 64}, {'proposal': {'query': 'mutation { x }', 'variables': {}}}):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                self.submit(request, **overrides)
        self.assertEqual(receipts(self.state)['total'], 0)

    def test_rejects_non_mutations_and_invalid_variables(self):
        for query in ('query { x }', 'subscription { x }', 'mutation { x } query { y }', 'mutation {'):
            with self.subTest(query=query), self.assertRaises(ValueError):
                prepare(query)
        with self.assertRaises(ValueError):
            prepare('mutation { x }', {'bad': float('nan')})

    def test_graphql_errors_leave_uncertain_receipt(self):
        with self.assertRaisesRegex(RuntimeError, 'outcome is uncertain'):
            self.submit(lambda _: {'data': {'change': None}, 'errors': [{'message': 'failed'}]})
        self.assertEqual(receipts(self.state)['receipts'][0]['status'], 'applying')

    def test_empty_or_null_mutation_data_remains_uncertain_and_blocks_retry(self):
        for data in ({}, {'change': None}, {'first': True, 'second': None}):
            with self.subTest(data=data), tempfile.TemporaryDirectory() as directory:
                state = Path(directory)
                with self.assertRaisesRegex(RuntimeError, 'outcome is uncertain'):
                    submit(lambda _: {'data': data}, state, self.preview['proposal'], self.preview['sha256'], True)
                self.assertEqual(get_receipt(state, self.preview['sha256'])['receipt']['status'], 'applying')
                with self.assertRaisesRegex(ValueError, 'receipt already exists'):
                    submit(lambda _: self.fail('unexpected retry'), state,
                           self.preview['proposal'], self.preview['sha256'], True)

    def test_false_scalar_response_is_not_treated_as_missing(self):
        self.assertEqual(self.submit(lambda _: {'data': {'change': False}})['status'], 'submitted')

    def test_missing_unconditional_aliased_result_remains_uncertain(self):
        preview = prepare('mutation { first: change(id: "1") { id } second: change(id: "2") { id } }')
        with self.assertRaisesRegex(RuntimeError, 'outcome is uncertain'):
            submit(lambda _: {'data': {'first': {'id': '1'}}}, self.state,
                   preview['proposal'], preview['sha256'], True)
        self.assertEqual(get_receipt(self.state, preview['sha256'])['receipt']['status'], 'applying')
        with self.assertRaisesRegex(ValueError, 'receipt already exists'):
            submit(lambda _: self.fail('unexpected retry'), self.state,
                   preview['proposal'], preview['sha256'], True)

    def test_conditional_direct_field_may_be_omitted(self):
        preview = prepare('mutation M($skip: Boolean!) { first: change(id: "1") { id } '
                          'second: change(id: "2") @skip(if: $skip) { id } }', {'skip': True})
        result = submit(lambda _: {'data': {'first': {'id': '1'}}}, self.state,
                        preview['proposal'], preview['sha256'], True)
        self.assertEqual(result['status'], 'submitted')

    def test_fragment_fields_must_appear_in_response(self):
        preview = prepare('mutation { first: change(id: "1") { id } ...Fields } '
                          'fragment Fields on Mutation { ... on Mutation { ...Nested } } '
                          'fragment Nested on Mutation { second: change(id: "2") { id } }')
        with self.assertRaisesRegex(RuntimeError, 'outcome is uncertain'):
            submit(lambda _: {'data': {'first': {'id': '1'}}}, self.state,
                   preview['proposal'], preview['sha256'], True)
        self.assertEqual(get_receipt(self.state, preview['sha256'])['receipt']['status'], 'applying')

    def test_conditional_fragment_may_be_omitted(self):
        preview = prepare('mutation M($skip: Boolean!) { first: change(id: "1") { id } '
                          '...Fields @skip(if: $skip) } '
                          'fragment Fields on Mutation { second: change(id: "2") { id } }', {'skip': True})
        result = submit(lambda _: {'data': {'first': {'id': '1'}}}, self.state,
                        preview['proposal'], preview['sha256'], True)
        self.assertEqual(result['status'], 'submitted')

    def test_included_directive_fields_must_appear(self):
        cases = [
            ('mutation { first: x second: x @include(if: true) }', {}),
            ('mutation M($skip: Boolean! = false) { first: x ...F @skip(if: $skip) } '
             'fragment F on Mutation { second: x }', {}),
            ('mutation M($include: Boolean!) { first: x ... on Mutation @include(if: $include) '
             '{ second: x } }', {'include': True}),
            ('mutation M($skip: Boolean!) { first: x second: x @skip(if: $skip) }', {'skip': False}),
            ('mutation M($skip: Boolean!) { first: x second: x @skip(if: $skip) }', {}),
            ('mutation { first: x second: x @custom }', {}),
            ('mutation { first: x ...F @custom } fragment F on Mutation { second: x }', {}),
        ]
        for query, variables in cases:
            with self.subTest(query=query, variables=variables), tempfile.TemporaryDirectory() as directory:
                preview = prepare(query, variables)
                with self.assertRaisesRegex(RuntimeError, 'outcome is uncertain'):
                    submit(lambda _: {'data': {'first': True}}, Path(directory),
                           preview['proposal'], preview['sha256'], True)
                self.assertEqual(get_receipt(Path(directory), preview['sha256'])['receipt']['status'], 'applying')

    def test_excluded_directive_field_may_be_missing(self):
        preview = prepare('mutation M($include: Boolean! = false) { first: x '
                          'second: x @include(if: $include) third: x @custom @skip(if: true) }')
        result = submit(lambda _: {'data': {'first': True}}, self.state,
                        preview['proposal'], preview['sha256'], True)
        self.assertEqual(result['status'], 'submitted')

    def test_custom_directive_result_can_be_accepted_when_present(self):
        preview = prepare('mutation { first: x second: x @custom }')
        result = submit(lambda _: {'data': {'first': True, 'second': True}}, self.state,
                        preview['proposal'], preview['sha256'], True)
        self.assertEqual(result['status'], 'submitted')

    def test_partial_multi_field_mutation_can_be_recorded_without_replaying(self):
        preview = prepare('mutation { first: change(id: "1") { id } second: change(id: "2") { id } }')
        calls = []
        def partial(payload):
            calls.append(payload)
            return {'data': {'first': {'id': '1'}, 'second': None}, 'errors': [{'message': 'failed'}]}
        with self.assertRaisesRegex(RuntimeError, 'outcome is uncertain'):
            submit(partial, self.state, preview['proposal'], preview['sha256'], True)
        result = resolve_receipt(self.state, preview['sha256'], 'verified_partially_applied',
                                 'First field applied; second did not', True)
        self.assertEqual(result['receipt']['resolution']['outcome'], 'verified_partially_applied')
        self.assertEqual(receipts(self.state)['receipts'][0]['resolution']['outcome'], 'verified_partially_applied')
        self.assertEqual(len(calls), 1)
        with self.assertRaisesRegex(ValueError, 'receipt already exists'):
            submit(partial, self.state, preview['proposal'], preview['sha256'], True)
        self.assertEqual(len(calls), 1)

    def test_separately_approved_repeat_uses_new_intent_not_sent_to_baselane(self):
        calls = []
        request = lambda payload: (calls.append(payload), {'data': {'change': True}})[1]
        self.submit(request)
        repeated = prepare(self.preview['proposal']['query'], self.preview['proposal']['variables'], 'separate_action_2')
        self.assertNotEqual(repeated['sha256'], self.preview['sha256'])
        self.submit(request, proposal=repeated['proposal'], sha256=repeated['sha256'])
        self.assertEqual(calls, [self.preview['proposal'], self.preview['proposal']])
        self.assertEqual(receipts(self.state)['total'], 2)
        with self.assertRaisesRegex(ValueError, 'receipt already exists'):
            self.submit(request, proposal=repeated['proposal'], sha256=repeated['sha256'])

    def test_new_intent_cannot_bypass_uncertain_identical_request(self):
        with self.assertRaises(RuntimeError):
            self.submit(lambda _: (_ for _ in ()).throw(TimeoutError()))
        repeated = prepare(self.preview['proposal']['query'], self.preview['proposal']['variables'], 'new_action')
        with self.assertRaisesRegex(ValueError, 'unresolved receipt'):
            self.submit(lambda _: self.fail('unexpected request'), proposal=repeated['proposal'], sha256=repeated['sha256'])
        for invalid in ('', 'contains spaces', 'a' * 129, 1):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                prepare('mutation { x }', intent_id=invalid)

    def test_damaged_receipts_block_other_submissions(self):
        repeated = prepare(self.preview['proposal']['query'], self.preview['proposal']['variables'], 'new_action')
        for column, value in (('status', 'unknown'), ('proposal', '{}'),
                              ('proposal', '{broken'), ('digest', '0' * 64)):
            with self.subTest(column=column, value=value), tempfile.TemporaryDirectory() as directory:
                state = Path(directory)
                with self.assertRaises(RuntimeError):
                    submit(lambda _: (_ for _ in ()).throw(TimeoutError()), state, **{
                        'proposal': self.preview['proposal'], 'sha256': self.preview['sha256'], 'confirm': True})
                with closing(sqlite3.connect(state / 'graphql-mutations.sqlite3')) as db:
                    with db:
                        db.execute(f'UPDATE receipts SET {column} = ?', (value,))
                with self.assertRaisesRegex(ValueError, 'receipt.*(unknown|invalid)'):
                    submit(lambda _: self.fail('unexpected request'), state, repeated['proposal'],
                           repeated['sha256'], True)

    def test_query_formatting_cannot_bypass_uncertain_request(self):
        with self.assertRaises(RuntimeError):
            self.submit(lambda _: (_ for _ in ()).throw(TimeoutError()))
        reformatted = prepare('''# Same operation, reformatted
            mutation Change ($id: ID!) {
              change (id: $id) { id } # comment
            }''', {'id': 'example'}, 'different_intent')
        with self.assertRaisesRegex(ValueError, 'unresolved receipt'):
            self.submit(lambda _: self.fail('unexpected retry'), proposal=reformatted['proposal'],
                        sha256=reformatted['sha256'])
        self.assertEqual(receipts(self.state)['total'], 1)
        resolve_receipt(self.state, self.preview['sha256'], 'verified_not_applied', 'Checked source', True)
        calls = []
        self.submit(lambda payload: (calls.append(payload), {'data': {'change': {'id': 'example'}}})[1],
                    proposal=reformatted['proposal'], sha256=reformatted['sha256'])
        self.assertEqual(calls[0]['query'], reformatted['proposal']['query'])

    def test_exact_lookup_recovers_uncertain_proposal(self):
        digest = self.preview['sha256']
        self.assertIsNone(get_receipt(self.state, digest)['receipt'])
        with self.assertRaises(RuntimeError):
            self.submit(lambda _: (_ for _ in ()).throw(TimeoutError()))
        expected = {'sha256': digest, 'receipt': {'proposal': self.preview['proposal'], 'status': 'applying'}}
        self.assertEqual(get_receipt(self.state, digest), expected)
        with patch('baselane_mcp.server._local_state', return_value=self.state):
            self.assertEqual(get_graphql_mutation_receipt(digest), expected)
        for invalid in ('invalid', 'ü' * 64, 'A' * 64, None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                get_receipt(self.state, invalid)

    def test_resolve_uncertain_receipt_preserves_evidence_and_unblocks_new_intent(self):
        with self.assertRaises(RuntimeError):
            self.submit(lambda _: (_ for _ in ()).throw(TimeoutError()))
        digest = self.preview['sha256']
        for outcome, evidence, confirm in [('verified_not_applied', 'checked', False),
                                           ('unknown', 'checked', True), ('verified_applied', ' ', True)]:
            with self.assertRaises(ValueError):
                resolve_receipt(self.state, digest, outcome, evidence, confirm)
        result = resolve_receipt(self.state, digest, 'verified_not_applied', 'Checked the source record', True)
        self.assertEqual(result['receipt']['status'], 'applying')
        self.assertEqual(result['receipt']['resolution']['evidence'], 'Checked the source record')
        self.assertEqual(receipts(self.state)['receipts'][0]['resolution'], result['receipt']['resolution'])
        with self.assertRaisesRegex(ValueError, 'already has a resolution'):
            resolve_receipt(self.state, digest, 'verified_applied', 'different conclusion', True)
        with self.assertRaisesRegex(ValueError, 'receipt already exists'):
            self.submit(lambda _: self.fail('unexpected request'))
        repeated = prepare(self.preview['proposal']['query'], self.preview['proposal']['variables'], 'new_action')
        self.assertEqual(self.submit(lambda _: {'data': {'change': True}}, proposal=repeated['proposal'],
                                     sha256=repeated['sha256'])['status'], 'submitted')
        with self.assertRaisesRegex(ValueError, 'uncertain applying'):
            resolve_receipt(self.state, repeated['sha256'], 'verified_applied', 'checked', True)


if __name__ == '__main__':
    unittest.main()
