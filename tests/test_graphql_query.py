import unittest
from unittest.mock import patch

from baselane_mcp.graphql_query import run_query
from baselane_mcp.server import run_live_graphql_query


class GraphQLQueryTests(unittest.TestCase):
    def test_query_and_fragments_are_forwarded_with_variables(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'example': {'value': 1}}}
        query = 'query Example($id: ID!) { example(id: $id) { ...Fields } } fragment Fields on Example { value }'
        self.assertEqual(run_query(request, query, {'id': '123'})['data']['example']['value'], 1)
        self.assertEqual(calls[0], {'query': query, 'variables': {'id': '123'}, 'operationName': 'Example'})
        anonymous = []
        run_query(lambda payload: (anonymous.append(payload), {'data': {}})[1], '{ example }')
        self.assertNotIn('operationName', anonymous[0])

    def test_rejects_mutations_subscriptions_mixed_and_invalid_documents(self):
        def unexpected(_):
            self.fail('invalid document must not be sent')
        for query in ('mutation M { updateThing }', 'subscription S { updates }',
                      'query Q { x } mutation M { updateThing }',
                      'query Q { x } query R { y }', 'query {', 'type Thing { id: ID }'):
            with self.subTest(query=query), self.assertRaises(ValueError):
                run_query(unexpected, query)
        for variables in ([], {'value': float('nan')}, {'value': object()}):
            with self.subTest(variables=variables), self.assertRaises(ValueError):
                run_query(unexpected, '{ example }', variables)

    def test_rejects_incomplete_or_error_responses(self):
        for response in ({}, {'errors': [{'message': 'failed'}], 'data': {}}, {'data': None}):
            with self.subTest(response=response), self.assertRaises(ValueError):
                run_query(lambda _: response, '{ example }')

    def test_mcp_tool_uses_connector(self):
        with patch('baselane_mcp.server.Connector.from_environment') as factory:
            factory.return_value._request.return_value = {'data': {'example': True}}
            self.assertTrue(run_live_graphql_query('{ example }')['data']['example'])


if __name__ == '__main__':
    unittest.main()
