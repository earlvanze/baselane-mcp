import unittest
from unittest.mock import patch

from baselane_mcp.accounts import list_bank_balances
from baselane_mcp.retag import RetagError
from baselane_mcp.server import list_live_bank_balances


def account(**changes):
    row = {'id': '1', 'accountName': 'Operating', 'nickName': None,
           'accountNumber': '12-345-6789', 'institutionName': 'Example Bank',
           'currentBalance': '120.25', 'availableBalance': None, 'subAccounts': []}
    row.update(changes)
    return row


class BankBalanceTests(unittest.TestCase):
    def test_read_only_request_masks_numbers_and_preserves_null(self):
        calls = []
        def request(payload):
            calls.append(payload)
            return {'data': {'bankAccounts': [account(), account(id=2, accountNumber='XX-0034',
                                                                 currentBalance=-3.5, availableBalance='0')]}}
        result = list_bank_balances(request)
        self.assertEqual(calls[0]['operationName'], 'BankBalances')
        self.assertTrue(calls[0]['query'].startswith('query '))
        self.assertEqual(result['accounts'][0]['account_number_last4'], '6789')
        self.assertNotIn('12-345-6789', str(result))
        self.assertIsNone(result['accounts'][0]['available_balance'])
        self.assertEqual(result['accounts'][1]['current_balance'], '-3.5')
        self.assertEqual(result['accounts'][1]['account_number_last4'], '0034')

    def test_parent_relationships_include_and_deduplicate_nested_accounts(self):
        nested = account(id='2', accountNumber='0002')
        parent = account(id='1', subAccounts=[nested])
        result = list_bank_balances(lambda _: {'data': {'bankAccounts': [parent, nested]}})
        self.assertEqual(len(result['accounts']), 2)
        self.assertIsNone(result['accounts'][0]['parent_account_id'])
        self.assertEqual(result['accounts'][1]['parent_account_id'], '1')
        nested_only = list_bank_balances(lambda _: {'data': {'bankAccounts': [parent]}})
        self.assertEqual(nested_only['accounts'][1]['parent_account_id'], '1')

    def test_rejects_inconsistent_or_invalid_hierarchy(self):
        child = account(id='2')
        inconsistent = account(id='2', currentBalance='1')
        scenarios = [
            [account(subAccounts=[child]), inconsistent],
            [account(subAccounts=[account()])],
            [account(id='1', subAccounts=[child]), account(id='3', subAccounts=[child])],
            [account(id='1', subAccounts=[child]), account(id='2', subAccounts=[account(id='1')])],
            [account(subAccounts=None)],
        ]
        for rows in scenarios:
            with self.subTest(rows=rows), self.assertRaises(RetagError):
                list_bank_balances(lambda _: {'data': {'bankAccounts': rows}})

    def test_invalid_and_incomplete_responses_are_not_silently_reported(self):
        for rows in ([account(), account()], [account(currentBalance='NaN')],
                     [account(availableBalance=True)], [{'id': '1'}]):
            with self.subTest(rows=rows), self.assertRaises(RetagError):
                list_bank_balances(lambda _: {'data': {'bankAccounts': rows}})
        with self.assertRaises(RetagError):
            list_bank_balances(lambda _: {'errors': [{'message': 'failed'}], 'data': {'bankAccounts': []}})

    def test_mcp_tool_uses_configured_connector(self):
        with patch('baselane_mcp.server.Connector.from_environment') as connector:
            connector.return_value._request.return_value = {'data': {'bankAccounts': []}}
            self.assertEqual(list_live_bank_balances()['accounts'], [])
            connector.return_value._request.assert_called_once()


if __name__ == '__main__':
    unittest.main()
