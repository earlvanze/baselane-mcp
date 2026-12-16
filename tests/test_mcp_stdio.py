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
                self.assertTrue({'review_ledger', 'list_live_transactions', 'prepare_cash_transfer',
                                 'inspect_saved_transaction_snapshot', 'prepare_saved_profit_loss',
                                 'export_saved_transaction_snapshot_csv'} <= names)
                result = await session.call_tool('review_ledger', {'rows': []})
                self.assertFalse(result.isError)
                self.assertEqual(result.structuredContent['rows_reviewed'], 0)


if __name__ == '__main__':
    unittest.main()
