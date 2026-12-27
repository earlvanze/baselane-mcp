import threading
import time
import unittest

import anyio
from mcp.server.mcpserver.exceptions import ToolError

from baselane_mcp import server
from baselane_mcp.serial_server import SerialServer


class SerialServerTests(unittest.IsolatedAsyncioTestCase):
    def test_the_baselane_server_uses_it(self):
        self.assertIsInstance(server.mcp, SerialServer)

    async def test_calls_never_overlap(self):
        app, running, most = SerialServer('example'), [], []

        @app.tool()
        def work(number: int) -> int:
            running.append(number)
            most.append(len(running))
            time.sleep(0.02)
            running.remove(number)
            return number

        async with anyio.create_task_group() as group:
            for number in range(5):
                group.start_soon(app.call_tool, 'work', {'number': number})
        self.assertEqual(most, [1] * 5)
        self.assertEqual(work(7), 7)  # the module-level function is still the plain one

    async def test_a_call_cancelled_while_waiting_never_starts(self):
        app, started, release, calls = SerialServer('example'), threading.Event(), threading.Event(), []

        @app.tool()
        def work(name: str) -> str:
            calls.append(name)
            started.set()
            release.wait(5)
            return name

        async with anyio.create_task_group() as group:
            group.start_soon(app.call_tool, 'work', {'name': 'first'})
            while not started.is_set():
                await anyio.sleep(0.001)
            with anyio.move_on_after(0.02):
                await app.call_tool('work', {'name': 'cancelled'})
            release.set()
        self.assertEqual(calls, ['first'])

    async def test_refusal_reason_reaches_the_client(self):
        app = SerialServer('example')

        @app.tool()
        def refuse() -> str:
            raise RuntimeError('reconcile before retrying')

        for _ in range(2):  # a failure must also release the turn
            with self.assertRaisesRegex(ToolError, 'reconcile before retrying'):
                await app.call_tool('refuse', {})

    def test_async_tools_are_rejected(self):
        async def work() -> str:
            return ''
        with self.assertRaises(TypeError):
            SerialServer('example').add_tool(work)


if __name__ == '__main__':
    unittest.main()
