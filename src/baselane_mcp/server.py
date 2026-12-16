"""Baselane MCP server: fail closed until a verified connector is configured."""
from typing import Any

from mcp.server.fastmcp import FastMCP

from baselane_mcp.workflows import plan_monthly_accruals as _plan, review_ledger as _review

mcp = FastMCP('baselane', instructions=(
    'Offline review and planning only. No live Baselane connector is configured.'
))


@mcp.tool()
def get_auth_status() -> dict[str, Any]:
    """Report connector availability without accessing or exposing credentials."""
    return {'status': 'unavailable', 'reason': 'No verified Baselane connector is configured.'}


@mcp.tool()
def review_ledger(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Review caller-supplied ledger rows for missing tags, IDs and invalid amounts."""
    return _review(rows)


@mcp.tool()
def preview_monthly_accruals(config: dict[str, Any], rows: list[dict[str, Any]], month: str) -> dict[str, Any]:
    """Preview recurring accounting accruals against supplied ledger rows; no writes."""
    return _plan(config, rows, month)


def main() -> None:
    mcp.run()


if __name__ == '__main__':
    main()
