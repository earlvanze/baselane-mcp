"""Exercise the installed server through the real MCP stdio protocol."""
import sys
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
                             'list_live_rent_invoices', 'list_live_tax_forms', 'list_transfer_accounts', 'get_live_lease_agreement', 'list_live_lease_agreement_documents', 'inspect_browser_frames', 'inspect_browser_frame_controls', 'inspect_browser_frame_text', 'prepare_browser_frame_click'):
                    with self.subTest(tool=name):
                        self.assertTrue(catalog[name].annotations.readOnlyHint)
                        self.assertTrue(catalog[name].annotations.openWorldHint)
                self.assertIsNone(catalog['apply_live_graphql_mutation'].annotations)
                self.assertIsNone(catalog['submit_cash_transfer'].annotations)
                self.assertTrue({'review_ledger', 'list_live_transactions', 'prepare_cash_transfer',
                                 'prepare_monthly_accrual_entries',
                                 'inspect_saved_transaction_snapshot', 'prepare_saved_profit_loss',
                                 'export_saved_transaction_snapshot_csv', 'prepare_live_transaction_review_status',
                                 'apply_live_transaction_review_status', 'review_unit_leases',
                                 'review_live_unit_leases'} <= names)
                result = await session.call_tool('review_ledger', {'rows': []})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent['rows_reviewed'], 0)
                result = await session.call_tool('review_unit_leases', {'leases': [
                    {'id': 'example', 'propertyUnitId': 'unit', 'state': 'ACTIVE'}], 'unit_id': 'unit'})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent['matched'], 1)
                result = await session.call_tool('apply_live_transaction_review_status',
                                                 {'proposal': {}, 'sha256': 'x', 'confirm': False})
                self.assertTrue(result.isError)
                self.assertIn('explicit confirmation', result.content[0].text)


if __name__ == '__main__':
    unittest.main()
