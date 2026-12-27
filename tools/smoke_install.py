"""Exercise installed entry points outside the repository, without live data."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def executable(name):
    suffix = '.exe' if os.name == 'nt' else ''
    return str(Path(sysconfig.get_path('scripts')) / (name + suffix))


async def check_server(directory, env):
    params = StdioServerParameters(command=executable('baselane-mcp'), args=[], cwd=directory, env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool('review_ledger', {'rows': []})
            if result.is_error or result.structured_content['rows_reviewed'] != 0:
                raise RuntimeError('installed MCP server failed offline review')


def main():
    repository = Path(__file__).resolve().parent.parent
    env = os.environ.copy()
    env.pop('PYTHONPATH', None)
    with tempfile.TemporaryDirectory() as directory:
        command = [sys.executable, '-c', 'import baselane_mcp; print(baselane_mcp.__file__)']
        location = Path(subprocess.check_output(command, cwd=directory, env=env, text=True).strip()).resolve()
        if location.is_relative_to(repository):
            raise RuntimeError('smoke test requires a non-editable installation outside the checkout')
        for name in ('baselane-workflows', 'baselane-session-setup'):
            subprocess.run([executable(name), '--help'], cwd=directory, env=env, check=True, capture_output=True)
        ledger = Path(directory) / 'ledger.csv'
        ledger.write_text('BaselaneId,Property,Category,Amount\n', encoding='utf-8')
        output = subprocess.check_output([executable('baselane-workflows'), 'review-ledger', '--ledger', str(ledger)],
                                         cwd=directory, env=env, text=True)
        if json.loads(output)['rows_reviewed'] != 0:
            raise RuntimeError('installed workflow command failed offline review')
        asyncio.run(check_server(directory, env))
    print('installed entry points: OK')


if __name__ == '__main__':
    main()
