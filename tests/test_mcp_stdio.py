"""Exercise the installed server through the real MCP stdio protocol."""
import sys
import os
import subprocess
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_client_can_discover_and_call_offline_tool(self):
        params = StdioServerParameters(command=sys.executable, args=['-m', 'baselane_mcp.server'])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                names = {tool.name for tool in tools.tools}
                catalog = {tool.name: tool for tool in tools.tools}
                for name in ('run_live_graphql_query', 'list_live_transactions', 'list_live_cards',
                             'list_live_rent_invoices', 'list_live_tax_forms', 'list_live_statements', 'review_live_statement_months', 'list_transfer_accounts', 'list_scheduled_payments',
                             'review_live_unit_leases', 'review_live_lease_expirations', 'review_live_rent_invoice_aging',
                             'review_live_rent_payment_dates', 'review_live_rent_due_dates', 'get_live_lease_agreement', 'list_live_lease_agreement_documents', 'inspect_browser_frames', 'inspect_browser_frame_controls', 'inspect_browser_frame_text', 'inspect_browser_frame_table', 'prepare_browser_frame_click'):
                    with self.subTest(tool=name):
                        self.assertTrue(catalog[name].annotations.read_only_hint)
                        self.assertTrue(catalog[name].annotations.open_world_hint)
                self.assertIsNone(catalog['apply_live_graphql_mutation'].annotations)
                self.assertIsNone(catalog['submit_cash_transfer'].annotations)
                self.assertTrue({'review_ledger', 'list_live_transactions', 'prepare_cash_transfer',
                                 'prepare_monthly_accrual_entries',
                                 'inspect_saved_transaction_snapshot', 'inspect_saved_lease_snapshot', 'prepare_saved_profit_loss',
                                 'export_saved_transaction_snapshot_csv', 'prepare_live_transaction_review_status',
                                 'apply_live_transaction_review_status', 'review_unit_leases',
                                 'review_live_unit_leases'} <= names)
                result = await session.call_tool('review_ledger', {'rows': []})
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content['rows_reviewed'], 0)
                result = await session.call_tool('review_unit_leases', {'leases': [
                    {'id': 'example', 'propertyUnitId': 'unit', 'state': 'ACTIVE'}], 'unit_id': 'unit'})
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content['matched'], 1)
                result = await session.call_tool('prepare_tenant_profile_update', {
                    'tenant_profile_id': '42', 'first_name': 'Alex', 'last_name': 'Example',
                    'phone_number': None, 'email': 'alex@example.test'})
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content['proposal']['variables']['id'], '42')
                self.assertIsNone(result.structured_content['proposal']['variables']['phoneNumber'])
                result = await session.call_tool('prepare_tenant_profile_update', {'tenant_profile_id': '42'})
                self.assertTrue(result.is_error)
                result = await session.call_tool('prepare_invoice_paid_status', {
                    'invoice_id': 'invoice-1', 'marked_paid': True,
                    'payment_completed_date': '2026-01-02', 'offline_deposit_date': None})
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content['proposal']['variables']['invoiceMarkedPaid'], True)
                result = await session.call_tool('prepare_invoice_paid_status', {'invoice_id': 'invoice-1', 'marked_paid': True})
                self.assertTrue(result.is_error)
                result = await session.call_tool('apply_live_transaction_review_status',
                                                 {'proposal': {}, 'sha256': 'x', 'confirm': False})
                self.assertTrue(result.is_error)
                self.assertIn('explicit confirmation', result.content[0].text)

    async def test_invalid_allowlist_rejects_startup(self):
        for value in ('', 'get_auth_status,', 'get_auth_status,get_auth_status', 'unknown_tool'):
            with self.subTest(value=value):
                env = dict(os.environ, BASELANE_TOOL_ALLOWLIST=value)
                process = subprocess.run([sys.executable, '-m', 'baselane_mcp.server'], env=env,
                                         stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
                self.assertNotEqual(process.returncode, 0)
                self.assertIn(b'BASELANE_TOOL_ALLOWLIST', process.stderr)

    async def test_allowlist_limits_discovery_and_invocation(self):
        env = dict(os.environ, BASELANE_TOOL_ALLOWLIST='get_auth_status, review_ledger')
        params = StdioServerParameters(command=sys.executable, args=['-m', 'baselane_mcp.server'], env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                self.assertEqual({tool.name for tool in (await session.list_tools()).tools},
                                 {'get_auth_status', 'review_ledger'})
                result = await session.call_tool('review_ledger', {'rows': []})
                self.assertFalse(result.is_error)
                result = await session.call_tool('review_unit_leases', {'leases': [], 'unit_id': 'unit'})
                self.assertTrue(result.is_error)

    async def test_transfer_eligibility_through_stdio_with_synthetic_accounts(self):
        # The child server gets a synthetic connector; no session or money is used.
        script = """
from baselane_mcp import server
class FakeConnector:
    def _request(self, request):
        if request.get('operationName') != 'BankAccountsActive':
            raise AssertionError('unexpected network operation')
        return {'data': {'bankAccounts': [
            {'id': '1', 'transferAccountId': 101, 'isExternal': False,
             'isBankConnected': True, 'availableBalance': '20.00'},
            {'id': '2', 'transferAccountId': 102, 'isExternal': False,
             'isBankConnected': True, 'availableBalance': '0.00'}]}}
server.Connector.from_environment = lambda: FakeConnector()
server.main()
"""
        params = StdioServerParameters(command=sys.executable, args=['-c', script])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                tool = tools['check_cash_transfer_eligibility']
                self.assertTrue(tool.annotations.read_only_hint)
                self.assertTrue(tool.annotations.open_world_hint)
                args = {'from_transfer_account_id': 101, 'to_transfer_account_id': 102,
                        'amount': '10.00', 'bookkeeping_note': 'Example',
                        'property_id': 103, 'tag_id': 104, 'transfer_date': '2099-01-01',
                        'same_day': False}
                result = await session.call_tool('check_cash_transfer_eligibility', args)
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content['eligibility']['available_balance'], '20.00')
                self.assertTrue(result.structured_content['plan']['confirmation_token'].startswith('BASELANE-TRANSFER-'))
                args['amount'] = '30.00'
                result = await session.call_tool('check_cash_transfer_eligibility', args)
                self.assertTrue(result.is_error)
                self.assertIn('insufficient available balance', result.content[0].text)

    async def test_table_reader_arguments_and_target_through_stdio(self):
        script = """
from baselane_mcp import server, browser_controls
def fake_table(table_index, offset, limit, include_aria_hidden):
    return {'table_index': table_index, 'offset': offset, 'limit': limit,
            'include_aria_hidden': include_aria_hidden,
            'selected_target': browser_controls._configured_target_id()}
server._inspect_browser_table = fake_table
server.main()
"""
        params = StdioServerParameters(command=sys.executable, args=['-c', script])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tool = next(t for t in (await session.list_tools()).tools if t.name == 'inspect_browser_table')
                self.assertTrue(tool.annotations.read_only_hint)
                self.assertTrue(tool.annotations.open_world_hint)
                result = await session.call_tool('inspect_browser_table', {
                    'table_index': 2, 'offset': 3, 'limit': 4, 'target_id': 'example-tab',
                    'include_aria_hidden': True})
                self.assertFalse(result.is_error)
                self.assertEqual(result.structured_content, {'table_index': 2, 'offset': 3, 'limit': 4,
                    'include_aria_hidden': True, 'selected_target': 'example-tab'})
                result = await session.call_tool('inspect_browser_table', {})
                self.assertFalse(result.is_error)
                self.assertFalse(result.structured_content['include_aria_hidden'])
                self.assertIsNone(result.structured_content['selected_target'])


if __name__ == '__main__':
    unittest.main()
