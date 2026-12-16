import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.graphql_mutation import prepare, receipts, submit


class GraphqlMutationTests(unittest.TestCase):
    def setUp(self):
        private_acl = patch('baselane_mcp.connector.windows_private', return_value=True)
        private_acl.start()
        self.addCleanup(private_acl.stop)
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


if __name__ == '__main__':
    unittest.main()
