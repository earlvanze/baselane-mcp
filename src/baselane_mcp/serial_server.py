"""An MCP server that runs one tool at a time and reports why a tool refused.

MCP 2 runs synchronous tools in worker threads, so two calls can overlap, and it replaces the text of ordinary
exceptions with a generic message. Tools here prepare and submit ledger edits and transfers: overlapping calls could
interleave, and a hidden refusal such as "reconcile before retrying" could lead a client to retry.
"""
import functools
import inspect

import anyio
import anyio.to_thread
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError


class SerialServer(MCPServer):
    def __init__(self, *args, **kwargs):
        self._turn = anyio.Lock()
        super().__init__(*args, **kwargs)

    def add_tool(self, fn, *args, **kwargs):
        if inspect.iscoroutinefunction(fn):
            raise TypeError('tools must be synchronous functions')

        @functools.wraps(fn)
        async def run_alone(*call_args, **call_kwargs):
            # A call cancelled while waiting for its turn never starts.
            async with self._turn:
                try:
                    return await anyio.to_thread.run_sync(functools.partial(fn, *call_args, **call_kwargs))
                except (ToolError, MCPError):
                    raise
                except Exception as exc:
                    raise ToolError(str(exc)) from exc

        super().add_tool(run_alone, *args, **kwargs)
