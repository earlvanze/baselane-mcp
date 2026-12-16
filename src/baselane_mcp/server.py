"""Baselane MCP server: fail closed until a verified connector is configured."""
from typing import Any
import os

from mcp.server.fastmcp import FastMCP

from baselane_mcp.connector import Connector
from baselane_mcp.operations import balance_rollforward as _rollforward, transfer_candidates as _transfers, preview_retag as _retag, transactions_query as _query
from baselane_mcp.workflows import plan_monthly_accruals as _plan, review_ledger as _review

mcp = FastMCP('baselane', instructions=(
    'Live property retags require an exact preview and explicit user approval; transfers are not implemented.'
))


@mcp.tool()
def get_auth_status() -> dict[str, Any]:
    """Report connector availability without accessing or exposing credentials."""
    return {'status': 'configured' if os.environ.get('BASELANE_HEADERS_FILE') and os.environ.get('BASELANE_STATE_DIR') else 'unconfigured', 'note': 'Configuration presence only; live authentication has not been checked.'}


@mcp.tool()
def review_ledger(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Review caller-supplied ledger rows for missing tags, IDs and invalid amounts."""
    return _review(rows)


@mcp.tool()
def preview_monthly_accruals(config: dict[str, Any], rows: list[dict[str, Any]], month: str) -> dict[str, Any]:
    """Preview recurring accounting accruals against supplied ledger rows; no writes."""
    return _plan(config, rows, month)


@mcp.tool()
def estimate_bank_balance(snapshot_date: str, snapshot_balance: str, cutoff: str, movements: list[dict[str, Any]], complete: bool) -> dict[str, Any]:
    """Estimate a cutoff balance from an end-of-day snapshot and supplied movements."""
    return _rollforward(snapshot_date, snapshot_balance, cutoff, movements, complete)


@mcp.tool()
def find_transfer_candidates(rows: list[dict[str, Any]], max_lag_days: int = 5) -> dict[str, Any]:
    """Find possible opposite-account transfer legs; independent verification is required."""
    return _transfers(rows, max_lag_days)


@mcp.tool()
def preview_property_retag(row: dict[str, Any], new_property_id: str, evidence: str) -> dict[str, Any]:
    """Prepare an evidence-bound property retag proposal; does not modify Baselane."""
    return _retag(row, new_property_id, evidence)


@mcp.tool()
def build_transactions_query(page: int, page_size: int = 500) -> dict[str, Any]:
    """Build a fixed read-only Baselane GraphQL request without executing it."""
    return _query(page, page_size)


@mcp.tool()
def prepare_live_property_retag(transaction_id: str, new_property_id: str, evidence: str) -> dict[str, Any]:
    """Read a live transaction and prepare a property retag for explicit approval."""
    return Connector.from_environment().preview(transaction_id, new_property_id, evidence)


@mcp.tool()
def apply_live_property_retag(proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    """Apply a specifically approved live retag preview and verify its readback."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact proposal is required')
    return Connector.from_environment().apply(proposal, sha256)


def main() -> None:
    mcp.run()


if __name__ == '__main__':
    main()
