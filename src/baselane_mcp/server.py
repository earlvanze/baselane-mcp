"""Baselane MCP server: fail closed until a verified connector is configured."""
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP('baselane', instructions=(
    'No live Baselane connector is configured. Financial operations are disabled.'
))


@mcp.tool()
def get_auth_status() -> dict[str, Any]:
    """Report connector availability without accessing or exposing credentials."""
    return {'status': 'unavailable', 'reason': 'No verified Baselane connector is configured.'}


def main() -> None:
    mcp.run()


if __name__ == '__main__':
    main()
