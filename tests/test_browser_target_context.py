import concurrent.futures
import threading
import unittest
from unittest.mock import patch

from baselane_mcp import server
from baselane_mcp.browser_controls import _configured_target_id, browser_target


class BrowserTargetContextTests(unittest.TestCase):
    def test_per_call_selection_precedes_environment_and_restores_it(self):
        with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID': 'default-tab'}):
            with patch('baselane_mcp.server._inspect_browser_controls', side_effect=lambda *args: _configured_target_id()):
                self.assertEqual(server.inspect_browser_controls(target_id='other-tab'), 'other-tab')
                self.assertEqual(server.inspect_browser_controls(), 'default-tab')
                with self.assertRaises(ValueError):
                    server.inspect_browser_controls(target_id='../invalid')
                self.assertEqual(_configured_target_id(), 'default-tab')

    def test_concurrent_calls_do_not_share_target(self):
        barrier = threading.Barrier(2)
        def read_target(tab):
            with browser_target(tab):
                barrier.wait(timeout=3)
                return _configured_target_id()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(read_target, 'first')
            second = pool.submit(read_target, 'second')
            self.assertEqual((first.result(), second.result()), ('first', 'second'))

    def test_apply_and_session_receive_the_selected_target(self):
        with patch('baselane_mcp.server._browser_session', side_effect=lambda **kwargs: _configured_target_id()), \
             patch('baselane_mcp.server._local_state', return_value='state'), \
             patch('baselane_mcp.server._apply_browser_click', side_effect=lambda *args: _configured_target_id()):
            self.assertEqual(server.check_browser_session(target_id='session-tab'), 'session-tab')
            self.assertEqual(server.apply_browser_click({}, 'digest', target_id='action-tab'), 'action-tab')


class BrowserTargetMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_mcp_schema_and_call_expose_target(self):
        tools = await server.mcp.list_tools()
        control_tool = next(tool for tool in tools if tool.name == 'inspect_browser_controls')
        self.assertIn('target_id', control_tool.input_schema['properties'])
        with patch('baselane_mcp.server._inspect_browser_controls', side_effect=lambda *args: {'selected': _configured_target_id()}):
            result = await server.mcp.call_tool('inspect_browser_controls', {'target_id': 'listed-tab'})
        self.assertEqual(result.structured_content, {'selected': 'listed-tab'})
