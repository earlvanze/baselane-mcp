"""Baselane MCP server: fail closed until a verified connector is configured."""
from typing import Any
import os
from pathlib import Path

from mcp.server.mcpserver import Image
from mcp.types import ToolAnnotations

from baselane_mcp.serial_server import SerialServer
from baselane_mcp.connector import Connector, _state_directory
from baselane_mcp.accounts import list_bank_balances as _list_bank_balances
from baselane_mcp.graphql_query import run_query as _run_graphql_query
from baselane_mcp.graphql_mutation import prepare as _prepare_graphql_mutation, submit as _submit_graphql_mutation, receipts as _graphql_mutation_receipts, get_receipt as _get_graphql_mutation_receipt, resolve_receipt as _resolve_graphql_mutation_receipt
from baselane_mcp.browser_session import check_browser_session as _browser_session, verify_connector_authentication as _verify_connector
from baselane_mcp.browser_controls import inspect_browser_controls as _inspect_browser_controls, list_browser_tabs as _list_browser_tabs, browser_target as _browser_target_context
from baselane_mcp.browser_field_value import inspect_browser_field_value as _inspect_browser_field_value
from baselane_mcp.browser_link import inspect_browser_link_path as _inspect_browser_link_path
from baselane_mcp.browser_form_state import inspect_browser_form_state as _inspect_browser_form_state
from baselane_mcp.browser_validation import inspect as _inspect_browser_validation
from baselane_mcp.browser_frames import inspect as _inspect_browser_frames
from baselane_mcp.browser_frame_controls import inspect as _inspect_browser_frame_controls
from baselane_mcp.browser_frame_text import inspect as _inspect_browser_frame_text
from baselane_mcp.browser_frame_tables import inspect as _inspect_browser_frame_table
from baselane_mcp.browser_frame_field import inspect as _inspect_browser_frame_field
from baselane_mcp.browser_frame_options import inspect as _inspect_browser_frame_options
from baselane_mcp.browser_frame_state import inspect as _inspect_browser_frame_state
from baselane_mcp.browser_frame_validation import inspect as _inspect_browser_frame_validation
from baselane_mcp.browser_frame_click import prepare as _prepare_frame_click, apply as _apply_frame_click
from baselane_mcp.browser_frame_upload import inspect as _inspect_frame_uploads, prepare as _prepare_frame_upload, apply as _apply_frame_upload
from baselane_mcp.browser_frame_entry import prepare as _prepare_frame_field, apply as _apply_frame_field
from baselane_mcp.browser_options import inspect as _inspect_browser_options
from baselane_mcp.browser_text import inspect_browser_text as _inspect_browser_text
from baselane_mcp.browser_tables import inspect_browser_table as _inspect_browser_table
from baselane_mcp.browser_screenshot import capture_viewport as _capture_browser_viewport
from baselane_mcp.browser_scroll import scroll as _scroll_browser_viewport
from baselane_mcp.browser_frame_scroll import scroll as _scroll_browser_frame
from baselane_mcp.browser_keyboard import prepare as _prepare_browser_key, apply as _apply_browser_key, receipt as _browser_key_receipt, receipts as _browser_key_receipts, resolve_receipt as _resolve_browser_key_receipt
from baselane_mcp.browser_frame_keyboard import prepare as _prepare_frame_key, apply as _apply_frame_key
from baselane_mcp.browser_navigation import navigate_browser_section as _navigate_browser_section, navigate_browser_path as _navigate_browser_path
from baselane_mcp.browser_history import inspect_history as _inspect_browser_history, navigate_history as _navigate_browser_history
from baselane_mcp.browser_click import prepare as _prepare_browser_click, apply as _apply_browser_click, receipt as _browser_click_receipt, receipts as _browser_click_receipts, resolve_receipt as _resolve_browser_click_receipt
from baselane_mcp.browser_point import prepare as _prepare_browser_point, apply as _apply_browser_point
from baselane_mcp.browser_form_entry import prepare as _prepare_browser_field, apply as _apply_browser_field, receipt as _browser_field_receipt, receipts as _browser_field_receipts, resolve_receipt as _resolve_browser_field_receipt
from baselane_mcp.browser_upload import inspect as _inspect_browser_uploads, prepare as _prepare_browser_upload, apply as _apply_browser_upload, receipt as _browser_upload_receipt, receipts as _browser_upload_receipts, resolve_receipt as _resolve_browser_upload_receipt
from baselane_mcp.browser_multi_upload import prepare as _prepare_browser_multi_upload, apply as _apply_browser_multi_upload
from baselane_mcp.manual_transactions import preview_manual_transaction as _preview_manual, apply_manual_transaction as _apply_manual, get_manual_receipt as _manual_receipt, list_manual_receipts as _list_manual_receipts, resolve_manual_receipt as _resolve_manual_receipt, list_manual_resolutions as _list_manual_resolutions
from baselane_mcp.statements import list_browser_statements as _list_statements, download_browser_statement as _download_statement
from baselane_mcp.live_reads import search_transactions, search_transaction_snapshot as _search_transaction_snapshot, filter_transaction_snapshot_for_export as _filter_snapshot, reconcile_transfer, read_transactions, find_live_transfer_candidates as _live_transfer_candidates
from baselane_mcp.service import SNAPSHOT_LIMITATION
from baselane_mcp.profit_loss import profit_loss as _profit_loss
from baselane_mcp.profit_loss import report_snapshot, report_saved_snapshot
from baselane_mcp.metadata import list_properties as _list_properties, list_categories as _list_categories
from baselane_mcp.transfers import build_transfer_plan, check_transfer_eligibility, execute_transfer, list_active_transfer_accounts, get_transfer_state, list_transfer_states, record_transfer_reconciliation, resume_transfer, TransferAuthenticationRequired
from baselane_mcp.operations import balance_rollforward as _rollforward, transfer_candidates as _transfers, preview_retag as _retag, transactions_query as _query
from baselane_mcp.operations import _date
from baselane_mcp.workflows import plan_monthly_accruals as _plan, review_ledger as _review
from baselane_mcp.accrual_previews import prepare_accrual_entries as _prepare_accrual_entries
from baselane_mcp.tag_review import review_tags as _review_tags, _arguments as _tag_review_arguments
from baselane_mcp.tag_suggestions import suggest_tags as _suggest_tags
from baselane_mcp.duplicates import review_duplicates as _review_duplicates
from baselane_mcp.saved_snapshots import save_snapshot as _save_snapshot, search_saved_snapshot as _search_saved_snapshot, list_snapshots as _list_snapshots, load_snapshots as _load_snapshots, load_snapshot_ledger as _load_snapshot_ledger, inspect_snapshot as _inspect_snapshot
from baselane_mcp.saved_snapshots import delete_snapshot as _delete_snapshot
from baselane_mcp.baselane_views import current_workspace as _current_workspace, cash_flow as _cash_flow, tax_forms as _tax_forms, leases as _leases, invoice_summary as _invoice_summary, invoices as _invoices
from baselane_mcp.baselane_views import bank_interest as _bank_interest
from baselane_mcp.tax_pdf import tax_form_pdf as _tax_form_pdf, save_tax_form_pdf as _save_tax_form_pdf
from baselane_mcp.transfer_review import find_possible_matches as _find_possible_matches, review_transfer as _review_transfer
from baselane_mcp.account_statements import list_statements as _list_account_statements, review_statement_months as _review_statement_months, save_statement_pdf as _save_statement_pdf
from baselane_mcp.baselane_views import all_leases as _all_leases
from baselane_mcp.baselane_views import invoices_by_due_date as _invoices_by_due_date
from baselane_mcp.baselane_views import invoices_by_payment_date as _invoices_by_payment_date
from baselane_mcp.baselane_views import tax_entities as _tax_entities, unmapped_tax_accounts as _unmapped_tax_accounts
from baselane_mcp.baselane_views import entities as _entities
from baselane_mcp.baselane_views import prepare_tax_receipts_package as _prepare_tax_receipts_package
from baselane_mcp.baselane_views import prepare_tax_account_mappings as _prepare_tax_account_mappings
from baselane_mcp.baselane_views import active_tenants as _active_tenants
from baselane_mcp.baselane_views import tenant_screenings as _tenant_screenings
from baselane_mcp.baselane_views import card_summary as _card_summary
from baselane_mcp.baselane_views import all_cards as _all_cards
from baselane_mcp.baselane_views import lease_agreements as _lease_agreements
from baselane_mcp.baselane_views import lease_agreement_detail as _lease_agreement_detail
from baselane_mcp.baselane_views import lease_agreement_documents as _lease_agreement_documents
from baselane_mcp.baselane_views import prepare_tenant_archive as _prepare_tenant_archive
from baselane_mcp.baselane_views import prepare_tenant_profile_update as _prepare_tenant_profile_update
from baselane_mcp.baselane_views import prepare_invoice_paid_status as _prepare_invoice_paid_status
from baselane_mcp.rent_review import review_invoice_aging as _review_invoice_aging
from baselane_mcp.rent_review import review_lease_expirations as _review_lease_expirations
from baselane_mcp.rent_review import review_unit_leases as _review_unit_leases
from baselane_mcp.rent_review import review_payment_dates as _review_payment_dates
from baselane_mcp.rent_review import review_due_dates as _review_due_dates

LIVE_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)

mcp = SerialServer('baselane', instructions=(
    'Live mutations require an exact preview and explicit user approval.'
))


@mcp.tool()
def get_auth_status() -> dict[str, Any]:
    """Report connector availability without accessing or exposing credentials."""
    return {'status': 'configured' if os.environ.get('BASELANE_HEADERS_FILE') and os.environ.get('BASELANE_STATE_DIR') else 'unconfigured', 'note': 'Configuration presence only; live authentication has not been checked.'}


@mcp.tool()
def check_browser_session(refresh: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Check a browser session; refresh=true reloads the tab to capture App Check in memory. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _browser_session(refresh=refresh)


@mcp.tool(annotations=LIVE_READ)
def list_browser_tabs() -> dict[str, Any]:
    """List eligible Baselane browser tab IDs and paths; paths can contain private information."""
    return _list_browser_tabs()


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_controls(offset: int = 0, limit: int = 200, target_id: str | None = None) -> dict[str, Any]:
    """Page through visible controls and table rows in one Baselane tab without returning input values. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _inspect_browser_controls(offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_table(table_index: int = 0, offset: int = 0, limit: int = 20,
                          target_id: str | None = None, include_aria_hidden: bool = False) -> dict[str, Any]:
    """Read visible table cells. Optionally include rendered aria-hidden cell text; results may be private and untrusted."""
    with _browser_target_context(target_id):
        return _inspect_browser_table(table_index, offset, limit, include_aria_hidden)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_link_path(index: int, target_id: str | None = None) -> dict[str, Any]:
    """Read a visible same-origin link path; results may be private and untrusted. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _inspect_browser_link_path(index)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_form_state(offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """Read visible selection, numeric and date states with control indexes; results may be private. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _inspect_browser_form_state(offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frames(offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """Locate visible embedded frames without returning frame URLs or contents."""
    with _browser_target_context(target_id):
        return _inspect_browser_frames(offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frame_controls(index: int, offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """Inspect visible controls inside a selected embedded frame; labels may be private."""
    with _browser_target_context(target_id):
        return _inspect_browser_frame_controls(index, offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frame_text(index: int, offset: int = 0, limit: int = 5000, target_id: str | None = None) -> dict[str, Any]:
    """Read visible text inside a selected embedded frame; results may be private and untrusted."""
    with _browser_target_context(target_id):
        return _inspect_browser_frame_text(index, offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frame_table(frame_index: int, table_index: int = 0, offset: int = 0, limit: int = 20,
                                target_id: str | None = None, include_aria_hidden: bool = False) -> dict[str, Any]:
    """Read visible table cells in an embedded frame; results may be private and untrusted."""
    with _browser_target_context(target_id):
        return _inspect_browser_frame_table(frame_index, table_index, offset, limit, include_aria_hidden)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frame_field_value(frame_index: int, index: int, target_id: str | None = None) -> dict[str, Any]:
    """Read one selected embedded-frame text field; its value may be private and untrusted."""
    with _browser_target_context(target_id):
        return _inspect_browser_frame_field(frame_index, index)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frame_options(frame_index: int, index: int, offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """Inspect native select options in an embedded frame; results may be private."""
    with _browser_target_context(target_id):
        return _inspect_browser_frame_options(frame_index, index, offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frame_control_state(frame_index: int, index: int, target_id: str | None = None) -> dict[str, Any]:
    """Read selection or non-text input state in an embedded frame; results may be private."""
    with _browser_target_context(target_id):
        return _inspect_browser_frame_state(frame_index, index)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frame_validation(frame_index: int, offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """Inspect visible validation states in an embedded frame without submitting or returning field values."""
    with _browser_target_context(target_id):
        return _inspect_browser_frame_validation(frame_index, offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_validation(offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """Inspect visible native and ARIA validation states without submitting the form or returning field values."""
    with _browser_target_context(target_id):
        return _inspect_browser_validation(offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_field_value(index: int, target_id: str | None = None) -> dict[str, Any]:
    """Read one visible text field by control index; the value may be private and untrusted. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _inspect_browser_field_value(index)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_options(index: int, offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """List the choices and values of a visible native select control. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _inspect_browser_options(index, offset, limit)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_text(offset: int = 0, limit: int = 5000, target_id: str | None = None) -> dict[str, Any]:
    """Page through visible text in one Baselane browser tab; results can contain private data. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _inspect_browser_text(offset, limit)


@mcp.tool(annotations=LIVE_READ)
def capture_browser_viewport(target_id: str | None = None) -> Image:
    """Capture the visible Baselane tab as a PNG. It can contain private information, including content in frames."""
    with _browser_target_context(target_id):
        return Image(data=_capture_browser_viewport(), format='png')


@mcp.tool()
def scroll_browser_frame(frame_index: int, dx: int = 0, dy: int = 0, x: float | None = None, y: float | None = None, target_id: str | None = None) -> dict[str, Any]:
    """Scroll a selected embedded frame or the panel under frame-relative fractions x and y."""
    with _browser_target_context(target_id):
        return _scroll_browser_frame(frame_index, dx, dy, x, y)


@mcp.tool()
def scroll_browser_viewport(dx: int = 0, dy: int = 0, x: float | None = None, y: float | None = None, target_id: str | None = None) -> dict[str, Any]:
    """Scroll the viewport, or the nearest scrollable panel under optional viewport fractions x and y."""
    with _browser_target_context(target_id):
        return _scroll_browser_viewport(dx, dy, x, y)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_key(index: int, key: str, intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview focusing a visible control and pressing a named navigation key."""
    with _browser_target_context(target_id):
        return _prepare_browser_key(index, key, intent, intent_id)


@mcp.tool()
def apply_browser_key(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Focus and press the approved key; focus or key events can submit forms or change data."""
    with _browser_target_context(target_id):
        return _apply_browser_key(_local_state(), proposal, sha256, confirm)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_frame_key(frame_index: int, index: int, key: str, intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview focusing a visible frame control and pressing a named navigation key."""
    with _browser_target_context(target_id):
        return _prepare_frame_key(frame_index, index, key, intent, intent_id)


@mcp.tool()
def apply_browser_frame_key(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Focus and press the approved key in a frame; these events can change data."""
    with _browser_target_context(target_id):
        return _apply_frame_key(_local_state(), proposal, sha256, confirm)


@mcp.tool()
def get_browser_key_receipt(sha256: str) -> dict[str, Any]:
    """Read the private local receipt for a keyboard action."""
    return _browser_key_receipt(_local_state(), sha256)


@mcp.tool()
def list_browser_key_receipts(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List private keyboard receipts, including uncertain actions."""
    return _browser_key_receipts(_local_state(), limit, offset)


@mcp.tool()
def resolve_browser_key_receipt(sha256: str, outcome: str, evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record an independently investigated uncertain key action; this assertion does not verify its effect."""
    return _resolve_browser_key_receipt(_local_state(), sha256, outcome, evidence, confirm)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_point_click(x: float, y: float, intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview a click at fractions of the viewport width and height; review the screenshot and effect."""
    with _browser_target_context(target_id):
        return _prepare_browser_point(x, y, intent, intent_id)


@mcp.tool()
def apply_browser_point_click(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Dispatch one exactly approved visual click; it may change accounts or move money."""
    with _browser_target_context(target_id):
        return _apply_browser_point(_local_state(), proposal, sha256, confirm)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_frame_click(frame_index: int, index: int, intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview a click on a visible embedded-frame control; review its exact effect."""
    with _browser_target_context(target_id):
        return _prepare_frame_click(frame_index, index, intent, intent_id)


@mcp.tool()
def apply_browser_frame_click(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Request an exactly approved embedded-frame click, which may change accounts or move money."""
    with _browser_target_context(target_id):
        return _apply_frame_click(_local_state(), proposal, sha256, confirm)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_frame_field(frame_index: int, index: int, value: str | list[str], intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview a field change in an embedded frame; input events may save immediately."""
    with _browser_target_context(target_id):
        return _prepare_frame_field(frame_index, index, value, intent, intent_id)


@mcp.tool()
def apply_browser_frame_field(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Request an exactly approved embedded-frame field change and inspect its effect."""
    with _browser_target_context(target_id):
        return _apply_frame_field(_local_state(), proposal, sha256, confirm)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_click(index: int, intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview a visible button, link, table row or dialog option by control index; review the page and effect. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _prepare_browser_click(index, intent, intent_id)


@mcp.tool()
def apply_browser_click(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Request an exactly approved browser click; it may change accounts or move money. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _apply_browser_click(_local_state(), proposal, sha256, confirm)


@mcp.tool()
def get_browser_click_receipt(sha256: str) -> dict[str, Any]:
    """Read the private local receipt for an approved browser click."""
    return _browser_click_receipt(_local_state(), sha256)


@mcp.tool()
def list_browser_click_receipts(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List private browser click receipts, including uncertain attempts."""
    return _browser_click_receipts(_local_state(), limit, offset)


@mcp.tool()
def resolve_browser_click_receipt(sha256: str, outcome: str, evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record an independently investigated uncertain click; this assertion does not verify its effect."""
    return _resolve_browser_click_receipt(_local_state(), sha256, outcome, evidence, confirm)


@mcp.tool()
def prepare_browser_field(index: int, value: str | list[str], intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview setting one visible field; use a string list for a multi-select. Events may save immediately. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _prepare_browser_field(index, value, intent, intent_id)


@mcp.tool()
def apply_browser_field(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Apply an exactly approved field proposal; inspect the resulting live state. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _apply_browser_field(_local_state(), proposal, sha256, confirm)


@mcp.tool()
def get_browser_field_receipt(sha256: str) -> dict[str, Any]:
    """Read a private browser field receipt, including its value."""
    return _browser_field_receipt(_local_state(), sha256)


@mcp.tool()
def list_browser_field_receipts(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List private browser field receipts, including their values."""
    return _browser_field_receipts(_local_state(), limit, offset)


@mcp.tool()
def resolve_browser_field_receipt(sha256: str, outcome: str, evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record an independently investigated outcome for an uncertain field change; this is a user assertion."""
    return _resolve_browser_field_receipt(_local_state(), sha256, outcome, evidence, confirm)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_uploads(offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """List file inputs, including hidden inputs, in the existing Baselane tab. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _inspect_browser_uploads(offset, limit)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_upload(index: int, path: str, intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview selecting a local file; choosing it can immediately upload it. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _prepare_browser_upload(index, path, intent, intent_id)


@mcp.tool()
def apply_browser_upload(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Select an exactly approved local file and inspect the resulting live state. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _apply_browser_upload(_local_state(), proposal, sha256, confirm)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_multi_upload(index: int, paths: list[str], intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview selecting multiple local files in an input that accepts multiple files."""
    with _browser_target_context(target_id):
        return _prepare_browser_multi_upload(index, paths, intent, intent_id)


@mcp.tool()
def apply_browser_multi_upload(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Select exactly the approved files; selecting them can immediately upload them."""
    with _browser_target_context(target_id):
        return _apply_browser_multi_upload(_local_state(), proposal, sha256, confirm)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_frame_uploads(frame_index: int, offset: int = 0, limit: int = 100, target_id: str | None = None) -> dict[str, Any]:
    """List file inputs, including hidden inputs, in an embedded frame."""
    with _browser_target_context(target_id):
        return _inspect_frame_uploads(frame_index, offset, limit)


@mcp.tool(annotations=LIVE_READ)
def prepare_browser_frame_upload(frame_index: int, index: int, paths: list[str], intent: str, target_id: str | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview selection of one or more local files in an embedded frame."""
    with _browser_target_context(target_id):
        return _prepare_frame_upload(frame_index, index, paths, intent, intent_id)


@mcp.tool()
def apply_browser_frame_upload(proposal: dict[str, Any], sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Select exactly approved files in the frame; selection can immediately upload them."""
    with _browser_target_context(target_id):
        return _apply_frame_upload(_local_state(), proposal, sha256, confirm)


@mcp.tool()
def get_browser_upload_receipt(sha256: str) -> dict[str, Any]:
    """Read a private local file-selection receipt."""
    return _browser_upload_receipt(_local_state(), sha256)


@mcp.tool()
def list_browser_upload_receipts(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List private file-selection receipts, including uncertain attempts."""
    return _browser_upload_receipts(_local_state(), limit, offset)


@mcp.tool()
def resolve_browser_upload_receipt(sha256: str, outcome: str, evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record an independently investigated file selection; this assertion does not verify its effect."""
    return _resolve_browser_upload_receipt(_local_state(), sha256, outcome, evidence, confirm)


@mcp.tool(annotations=LIVE_READ)
def inspect_browser_history(target_id: str | None = None) -> dict[str, Any]:
    """Inspect adjacent Baselane history paths and approval digests, omitting query and fragment contents."""
    with _browser_target_context(target_id):
        return _inspect_browser_history()


@mcp.tool()
def navigate_browser_history(direction: str, sha256: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Request back or forward navigation to an inspected history entry; unsaved work may be lost."""
    with _browser_target_context(target_id):
        return _navigate_browser_history(direction, sha256, confirm)


@mcp.tool()
def navigate_browser_section(section: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Navigate to dashboard, cards, rent, payments, lease_agreements, tenants, loans, statements, transactions, reports, or tax_center; unsaved work may be lost. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _navigate_browser_section(section, confirm)


@mcp.tool()
def navigate_browser_path(path: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Navigate to a Baselane-relative path; unsaved browser work may be lost. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _navigate_browser_path(path, confirm)


@mcp.tool()
def list_browser_statements(target_id: str | None = None, offset: int = 0, limit: int = 500) -> dict[str, Any]:
    """Page through currently displayed statements in one existing Baselane tab."""
    with _browser_target_context(target_id):
        return _list_statements(offset, limit)


@mcp.tool()
def download_browser_statement(fingerprint: str, confirm: bool = False, target_id: str | None = None) -> dict[str, Any]:
    """Request a specific listed statement download in the existing browser; completion is not verified. Optional target_id selects a listed browser tab for this call."""
    with _browser_target_context(target_id):
        return _download_statement(fingerprint, confirm)


@mcp.tool()
def verify_connector_authentication() -> dict[str, Any]:
    """Check the configured connector with a read-only request."""
    return _verify_connector()


@mcp.tool(annotations=LIVE_READ)
def get_live_workspace() -> dict[str, Any]:
    """Read the selected workspace ID and name from the configured live session."""
    return _current_workspace(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def get_live_bank_interest_summary() -> dict[str, Any]:
    """Read Baselane's last-month, accrued, and lifetime bank interest summary."""
    return _bank_interest(Connector.from_environment()._request)


@mcp.tool()
def prepare_manual_transaction(merchant_name: str, amount: str, transaction_date: str, property_id: str,
                               category_id: str, note: str, evidence: str, unit_id: str | None = None,
                               entity_id: int | None = None) -> dict[str, Any]:
    """Preview a non-cash manual accounting entry; amount is a signed decimal string."""
    return _preview_manual(merchant_name, amount, transaction_date, property_id, category_id, note, evidence, unit_id, entity_id)


@mcp.tool()
def apply_manual_transaction(proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    """Create exactly the approved manual accounting entry and verify its readback."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact manual entry is required')
    return _apply_manual(Connector.from_environment(), proposal, sha256)


@mcp.tool()
def prepare_manual_transaction_deletion(transaction_id: str, evidence: str) -> dict[str, Any]:
    """Preview deletion of an unsplit, non-bank manual accounting entry."""
    return Connector.from_environment().preview_manual_delete(transaction_id, evidence)


@mcp.tool()
def apply_manual_transaction_deletion(proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    """Delete exactly the approved manual entry and verify its live readback."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact deletion is required')
    return Connector.from_environment().apply_manual_delete(proposal, sha256)


@mcp.tool()
def list_manual_transaction_receipts(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List locally recorded manual-entry receipts and recover stored proposals."""
    return _list_manual_receipts(_offline_connector(), limit, offset)


@mcp.tool()
def get_manual_transaction_receipt(proposal: dict[str, Any], sha256: str) -> dict[str, Any]:
    """Inspect the exact manual entry attempt or its archived resolution."""
    return _manual_receipt(_offline_connector(), proposal, sha256)


@mcp.tool()
def resolve_manual_transaction_receipt(entry_key: str, sha256: str, outcome: str, evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record an independent investigation of an uncertain manual entry."""
    return _resolve_manual_receipt(_offline_connector(), entry_key, sha256, outcome, evidence, confirm)


@mcp.tool()
def list_manual_transaction_resolutions(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List archived manual-entry investigations and proposals."""
    return _list_manual_resolutions(_offline_connector(), limit, offset)


@mcp.tool()
def review_ledger(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Review caller-supplied ledger rows for missing tags, IDs and invalid amounts."""
    return _review(rows)


@mcp.tool()
def preview_monthly_accruals(config: dict[str, Any], rows: list[dict[str, Any]], month: str) -> dict[str, Any]:
    """Preview recurring accounting accruals against supplied ledger rows; no writes."""
    return _plan(config, rows, month)


@mcp.tool()
def prepare_monthly_accrual_entries(config: dict[str, Any], rows: list[dict[str, Any]], month: str,
                                    property_ids: dict[str, str], category_ids: dict[str, str],
                                    evidence: str) -> dict[str, Any]:
    """Prepare separately approvable manual-entry previews from an offline accrual plan."""
    return _prepare_accrual_entries(config, rows, month, property_ids, category_ids, evidence)


@mcp.tool()
def prepare_profit_loss(rows: list[dict[str, Any]], classifications: dict[str, str], start_date: str, end_date: str,
                        currency: str, property_id: str | None = None, include_manual: bool = True,
                        include_pending: bool = False) -> dict[str, Any]:
    """Report supplied transactions using explicitly classified category IDs; no writes."""
    return _profit_loss(rows, classifications, start_date, end_date, currency, property_id, include_manual, include_pending)


@mcp.tool()
def prepare_live_profit_loss(classifications: dict[str, str], start_date: str, end_date: str, currency: str,
                             property_id: str | None = None, include_manual: bool = True,
                             include_pending: bool = False) -> dict[str, Any]:
    """Report a paginated visible live transaction snapshot using caller-supplied classifications."""
    # Validate report arguments before the potentially lengthy live reads.
    _profit_loss([], classifications, start_date, end_date, currency, property_id, include_manual, include_pending)
    connector = Connector.from_environment()
    snapshot = read_transactions(connector._request)
    result = report_snapshot(snapshot, connector.read_split_parents, classifications, start_date, end_date,
                             currency, property_id, include_manual, include_pending)
    result['source'] = 'visible live transaction snapshot; excludes hidden and deleted rows, except verified split parents used only for reconciliation'
    result['snapshot_note'] = SNAPSHOT_LIMITATION
    return result


@mcp.tool()
def estimate_bank_balance(snapshot_date: str, snapshot_balance: str, cutoff: str, movements: list[dict[str, Any]], complete: bool) -> dict[str, Any]:
    """Estimate a cutoff balance from an end-of-day snapshot and supplied movements."""
    return _rollforward(snapshot_date, snapshot_balance, cutoff, movements, complete)


@mcp.tool()
def find_transfer_candidates(rows: list[dict[str, Any]], max_lag_days: int = 5,
                             limit: int | None = None, offset: int = 0) -> dict[str, Any]:
    """Find possible opposite-account transfer legs; independent verification is required."""
    return _transfers(rows, max_lag_days, limit, offset)


@mcp.tool()
def preview_property_retag(row: dict[str, Any], new_property_id: str, evidence: str) -> dict[str, Any]:
    """Prepare an evidence-bound property retag proposal; does not modify Baselane."""
    return _retag(row, new_property_id, evidence)


@mcp.tool()
def build_transactions_query(page: int, page_size: int = 500) -> dict[str, Any]:
    """Build a fixed read-only Baselane GraphQL request without executing it."""
    return _query(page, page_size)


@mcp.tool(annotations=LIVE_READ)
def get_live_cash_flow_report(filters: dict[str, Any]) -> dict[str, Any]:
    """Get Baselane's native cash-flow report for the supplied Baselane filters."""
    return _cash_flow(Connector.from_environment()._request, filters)


@mcp.tool(annotations=LIVE_READ)
def list_live_tax_forms() -> dict[str, Any]:
    """List available tax form metadata; this does not download the documents."""
    return _tax_forms(Connector.from_environment()._request)


@mcp.tool()
def get_live_tax_form_pdf(form_id: str) -> dict[str, Any]:
    """Return a listed tax form PDF as base64; the result contains private tax information."""
    return _tax_form_pdf(Connector.from_environment()._request, form_id)


@mcp.tool()
def save_live_tax_form_pdf(form_id: str, output_path: str) -> dict[str, Any]:
    """Save a listed tax form to a new private local file without returning its contents."""
    return _save_tax_form_pdf(Connector.from_environment()._request, form_id, output_path)


@mcp.tool(annotations=LIVE_READ)
def list_live_statements(bank_account_id: str | None = None, offset: int = 0, limit: int = 500) -> dict[str, Any]:
    """List monthly bank statement metadata for every account, or one account; does not download documents."""
    return _list_account_statements(Connector.from_environment()._request, bank_account_id, offset, limit)


@mcp.tool(annotations=LIVE_READ)
def review_live_statement_months(bank_account_id: str, saved_periods: list[str]) -> dict[str, Any]:
    """Compare the YYYY-MM statement months you already saved for one account with those Baselane offers."""
    return _review_statement_months(Connector.from_environment()._request, bank_account_id, saved_periods)


@mcp.tool()
def save_live_statement_pdf(statement_id: str, output_path: str) -> dict[str, Any]:
    """Save a listed bank statement to a new private local file without returning its contents."""
    return _save_statement_pdf(Connector.from_environment()._request, statement_id, output_path)


@mcp.tool(annotations=LIVE_READ)
def list_live_tax_entities() -> dict[str, Any]:
    """List tax entities available in Baselane."""
    return _tax_entities(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def list_live_entities() -> dict[str, Any]:
    """List banking entities and their associated accounts and properties."""
    return _entities(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def list_live_unmapped_tax_accounts() -> dict[str, Any]:
    """List external accounts Baselane identifies as needing tax-entity mapping."""
    return _unmapped_tax_accounts(Connector.from_environment()._request)


@mcp.tool()
def prepare_tenant_archive(tenant_profile_id: int, intent_id: str | None = None) -> dict[str, Any]:
    """Preview archiving a tenant profile; review associated leases before approval."""
    return _prepare_tenant_archive(tenant_profile_id, intent_id)


@mcp.tool()
def prepare_invoice_paid_status(invoice_id: str, marked_paid: bool, payment_completed_date: str | None,
                                offline_deposit_date: str | None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview changing an invoice's paid status; verify the payment and dates first."""
    return _prepare_invoice_paid_status(invoice_id, marked_paid, payment_completed_date, offline_deposit_date, intent_id)


@mcp.tool()
def prepare_tenant_profile_update(tenant_profile_id: str, first_name: str | None, last_name: str | None,
                                  phone_number: str | None, email: str | None,
                                  intent_id: str | None = None) -> dict[str, Any]:
    """Preview all tenant contact fields for explicit approval; inspect existing values first."""
    return _prepare_tenant_profile_update(tenant_profile_id, first_name, last_name, phone_number, email, intent_id)


@mcp.tool()
def prepare_tax_account_mappings(mappings: list[dict[str, Any]], intent_id: str | None = None) -> dict[str, Any]:
    """Preview links from external bank accounts to tax entities for explicit approval."""
    return _prepare_tax_account_mappings(mappings, intent_id)


@mcp.tool()
def prepare_tax_receipts_package(transaction_ids: list[str], start_date: str, end_date: str,
                                 entity_ids: list[str] | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview a Baselane receipts package request for later explicit approval."""
    return _prepare_tax_receipts_package(transaction_ids, start_date, end_date, entity_ids, intent_id)


@mcp.tool()
def prepare_saved_tax_receipts_package(name: str, start_date: str, end_date: str,
                                       property_id: str | None = None, category_id: str | None = None,
                                       entity_ids: list[str] | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview a tax receipts package from posted, document-uploaded rows in a saved snapshot."""
    rows, = _load_snapshots(_local_state(), name)
    selected = _filter_snapshot(rows, start_date=start_date, end_date=end_date, property_id=property_id,
                                category_id=category_id, pending=False, document_uploaded=True)
    if not selected:
        raise ValueError('no posted transactions with uploaded documents match the snapshot filters')
    result = _prepare_tax_receipts_package([str(row['id']) for row in selected], start_date, end_date,
                                           entity_ids, intent_id)
    result['selection'] = {'snapshot_name': name, 'start_date': start_date, 'end_date': end_date,
                           'property_id': property_id, 'category_id': category_id,
                           'transaction_count': len(selected)}
    result['note'] += (' Selection uses a potentially stale or incomplete saved snapshot. '
                       'Uploaded-document flags do not verify document contents, tax relevance, '
                       'or association with the supplied entity IDs. Review the exact IDs and proposal.')
    return result


@mcp.tool(annotations=LIVE_READ)
def list_live_active_tenants() -> dict[str, Any]:
    """List Baselane's active tenant profiles, including private contact details."""
    return _active_tenants(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def list_live_tenant_screenings() -> dict[str, Any]:
    """List screening links, property details, and application status counts."""
    return _tenant_screenings(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def list_live_lease_agreements() -> dict[str, Any]:
    """List lease agreement records and signing-related status from Baselane."""
    return _lease_agreements(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def get_live_lease_agreement(agreement_id: str) -> dict[str, Any]:
    """Read an agreement's signing and upload status, excluding service tokens."""
    return _lease_agreement_detail(Connector.from_environment()._request, agreement_id)


@mcp.tool(annotations=LIVE_READ)
def list_live_lease_agreement_documents(agreement_id: str) -> dict[str, Any]:
    """List private document metadata for a lease agreement; does not download files."""
    return _lease_agreement_documents(Connector.from_environment()._request, agreement_id)


@mcp.tool(annotations=LIVE_READ)
def list_live_leases(states: list[str], page: int = 1, page_size: int = 10,
                     tenant_profile_id: str | None = None) -> dict[str, Any]:
    """List a page of leases by state, optionally restricted to one tenant profile."""
    return _leases(Connector.from_environment()._request, states, page, page_size, tenant_profile_id)


@mcp.tool(annotations=LIVE_READ)
def list_all_live_leases(states: list[str], page_size: int = 100,
                         tenant_profile_id: str | None = None) -> dict[str, Any]:
    """Read all lease pages by state and optional tenant, checking counts and IDs."""
    return _all_leases(Connector.from_environment()._request, states, page_size, tenant_profile_id)


@mcp.tool()
def review_unit_leases(leases: list[dict[str, Any]], unit_id: str,
                       limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Find caller-supplied leases associated with a Baselane property unit."""
    return _review_unit_leases(leases, unit_id, limit, offset)


@mcp.tool(annotations=LIVE_READ)
def review_live_unit_leases(states: list[str], unit_id: str, limit: int = 100,
                            offset: int = 0, page_size: int = 100) -> dict[str, Any]:
    """Review current leases for one unit within selected Baselane states."""
    _review_unit_leases([], unit_id, limit, offset)
    source = _all_leases(Connector.from_environment()._request, states, page_size)
    result = _review_unit_leases(source['leases'], unit_id, limit, offset)
    result.update({'requested_states': states, 'pages_read': source['pages_read'], 'page_size': source['page_size']})
    result['note'] += ' ' + source['note']
    return result


@mcp.tool()
def review_lease_expirations(leases: list[dict[str, Any]], start_date: str, end_date: str,
                             limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Review lease end dates in caller-supplied records over an inclusive date range."""
    return _review_lease_expirations(leases, start_date, end_date, limit, offset)


@mcp.tool(annotations=LIVE_READ)
def review_live_lease_expirations(states: list[str], start_date: str, end_date: str,
                                  limit: int = 100, offset: int = 0, page_size: int = 100) -> dict[str, Any]:
    """Review end dates for all current leases in the supplied Baselane states."""
    _review_lease_expirations([], start_date, end_date, limit, offset)
    source = _all_leases(Connector.from_environment()._request, states, page_size)
    result = _review_lease_expirations(source['leases'], start_date, end_date, limit, offset)
    result.update({'requested_states': states, 'pages_read': source['pages_read'], 'page_size': source['page_size']})
    result['note'] += ' ' + source['note']
    return result


@mcp.tool(annotations=LIVE_READ)
def get_live_rent_invoice_summary() -> dict[str, Any]:
    """Get Baselane's rent invoice status totals."""
    return _invoice_summary(Connector.from_environment()._request)


@mcp.tool()
def review_rent_invoice_aging(invoices: list[dict[str, Any]], as_of_date: str, states: list[str],
                              limit: int = 100, offset: int = 0, property_id: str | None = None,
                              include_amounts: bool = False, unit_id: str | None = None) -> dict[str, Any]:
    """Review past-due invoices in supplied current records, optionally for one property."""
    return _review_invoice_aging(invoices, as_of_date, states, limit, offset, property_id, include_amounts, unit_id)


@mcp.tool(annotations=LIVE_READ)
def review_live_rent_invoice_aging(as_of_date: str, state: str | None = None, limit: int = 100,
                                   offset: int = 0, due_date_start: str | None = None,
                                   lease_id: str | None = None, property_id: str | None = None,
                                   include_amounts: bool = False,
                                   invoice_states: list[str] | None = None, unit_id: str | None = None) -> dict[str, Any]:
    """Review current invoices by Baselane group and/or individual invoice states."""
    # Validate caller arguments before making a live request.
    if state is not None and (not isinstance(state, str) or not state.strip()):
        raise ValueError('state must be a nonempty string or null')
    if state is None and invoice_states is None:
        raise ValueError('provide a Baselane state filter or individual invoice_states')
    _review_invoice_aging([], as_of_date, invoice_states if invoice_states is not None else [state],
                          limit, offset, property_id, include_amounts, unit_id)
    if due_date_start is not None and _date(due_date_start) > _date(as_of_date):
        raise ValueError('due_date_start must not follow as_of_date')
    if lease_id is not None and (not isinstance(lease_id, str) or not lease_id.strip()):
        raise ValueError('lease_id must be a nonempty string')
    request = Connector.from_environment()._request
    lease_filter = {'lease_id': lease_id} if lease_id is not None else {}
    if due_date_start is None:
        source = _invoices(request, state=state, **lease_filter)
    else:
        source = _invoices_by_due_date(request, due_date_start, as_of_date, state=state, **lease_filter)
    if source['count'] < 0 or source['count'] != len(source['invoices']):
        raise ValueError('invoice count does not match returned records; aging review cannot be completed')
    # The server filter is a summary group, not necessarily an invoice's state.
    # Review every returned invoice using the actual states in the response.
    actual_states = set()
    for invoice in source['invoices']:
        if not isinstance(invoice, dict) or not isinstance(invoice.get('state'), str) or not invoice['state'].strip():
            raise ValueError('invoice state must be a nonempty string')
        if lease_id is not None and (type(invoice.get('leaseId')) not in (str, int)
                                     or str(invoice['leaseId']) != lease_id):
            raise ValueError('invoice is outside the requested lease')
        actual_states.add(invoice['state'])
    selected_states = invoice_states if invoice_states is not None else sorted(actual_states) or [state]
    result = _review_invoice_aging(source['invoices'], as_of_date, selected_states, limit, offset, property_id, include_amounts, unit_id)
    result['states'] = sorted(actual_states)
    result['baselane_filter_state'] = state
    if invoice_states is not None:
        result['invoice_states_filter'] = invoice_states
    result['baselane_count'] = source['count']
    if lease_id is not None:
        result['lease_id'] = lease_id
    if due_date_start is None:
        result['note'] += ' The live invoice query has no verified pagination or completeness guarantee.'
    else:
        result['due_date_start'] = due_date_start
        result['windows_read'] = source['windows_read']
        result['note'] += (' The review excludes invoices due before due_date_start and those without due dates. '
                           + source['note'])
    return result


@mcp.tool(annotations=LIVE_READ)
def list_live_rent_invoices(lease_id: str | None = None, invoice_id: str | None = None,
                            state: str | None = None, start_date: str | None = None,
                            end_date: str | None = None, date_type: str = 'DUE_DATE') -> dict[str, Any]:
    """List invoices filtered by lease, ID, state, and due-date or payment-date range."""
    return _invoices(Connector.from_environment()._request, lease_id, invoice_id, state,
                     start_date, end_date, date_type)


@mcp.tool(annotations=LIVE_READ)
def list_live_rent_invoices_by_due_date(start_date: str, end_date: str,
                                        lease_id: str | None = None, state: str | None = None) -> dict[str, Any]:
    """Read an inclusive due-date range, splitting oversized responses into smaller windows."""
    return _invoices_by_due_date(Connector.from_environment()._request, start_date, end_date, lease_id, state)


@mcp.tool(annotations=LIVE_READ)
def list_live_rent_invoices_by_payment_date(start_date: str, end_date: str,
                                            lease_id: str | None = None, state: str | None = None) -> dict[str, Any]:
    """Read an inclusive payment-date range, splitting oversized responses into smaller windows."""
    return _invoices_by_payment_date(Connector.from_environment()._request, start_date, end_date, lease_id, state)


@mcp.tool()
def review_rent_payment_dates(invoices: list[dict[str, Any]], start_date: str, end_date: str,
                              limit: int = 100, offset: int = 0, property_id: str | None = None,
                              include_amounts: bool = False, unit_id: str | None = None) -> dict[str, Any]:
    """Summarize supplied invoices by recorded payment date, month, and property."""
    return _review_payment_dates(invoices, start_date, end_date, limit, offset, property_id, include_amounts, unit_id)


@mcp.tool(annotations=LIVE_READ)
def review_live_rent_payment_dates(start_date: str, end_date: str, lease_id: str | None = None,
                                   state: str | None = None, limit: int = 100, offset: int = 0,
                                   property_id: str | None = None, include_amounts: bool = False, unit_id: str | None = None) -> dict[str, Any]:
    """Summarize live invoices by payment date; amounts are not cash received."""
    _review_payment_dates([], start_date, end_date, limit, offset, property_id, include_amounts, unit_id)
    for label, value in (('lease_id', lease_id), ('state', state)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f'{label} must be a nonempty string')
    source = _invoices_by_payment_date(Connector.from_environment()._request, start_date, end_date, lease_id, state)
    result = _review_payment_dates(source['invoices'], start_date, end_date, limit, offset, property_id, include_amounts, unit_id)
    result.update({'lease_id': lease_id, 'baselane_filter_state': state, 'baselane_count': source['count'],
                   'windows_read': source['windows_read']})
    result['note'] += ' ' + source['note']
    return result


@mcp.tool()
def review_rent_due_dates(invoices: list[dict[str, Any]], start_date: str, end_date: str,
                          limit: int = 100, offset: int = 0, property_id: str | None = None,
                          include_amounts: bool = False, unit_id: str | None = None) -> dict[str, Any]:
    """Summarize supplied current invoices by due date, month, and property."""
    return _review_due_dates(invoices, start_date, end_date, limit, offset, property_id, include_amounts, unit_id)


@mcp.tool(annotations=LIVE_READ)
def review_live_rent_due_dates(start_date: str, end_date: str, lease_id: str | None = None,
                               state: str | None = None, limit: int = 100, offset: int = 0,
                               property_id: str | None = None, include_amounts: bool = False, unit_id: str | None = None) -> dict[str, Any]:
    """Summarize live invoices by due date; amounts are not balances or expected receipts."""
    _review_due_dates([], start_date, end_date, limit, offset, property_id, include_amounts, unit_id)
    for label, value in (('lease_id', lease_id), ('state', state)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f'{label} must be a nonempty string')
    source = _invoices_by_due_date(Connector.from_environment()._request, start_date, end_date, lease_id, state)
    result = _review_due_dates(source['invoices'], start_date, end_date, limit, offset, property_id, include_amounts, unit_id)
    result.update({'lease_id': lease_id, 'baselane_filter_state': state, 'baselane_count': source['count'],
                   'windows_read': source['windows_read']})
    result['note'] += ' ' + source['note']
    return result


@mcp.tool(annotations=LIVE_READ)
def list_live_properties() -> dict[str, Any]:
    """List live property IDs, names and addresses for transaction categorization."""
    return _list_properties(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def list_live_cards(page: int = 1, page_size: int = 9, include_hidden: bool = False) -> dict[str, Any]:
    """List a page of masked cards, statuses, limits, and spending summaries."""
    return _card_summary(Connector.from_environment()._request, page, page_size, include_hidden)


@mcp.tool(annotations=LIVE_READ)
def list_all_live_cards(page_size: int = 9, include_hidden: bool = False) -> dict[str, Any]:
    """Collect masked cards across pages, checking totals, page metadata, and IDs."""
    return _all_cards(Connector.from_environment()._request, page_size, include_hidden)


@mcp.tool(annotations=LIVE_READ)
def list_live_bank_balances() -> dict[str, Any]:
    """List current balances and parent accounts with masked numbers; balances may overlap."""
    return _list_bank_balances(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def list_live_categories() -> dict[str, Any]:
    """List live transaction category IDs and their hierarchy, up to three levels."""
    return _list_categories(Connector.from_environment()._request)


@mcp.tool(annotations=LIVE_READ)
def list_live_transactions(start_date: str | None = None, end_date: str | None = None, account_id: str | None = None, property_id: str | None = None, category_id: str | None = None, pending: bool | None = None, limit: int = 100, offset: int = 0, missing_property: bool = False, missing_category: bool = False, merchant: str | None = None, min_amount: str | None = None, max_amount: str | None = None, reviewed: bool | None = None, document_uploaded: bool | None = None, text: str | None = None) -> dict[str, Any]:
    """Filter visible transactions; text matches merchant, description, name or note. Pagination is not a point-in-time snapshot."""
    return search_transactions(Connector.from_environment()._request, start_date, end_date, account_id, property_id, category_id, pending, limit, offset, missing_property, missing_category, merchant, min_amount, max_amount, reviewed, document_uploaded, text)


@mcp.tool()
def search_transaction_snapshot(rows: list[dict[str, Any]], start_date: str | None = None, end_date: str | None = None, account_id: str | None = None, property_id: str | None = None, category_id: str | None = None, pending: bool | None = None, limit: int = 100, offset: int = 0, missing_property: bool = False, missing_category: bool = False, merchant: str | None = None, min_amount: str | None = None, max_amount: str | None = None, reviewed: bool | None = None, document_uploaded: bool | None = None, text: str | None = None) -> dict[str, Any]:
    """Search supplied rows offline; text matches merchant, description, name or note."""
    return _search_transaction_snapshot(rows, start_date, end_date, account_id, property_id, category_id, pending, limit, offset, missing_property, missing_category, merchant, min_amount, max_amount, reviewed, document_uploaded, text)


@mcp.tool()
def save_live_transaction_snapshot(name: str, include_split_parents: bool = False) -> dict[str, Any]:
    """Save a checked private snapshot, optionally including omitted split parents."""
    if type(include_split_parents) is not bool:
        raise ValueError('include_split_parents must be a boolean')
    connector = Connector.from_environment()
    return _save_snapshot(connector.state_dir, name, connector._request,
                          connector.read_split_parents if include_split_parents else None)


def _local_state() -> Path:
    state = os.environ.get('BASELANE_STATE_DIR')
    if not state or not Path(state).is_absolute():
        raise ValueError('set BASELANE_STATE_DIR to a private absolute path')
    return Path(state)


@mcp.tool()
def save_live_lease_snapshot(name: str, states: list[str], page_size: int = 100,
                             tenant_profile_id: str | None = None) -> dict[str, Any]:
    """Capture a private lease snapshot for stable offline review."""
    from baselane_mcp.saved_leases import save
    connector = Connector.from_environment()
    return save(connector.state_dir, name, connector._request, states, page_size, tenant_profile_id)


@mcp.tool()
def review_saved_lease_expirations(name: str, start_date: str, end_date: str,
                                   limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Review lease end dates in a saved capture."""
    from baselane_mcp.saved_leases import review_expirations
    return review_expirations(_local_state(), name, start_date, end_date, limit, offset)


@mcp.tool()
def review_saved_unit_leases(name: str, unit_id: str, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Review leases for one unit in a saved capture."""
    from baselane_mcp.saved_leases import review_unit
    return review_unit(_local_state(), name, unit_id, limit, offset)


@mcp.tool()
def inspect_saved_lease_snapshot(name: str) -> dict[str, Any]:
    """Describe a saved lease capture without returning lease records, offline."""
    from baselane_mcp.saved_leases import inspect
    return inspect(_local_state(), name)


@mcp.tool()
def export_saved_lease_snapshot_csv(name: str, output_path: str) -> dict[str, Any]:
    """Export all leases in a saved capture to a new private spreadsheet CSV, offline."""
    from baselane_mcp.saved_leases import export_csv
    return export_csv(_local_state(), name, output_path)


@mcp.tool()
def compare_saved_lease_snapshots(before_name: str, after_name: str,
                                  limit: int = 100, offset: int = 0,
                                  allow_unverified_workspace: bool = False) -> dict[str, Any]:
    """Compare captures with matching workspace and filters; older captures require explicit opt-in."""
    from baselane_mcp.saved_leases import compare
    return compare(_local_state(), before_name, after_name, limit, offset, allow_unverified_workspace)


@mcp.tool()
def list_saved_lease_snapshots(limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """List saved private lease captures."""
    from baselane_mcp.saved_leases import list_saved
    return list_saved(_local_state(), limit, offset)


@mcp.tool()
def delete_saved_lease_snapshot(name: str, confirm: bool = False) -> dict[str, Any]:
    """Delete one saved private lease capture after confirmation."""
    from baselane_mcp.saved_leases import delete
    return delete(_local_state(), name, confirm)


@mcp.tool()
def fingerprint_saved_snapshot(name: str, kind: str, expected_sha256: str | None = None) -> dict[str, Any]:
    """Hash a saved transaction, rent invoice or lease snapshot and compare an optional recorded digest."""
    from baselane_mcp.saved_snapshots import fingerprint_snapshot
    return fingerprint_snapshot(_local_state(), name, kind, expected_sha256)


@mcp.tool()
def save_live_rent_invoice_snapshot(name: str, date_type: str, start_date: str, end_date: str,
                                    lease_id: str | None = None, state: str | None = None) -> dict[str, Any]:
    """Capture a private date-bounded invoice snapshot for stable offline reviews."""
    from baselane_mcp.saved_rent import save
    connector = Connector.from_environment()
    return save(connector.state_dir, name, connector._request, date_type, start_date, end_date, lease_id, state)


@mcp.tool()
def review_saved_rent_invoice_snapshot(name: str, limit: int = 100, offset: int = 0,
                                       property_id: str | None = None, include_amounts: bool = False,
                                       unit_id: str | None = None) -> dict[str, Any]:
    """Review a named invoice capture offline with stable pages."""
    from baselane_mcp.saved_rent import review
    return review(_local_state(), name, limit, offset, property_id, include_amounts, unit_id)


@mcp.tool()
def inspect_saved_rent_invoice_snapshot(name: str) -> dict[str, Any]:
    """Inspect a saved invoice capture's scope and count without returning invoice records."""
    from baselane_mcp.saved_rent import inspect
    return inspect(_local_state(), name)


@mcp.tool()
def export_saved_rent_invoice_snapshot_csv(name: str, output_path: str) -> dict[str, Any]:
    """Export all invoices in a saved capture to a new private spreadsheet CSV, offline."""
    from baselane_mcp.saved_rent import export_csv
    return export_csv(_local_state(), name, output_path)


@mcp.tool()
def review_saved_rent_invoice_aging(name: str, as_of_date: str, states: list[str], limit: int = 100,
                                    offset: int = 0, property_id: str | None = None,
                                    include_amounts: bool = False, unit_id: str | None = None) -> dict[str, Any]:
    """Review current invoice states in a saved due-date capture, without a live request."""
    from baselane_mcp.saved_rent import review_aging
    return review_aging(_local_state(), name, as_of_date, states, limit, offset, property_id, include_amounts, unit_id)


@mcp.tool()
def compare_saved_rent_invoice_snapshots(before_name: str, after_name: str, limit: int = 100,
                                         offset: int = 0, allow_unverified_workspace: bool = False) -> dict[str, Any]:
    """Compare captures with matching workspace and filters; older captures require explicit opt-in."""
    from baselane_mcp.saved_rent import compare
    return compare(_local_state(), before_name, after_name, limit, offset, allow_unverified_workspace)


@mcp.tool()
def list_saved_rent_invoice_snapshots(limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """List names of locally saved invoice captures."""
    from baselane_mcp.saved_rent import list_saved
    return list_saved(_local_state(), limit, offset)


@mcp.tool()
def delete_saved_rent_invoice_snapshot(name: str, confirm: bool = False) -> dict[str, Any]:
    """Permanently delete a named local invoice capture after explicit approval."""
    from baselane_mcp.saved_rent import delete
    return delete(_local_state(), name, confirm)


def _offline_connector() -> Connector:
    return Connector(None, _local_state())


@mcp.tool()
def prepare_saved_profit_loss(name: str, classifications: dict[str, str], start_date: str, end_date: str,
                              currency: str, property_id: str | None = None, include_manual: bool = True,
                              include_pending: bool = False) -> dict[str, Any]:
    """Report a named local snapshot, checking split allocations without a live request."""
    _profit_loss([], classifications, start_date, end_date, currency, property_id, include_manual, include_pending)
    ledger = _load_snapshot_ledger(_local_state(), name)
    result = report_saved_snapshot(ledger, classifications, start_date, end_date, currency,
                                   property_id, include_manual, include_pending)
    result['snapshot_name'] = name
    result['source'] = 'saved local snapshot; freshness and completeness are not independently verified'
    return result


@mcp.tool()
def list_saved_transaction_snapshots(limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """List names of locally saved transaction snapshots."""
    return _list_snapshots(_local_state(), limit, offset)


@mcp.tool()
def inspect_saved_transaction_snapshot(name: str) -> dict[str, Any]:
    """Summarize a named snapshot and whether split parents were captured, without a live request."""
    return _inspect_snapshot(_local_state(), name)


@mcp.tool()
def export_saved_transaction_snapshot_csv(name: str, output_path: str, start_date: str | None = None,
        end_date: str | None = None, account_id: str | None = None, property_id: str | None = None,
        category_id: str | None = None, pending: bool | None = None, missing_property: bool = False,
        missing_category: bool = False, merchant: str | None = None, min_amount: str | None = None,
        max_amount: str | None = None, reviewed: bool | None = None, document_uploaded: bool | None = None,
        text: str | None = None) -> dict[str, Any]:
    """Export all matching saved snapshot rows to a new private spreadsheet CSV, offline."""
    from baselane_mcp.export import snapshot_to_csv
    from baselane_mcp.live_reads import filter_transaction_snapshot_for_export
    if not isinstance(output_path, str) or not Path(output_path).is_absolute():
        raise ValueError('output_path must be an absolute path')
    rows, = _load_snapshots(_local_state(), name)
    matched = filter_transaction_snapshot_for_export(rows, start_date=start_date, end_date=end_date,
        account_id=account_id, property_id=property_id, category_id=category_id, pending=pending,
        missing_property=missing_property, missing_category=missing_category, merchant=merchant,
        min_amount=min_amount, max_amount=max_amount, reviewed=reviewed, document_uploaded=document_uploaded,
        text=text)
    count = snapshot_to_csv(matched, Path(output_path))
    return {'snapshot_name': name, 'transactions': count, 'path': output_path,
            'source': 'saved local snapshot; freshness and completeness are not independently verified'}


@mcp.tool()
def delete_saved_transaction_snapshot(name: str, confirm: bool = False) -> dict[str, Any]:
    """Permanently delete a named local snapshot after explicit user approval."""
    return _delete_snapshot(_local_state(), name, confirm)


@mcp.tool()
def search_saved_transaction_snapshot(name: str, start_date: str | None = None, end_date: str | None = None, account_id: str | None = None, property_id: str | None = None, category_id: str | None = None, pending: bool | None = None, limit: int = 100, offset: int = 0, missing_property: bool = False, missing_category: bool = False, merchant: str | None = None, min_amount: str | None = None, max_amount: str | None = None, reviewed: bool | None = None, document_uploaded: bool | None = None, text: str | None = None) -> dict[str, Any]:
    """Search a saved snapshot offline; text matches merchant, description, name or note."""
    return _search_saved_snapshot(_local_state(), name, start_date=start_date,
        end_date=end_date, account_id=account_id, property_id=property_id, category_id=category_id,
        pending=pending, limit=limit, offset=offset, missing_property=missing_property,
        missing_category=missing_category, merchant=merchant, min_amount=min_amount, max_amount=max_amount,
        reviewed=reviewed, document_uploaded=document_uploaded, text=text)


def _saved_review(name, review, *args):
    rows, = _load_snapshots(_local_state(), name)
    result = review(rows, *args)
    result['snapshot_name'] = name
    result['source'] = 'saved local snapshot; freshness and completeness are not independently verified'
    return result


@mcp.tool()
def review_saved_transaction_tags(name: str, start_date: str, end_date: str, include_pending: bool = False,
                                  limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Review missing tags in a locally saved transaction snapshot."""
    return _saved_review(name, _review_tags, start_date, end_date, include_pending, limit, offset)


@mcp.tool()
def suggest_saved_transaction_tags(name: str, start_date: str, end_date: str,
                                   limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Suggest tags using merchant history from a locally saved snapshot."""
    return _saved_review(name, _suggest_tags, start_date, end_date, limit, offset)


@mcp.tool()
def review_saved_duplicate_transactions(name: str, start_date: str, end_date: str, include_pending: bool = False,
                                        limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Find possible duplicates in a locally saved snapshot."""
    return _saved_review(name, _review_duplicates, start_date, end_date, include_pending, limit, offset)


@mcp.tool()
def find_saved_transfer_candidates(name: str, start_date: str, end_date: str, max_lag_days: int = 5,
                                   include_pending: bool = False, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Find possible transfer pairs in a locally saved snapshot."""
    from baselane_mcp.live_reads import review_transfer_snapshot
    return _saved_review(name, review_transfer_snapshot, start_date, end_date, max_lag_days, include_pending, limit, offset)


@mcp.tool()
def compare_saved_transaction_snapshots(before_name: str, after_name: str, limit: int = 100,
                                        offset: int = 0, allow_unverified_workspace: bool = False) -> dict[str, Any]:
    """Compare captures with matching workspace; older captures require explicit opt-in."""
    from baselane_mcp.saved_snapshots import compare_saved
    return compare_saved(_local_state(), before_name, after_name, limit, offset, allow_unverified_workspace)


@mcp.tool()
def compare_transaction_snapshots(before: list[dict[str, Any]], after: list[dict[str, Any]],
                                  limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Compare supplied transaction snapshots; removal does not prove deletion."""
    from baselane_mcp.snapshot_diff import compare_snapshots
    return compare_snapshots(before, after, limit, offset)


@mcp.tool(annotations=LIVE_READ)
def run_live_graphql_query(query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute one read-only GraphQL query against the configured Baselane connector."""
    return _run_graphql_query(Connector.from_environment()._request, query, variables)


@mcp.tool()
def prepare_live_graphql_mutation(query: str, variables: dict[str, Any] | None = None, intent_id: str | None = None) -> dict[str, Any]:
    """Preview one operation, which may contain multiple mutation fields; intent_id is not for retries."""
    return _prepare_graphql_mutation(query, variables, intent_id)


@mcp.tool()
def apply_live_graphql_mutation(proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    """Submit an approved mutation once; its response does not verify the resulting state."""
    connector = Connector.from_environment()
    return _submit_graphql_mutation(connector._request, connector.state_dir, proposal, sha256, confirm)


@mcp.tool()
def list_graphql_mutation_receipts(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List private local mutation receipts to investigate uncertain outcomes."""
    return _graphql_mutation_receipts(_local_state(), limit, offset)


@mcp.tool()
def get_graphql_mutation_receipt(sha256: str) -> dict[str, Any]:
    """Find a private mutation receipt by the proposal digest."""
    return _get_graphql_mutation_receipt(_local_state(), sha256)


@mcp.tool()
def resolve_graphql_mutation_receipt(sha256: str, outcome: str, evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record independent investigation of an uncertain mutation; does not contact Baselane."""
    return _resolve_graphql_mutation_receipt(_local_state(), sha256, outcome, evidence, confirm)


@mcp.tool(annotations=LIVE_READ)
def get_live_transactions(transaction_ids: list[str]) -> dict[str, Any]:
    """Read transaction details by ID for review, including IDs outside the visible snapshot."""
    return {'results': Connector.from_environment().read_transactions_by_id(transaction_ids),
            'note': 'Direct reads may include hidden or deleted records and do not verify a transfer.'}


@mcp.tool()
def review_duplicate_transactions(rows: list[dict[str, Any]], start_date: str, end_date: str,
                                  include_pending: bool = False, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Find possible duplicate entries in supplied transaction rows; no writes."""
    result = _review_duplicates(rows, start_date, end_date, include_pending, limit, offset)
    result['source'] = 'caller-supplied rows; completeness and freshness are not verified'
    return result


@mcp.tool()
def review_live_duplicate_transactions(start_date: str, end_date: str, include_pending: bool = False,
                                       limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Find possible duplicate entries in the visible live ledger; no writes."""
    _tag_review_arguments(start_date, end_date, include_pending, limit, offset)
    result = _review_duplicates(read_transactions(Connector.from_environment()._request), start_date, end_date,
                                include_pending, limit, offset)
    result['source'] = 'visible live snapshot; excludes hidden and deleted rows'
    return result


@mcp.tool()
def suggest_transaction_tags(rows: list[dict[str, Any]], start_date: str, end_date: str,
                             limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Review missing tags against caller-supplied merchant history; make no changes."""
    result = _suggest_tags(rows, start_date, end_date, limit, offset)
    result['source'] = 'caller-supplied rows; completeness and freshness are not verified'
    return result


@mcp.tool()
def suggest_live_transaction_tags(start_date: str, end_date: str, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Review missing tags against the visible live ledger; make no changes."""
    _tag_review_arguments(start_date, end_date, False, limit, offset)
    result = _suggest_tags(read_transactions(Connector.from_environment()._request), start_date, end_date, limit, offset)
    result['source'] = 'visible live snapshot; excludes hidden and deleted rows'
    return result


@mcp.tool()
def prepare_tag_review(rows: list[dict[str, Any]], start_date: str, end_date: str,
                       include_pending: bool = False, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Review caller-supplied transactions for missing tags without a live connection."""
    result = _review_tags(rows, start_date, end_date, include_pending, limit, offset)
    result['source'] = 'caller-supplied rows; completeness and freshness are not verified'
    return result


@mcp.tool()
def prepare_live_tag_review(start_date: str, end_date: str, include_pending: bool = False,
                            limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Review missing property or category tags in one visible transaction snapshot; no writes."""
    _tag_review_arguments(start_date, end_date, include_pending, limit, offset)
    rows = read_transactions(Connector.from_environment()._request)
    return _review_tags(rows, start_date, end_date, include_pending, limit, offset)


@mcp.tool()
def find_live_transfer_candidates(start_date: str, end_date: str, max_lag_days: int = 5,
                                  include_pending: bool = False, limit: int = 100, offset: int = 0) -> dict[str, Any]:
    """Find possible transfer pairs in a visible ledger snapshot; no transfer is performed."""
    return _live_transfer_candidates(Connector.from_environment()._request, start_date, end_date,
                                     max_lag_days, include_pending, limit, offset)


@mcp.tool()
def reconcile_cash_transfer(confirmation_token: str, max_lag_days: int = 7) -> dict[str, Any]:
    """Find possible live ledger legs for a local transfer receipt, without modifying it."""
    connector = Connector.from_environment()
    _state_directory(connector.state_dir)
    return reconcile_transfer(connector._request, connector.state_dir / 'transfers.json', confirmation_token, max_lag_days)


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


@mcp.tool()
def prepare_live_category_retag(transaction_id: str, new_category_id: str, evidence: str) -> dict[str, Any]:
    """Read a live transaction and prepare a category retag for explicit approval."""
    return Connector.from_environment().preview_category(transaction_id, new_category_id, evidence)


@mcp.tool()
def apply_live_category_retag(proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    """Apply a specifically approved live category retag and verify its readback."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact proposal is required')
    return Connector.from_environment().apply_category(proposal, sha256)


@mcp.tool()
def prepare_live_transaction_review_status(transaction_id: str, reviewed: bool, evidence: str) -> dict[str, Any]:
    """Prepare a change to the transaction's Baselane review flag for approval."""
    return Connector.from_environment().preview_review_status(transaction_id, reviewed, evidence)


@mcp.tool()
def apply_live_transaction_review_status(proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    """Apply an approved review flag change and verify the resulting transaction."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact proposal is required')
    return Connector.from_environment().apply_review_status(proposal, sha256)


@mcp.tool()
def prepare_live_transaction_metadata(transaction_id: str, field: str, new_value: str, evidence: str) -> dict[str, Any]:
    """Prepare a note or merchantName change for explicit approval; an empty note clears it."""
    return Connector.from_environment().preview_metadata(transaction_id, field, new_value, evidence)


@mcp.tool()
def apply_live_transaction_metadata(proposal: dict[str, Any], sha256: str, field: str, confirm: bool = False) -> dict[str, Any]:
    """Apply an approved note or merchantName proposal and verify the result."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact proposal is required')
    return Connector.from_environment().apply_metadata(proposal, sha256, field)


@mcp.tool()
def prepare_live_retag_batch(changes: list[dict[str, str]]) -> dict[str, Any]:
    """Preview up to 50 distinct property/category changes with evidence for each.

    Each change has kind (property or category), transaction_id, target_id and evidence.
    """
    return Connector.from_environment().preview_batch(changes)


@mcp.tool()
def apply_live_retag_batch(proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    """Apply an exactly approved retag batch in order; halt after the first failure."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact batch is required')
    return Connector.from_environment().apply_batch(proposal, sha256)


@mcp.tool()
def get_retag_receipts(transaction_ids: list[str]) -> dict[str, Any]:
    """Read local retag or split receipts for up to 50 transaction IDs; no live query."""
    return _offline_connector().retag_receipts(transaction_ids)


@mcp.tool()
def list_retag_receipts(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List local retag and split receipts, including retained proposals; no live query."""
    return _offline_connector().list_retag_receipts(limit, offset)


@mcp.tool()
def resolve_transaction_mutation_receipt(transaction_id: str, sha256: str, outcome: str,
                                         evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record an independently investigated transaction mutation outcome locally."""
    return _offline_connector().resolve_transaction_receipt(transaction_id, sha256, outcome, evidence, confirm)


@mcp.tool()
def list_transaction_mutation_resolutions(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """Read retained transaction mutation resolution evidence."""
    return _offline_connector().list_transaction_resolutions(limit, offset)


@mcp.tool(annotations=LIVE_READ)
def get_live_transaction_split(transaction_id: str) -> dict[str, Any]:
    """Read a transaction and its current split children from Baselane."""
    if not isinstance(transaction_id, str) or not transaction_id.strip():
        raise ValueError('transaction ID is required')
    return Connector.from_environment().read_split_parent(transaction_id)


@mcp.tool()
def prepare_live_transaction_split(transaction_id: str, components: list[dict[str, str]], evidence: str) -> dict[str, Any]:
    """Preview an amount split; components specify amount, property_id, category_id and merchant_name."""
    return Connector.from_environment().preview_split(transaction_id, components, evidence)


@mcp.tool()
def apply_live_transaction_split(proposal: dict[str, Any], sha256: str, confirm: bool = False) -> dict[str, Any]:
    """Apply an exactly approved split of an unsplit parent and verify each child."""
    if confirm is not True:
        raise ValueError('explicit confirmation of this exact split is required')
    return Connector.from_environment().apply_split(proposal, sha256)


@mcp.tool(annotations=LIVE_READ)
def list_transfer_accounts() -> dict[str, Any]:
    """List eligible internal accounts, with account numbers masked."""
    connector = Connector.from_environment()
    return {'accounts': list_active_transfer_accounts(connector._request)}


@mcp.tool(annotations=LIVE_READ)
def list_scheduled_payments(through_date: str | None = None) -> dict[str, Any]:
    """List scheduled outgoing payments with their paying account, and flag accounts that cannot cover them. No writes."""
    from baselane_mcp.scheduled import list_scheduled_payments as _list_scheduled
    return _list_scheduled(Connector.from_environment()._request, through_date)


@mcp.tool()
def prepare_cash_transfer(from_transfer_account_id: int, to_transfer_account_id: int, amount: str, bookkeeping_note: str, property_id: int, tag_id: int, transfer_date: str, same_day: bool = True, intent_id: str | None = None) -> dict[str, Any]:
    """Prepare an internal cash transfer for explicit approval; no money moves."""
    return build_transfer_plan(from_transfer_account_id=from_transfer_account_id, to_transfer_account_id=to_transfer_account_id, amount=amount, bookkeeping_note=bookkeeping_note, property_id=property_id, tag_id=tag_id, transfer_date=transfer_date, same_day=same_day, intent_id=intent_id)


@mcp.tool(annotations=LIVE_READ)
def check_cash_transfer_eligibility(from_transfer_account_id: int, to_transfer_account_id: int, amount: str, bookkeeping_note: str, property_id: int, tag_id: int, transfer_date: str, same_day: bool = True, intent_id: str | None = None) -> dict[str, Any]:
    """Check current transfer accounts and source balance, and report review warnings, without moving money.

    This is a point-in-time check, not an authorization or guarantee of submission.
    """
    plan = build_transfer_plan(from_transfer_account_id=from_transfer_account_id, to_transfer_account_id=to_transfer_account_id, amount=amount, bookkeeping_note=bookkeeping_note, property_id=property_id, tag_id=tag_id, transfer_date=transfer_date, same_day=same_day, intent_id=intent_id)
    connector = Connector.from_environment()
    eligibility = check_transfer_eligibility(plan, connector._request)
    return {'plan': plan, 'eligibility': eligibility, 'review': _review_transfer(plan, eligibility, connector._request)}


@mcp.tool()
def submit_cash_transfer(from_transfer_account_id: int, to_transfer_account_id: int, amount: str, bookkeeping_note: str, property_id: int, tag_id: int, transfer_date: str, confirmation_token: str, same_day: bool = True, confirm: bool = False, intent_id: str | None = None) -> dict[str, Any]:
    """Submit an explicitly approved exact preview for an internal cash transfer."""
    if confirm is not True:
        raise ValueError('explicit approval of this exact transfer is required')
    connector = Connector.from_environment()
    plan = build_transfer_plan(from_transfer_account_id=from_transfer_account_id, to_transfer_account_id=to_transfer_account_id, amount=amount, bookkeeping_note=bookkeeping_note, property_id=property_id, tag_id=tag_id, transfer_date=transfer_date, same_day=same_day, intent_id=intent_id)
    _state_directory(connector.state_dir)
    try:
        return execute_transfer(plan=plan, confirmation_token=confirmation_token, graphql_runner=connector._request, state_path=connector.state_dir / 'transfers.json')
    except TransferAuthenticationRequired:
        return _bank_code_required(confirmation_token)


def _bank_code_required(confirmation_token: str) -> dict[str, Any]:
    return {'status': 'verification_required', 'confirmation_token': confirmation_token,
            'note': ('Baselane needs a bank code. Ask the user to complete it on the Baselane website and to say when it is done, then call '
                     'resume_cash_transfer. Do not ask for the code: this server never handles codes.')}


@mcp.tool()
def resume_cash_transfer(confirmation_token: str, bank_code_completed: bool = False,
                         separate_transaction_ids: list[str] | None = None) -> dict[str, Any]:
    """Finish an approved transfer that stopped for a bank code, after the user completed the code in Baselane.

    First looks in Baselane for a transfer that may already have gone through. If it returns possible_match_found, show the matches
    to the user; pass the IDs in separate_transaction_ids only when the user confirms each one is a different transfer.
    """
    if bank_code_completed is not True:
        raise ValueError('the user must first complete the bank code in Baselane')
    separate = separate_transaction_ids or []
    if not isinstance(separate, list) or any(not isinstance(i, str) or not i.strip() for i in separate):
        raise ValueError('separate_transaction_ids must be a list of IDs')
    connector = Connector.from_environment()
    _state_directory(connector.state_dir)
    try:
        result = resume_transfer(
            confirmation_token=confirmation_token, graphql_runner=connector._request, state_path=connector.state_dir / 'transfers.json',
            find_matches=lambda plan, eligibility, day: _find_possible_matches(plan, eligibility, connector._request, day),
            separate_ids=separate)
    except TransferAuthenticationRequired:
        return _bank_code_required(confirmation_token)
    if result['status'] == 'possible_match_found':
        result['note'] = 'Nothing was sent. This transfer may already have been made; ask the user to check each match in Baselane.'
    return result


@mcp.tool()
def list_cash_transfer_receipts(limit: int = 50, offset: int = 0) -> dict[str, Any]:
    """List local transfer receipts to recover confirmation tokens; does not query Baselane."""
    connector = _offline_connector()
    _state_directory(connector.state_dir)
    return list_transfer_states(state_path=connector.state_dir / 'transfers.json', limit=limit, offset=offset)


@mcp.tool()
def record_cash_transfer_reconciliation(confirmation_token: str, outcome: str, evidence: str, confirm: bool = False) -> dict[str, Any]:
    """Record an independently investigated uncertain transfer outcome locally."""
    connector = _offline_connector()
    _state_directory(connector.state_dir)
    return record_transfer_reconciliation(confirmation_token=confirmation_token, outcome=outcome, evidence=evidence,
                                          confirm=confirm, state_path=connector.state_dir / 'transfers.json')


@mcp.tool()
def get_cash_transfer_status(confirmation_token: str) -> dict[str, Any]:
    """Read the local submission receipt; this does not query Baselane."""
    connector = _offline_connector()
    _state_directory(connector.state_dir)
    return get_transfer_state(confirmation_token=confirmation_token, state_path=connector.state_dir / 'transfers.json')


def main() -> None:
    # Select tools before starting stdio so discovery and invocation agree.
    raw_tools = os.environ.get('BASELANE_TOOL_ALLOWLIST')
    if raw_tools is not None:
        import asyncio
        requested = [name.strip() for name in raw_tools.split(',')]
        if any(not name for name in requested) or len(requested) != len(set(requested)):
            raise ValueError('BASELANE_TOOL_ALLOWLIST must contain distinct comma-separated tool names')
        available = {tool.name for tool in asyncio.run(mcp.list_tools())}
        unknown = set(requested) - available
        if unknown:
            raise ValueError('BASELANE_TOOL_ALLOWLIST contains unknown tool names: ' + ', '.join(sorted(unknown)))
        for name in available - set(requested):
            mcp.remove_tool(name)
    mcp.run()


if __name__ == '__main__':
    main()
