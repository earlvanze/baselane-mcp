---
name: baselane-mcp
description: Review Baselane finances, reports, tax information, and rent collection, and perform explicitly approved changes and transfers.
---

# Baselane MCP

Run `baselane-mcp` as an MCP stdio server. `review_ledger` checks supplied rows and `preview_monthly_accruals` prepares accounting previews. Additional offline tools estimate balances, suggest transfer counterparts, preview property retags and build read-only GraphQL queries. `get_auth_status` reports connector availability. Opt-in live property and category retags, including batches, and transaction splits require a current preview and explicit approval of that exact proposal. Batch application is not atomic; inspect each result and reconcile uncertain writes. Internal cash transfers require a fresh exact preview, explicit user approval, and independent verification of the result. See the [project README](https://github.com/earlvanze/baselane-mcp#readme) for installation, privacy, and development details.

For an internal transfer, call `list_transfer_accounts` and use the selected accounts' `transfer_account_id` values as the source and destination; these are distinct from bank-account IDs. Discover property and category IDs with `list_live_properties` and `list_live_categories`, and confirm the intended IDs with the user. Call `prepare_cash_transfer` with those IDs, a positive decimal amount, bookkeeping note, transfer date and timing. Review the returned plan with the user. Only after explicit approval of that exact plan, call `submit_cash_transfer` with the same fields, its `confirmation_token`, and `confirm=true`. A submitted receipt is not proof of settlement. If verification is required or the outcome is uncertain, check Baselane and reconcile before further action; do not request verification codes in the conversation.

Use `list_live_transactions` for a pagination-checked live snapshot, `find_live_transfer_candidates` to review possible ledger pairs within a date range, and `reconcile_cash_transfer` to find possible posted ledger legs for a local transfer. Use `get_live_transactions` to inspect candidate transaction IDs. Direct lookups may include hidden or deleted records. Candidate matches are not proof of settlement and do not clear uncertain submissions.

To locate an entry, `list_live_transactions` accepts a case-insensitive `text` substring across merchant name, description, name and note, a merchant-only substring, and inclusive signed decimal `min_amount` and `max_amount` filters, alongside its date, account and tag filters. Supplied and saved snapshot searches support the same text filter; the offline CLI uses `--text`.

Use the optional `reviewed` and `document_uploaded` filters in live or saved searches to review Baselane's status flags. Unknown or absent status values stop a filtered search; older snapshots may need to be recaptured. A document flag alone does not establish whether a receipt is required.

To change a posted transaction's review flag, use `prepare_live_transaction_review_status`, obtain approval of the exact proposal and digest, and submit them with `apply_live_transaction_review_status` and `confirm=true`. Verify the result and investigate shared mutation receipts before retrying an uncertain write. A review flag does not establish reconciliation.

Use `prepare_live_tag_review` for a date-bounded review of transactions missing a property or category, or `prepare_tag_review` for caller-supplied rows without connecting. Supplied rows may be incomplete or stale. Review each candidate before preparing a retag; pending transactions and split parents are excluded by default.

For a large rent invoice read over a known date range, use `list_live_rent_invoices_by_due_date` or `list_live_rent_invoices_by_payment_date`, depending on which date is relevant. These tools split oversized or count-truncated responses into smaller date windows and check returned counts, IDs, and dates. A single oversized or incomplete day still fails; narrow the query by lease or state. Invoices without the selected date are outside the range, and concurrent changes and server filtering can affect completeness. Payment-date filtering has been checked against a populated live date range; oversized payment-date responses have synthetic coverage only.

Use `suggest_live_transaction_tags`, `suggest_transaction_tags`, or the offline `baselane-workflows suggest-tags` command to see merchant-history counts for missing tags. Suggestions are review aids; verify the property and category independently before preparing a retag.

To save the visible ledger, the local `baselane-workflows export-transactions` command writes a pagination-checked JSON snapshot to a new file in a private directory. Concurrent changes may go undetected, so completeness and point-in-time consistency are not guaranteed. The file contains private financial records.

Use `baselane-workflows review-transfers` to page through possible transfer pairs from a saved snapshot without connecting or sending the ledger through MCP. Check source completeness and verify each proposed match independently.

Use `compare_transaction_snapshots` or `baselane-workflows compare-transactions` to review added, removed, and changed rows between supplied snapshots. A missing row does not establish that it was deleted; snapshots may be incomplete or stale.

One general GraphQL mutation operation can contain multiple fields and partially succeed. For an uncertain operation, independently investigate every field before using `resolve_graphql_mutation_receipt` to record the user's verified conclusion and evidence, including a partial outcome if appropriate. Do not repeat fields already applied. A resolution is a user assertion; any separate action still needs a new intent, preview, and approval.

For uncertain retags, metadata changes, splits, or manual deletions, independently investigate before using `resolve_transaction_mutation_receipt`. The resolution is a user assertion; any later action still needs a fresh preview and approval. Use `list_transaction_mutation_resolutions` to inspect retained evidence.

For an uncertain cash transfer, independently investigate before recording a user conclusion with `record_cash_transfer_reconciliation`. A resolution is a user assertion, not proof of settlement. A separately approved identical transfer requires a distinct intent and a new preview; never use an intent to bypass unresolved uncertainty.

For uncertain manual entry creation, independently investigate before `resolve_manual_transaction_receipt`. A confirmed-absent entry can be newly previewed and approved, subject to a fresh duplicate check; the original digest remains blocked. Inspect archived evidence with `list_manual_transaction_resolutions`.

Use `review_live_duplicate_transactions`, `review_duplicate_transactions`, or `baselane-workflows review-duplicates` to find possible duplicate entries. Matching entries can be legitimate; verify evidence independently before taking action.

Use `list_cash_transfer_receipts` to find local transfer plans and confirmation tokens when recovering an interrupted workflow. The list is private and does not verify settlement or authorize a retry.

Use `list_manual_transaction_receipts` to recover local manual-entry proposals and statuses; older receipts may not contain proposals. Check the ledger independently before acting on an uncertain entry.

For website controls not covered by dedicated tools, use `list_browser_tabs` and select the intended tab, then inspect it with `inspect_browser_text`, `inspect_browser_controls`, `inspect_browser_form_state`, or `capture_browser_viewport`. Results may contain private or untrusted data. Use `scroll_browser_viewport` to reach off-screen controls, and refresh the inspection after the page changes. Use `prepare_browser_field`, `prepare_browser_click`, `prepare_browser_point_click`, `prepare_browser_key`, `prepare_browser_upload`, or `prepare_browser_multi_upload` for a specific action. Review the exact proposal, user intent, account and effect, obtain explicit approval, and apply the unchanged proposal and digest with `confirm=true`. Focus, key presses, field events, clicks and uploads can submit changes or move money. Check the corresponding private receipt and live state before retrying an uncertain result. After investigating an uncertain upload, the user can record a verified outcome and evidence with `resolve_browser_upload_receipt`; this is an assertion, not automatic verification. Investigate every file, including partial outcomes, before approving a later selection with a distinct `intent_id`. Do not repeat files already uploaded. For a separately approved repeat of a click or point click on the same snapshot, independently verify the previous result and use a distinct `intent_id`. An uncertain click receipt blocks repeats until the user records a verified conclusion and evidence with `resolve_browser_click_receipt`; this is an assertion, not automatic verification. For a separately approved repeat of a key on the same snapshot, independently verify the previous result and use a distinct `intent_id`. An uncertain key receipt blocks repeats until the user records a verified conclusion and evidence with `resolve_browser_key_receipt`; this is an assertion, not automatic verification. Never use a new intent to retry an uncertain action. Browser snapshots, receipts and screenshots do not prove an action's effect or cover all page state; consult the README for each tool's limits.

Use `list_browser_statements` to inspect currently displayed rows in an existing local Baselane statements tab. After the user approves a specific row, `download_browser_statement` requests its download using the returned fingerprint and `confirm=true`. Check the browser for the file; the tool cannot confirm completion.

For non-cash accruals and other manual accounting entries, use `prepare_manual_transaction`, get explicit approval of the exact proposal, then call `apply_manual_transaction` with its digest and `confirm=true`. Inspect `get_manual_transaction_receipt` and reconcile the ledger before any further action after an uncertain result.

To remove an erroneous unsplit manual entry, use `prepare_manual_transaction_deletion`, obtain explicit approval of the exact proposal, then call `apply_manual_transaction_deletion` with its digest and `confirm=true`. Check `get_retag_receipts` and the ledger if the result is uncertain.

To edit a transaction note or merchant name, use `prepare_live_transaction_metadata`, obtain approval of the exact proposal, then apply it with `apply_live_transaction_metadata`. Check the shared retag receipt and ledger after any uncertain result.

For a P&L review, use `prepare_live_profit_loss`, `prepare_saved_profit_loss`, or `prepare_profit_loss` with explicit category classifications and a single-currency assumption. Investigate unclassified rows, excluded transfers, incomplete splits and source completeness; the classified net is not a verified financial statement. For live and saved reports, a nonzero `reconciled_parents_without_child_pending_status` means older separately reconciled parent records did not support comparing every active child's pending status.

For Baselane's native cash-flow report, use `get_live_cash_flow_report` with the relevant Baselane filters; its results are distinct from the classification-based P&L review. Check the README for supported filter names and reconcile reports against the underlying ledger.

For rent collection, use `list_live_leases` with Baselane lease states and page through the results, `get_live_rent_invoice_summary` for status totals, and `list_live_rent_invoices` for invoices filtered by lease, invoice ID, or state. Lease pages can change between requests. The invoice query has no verified pagination or completeness guarantee and may need a narrower filter for large responses. Populated invoice reads and selected filters have been exercised against a live account; results may differ across accounts or as Baselane changes.

For a unit's leases, find its `propertyUnitId` in the lease records and use `review_live_unit_leases` with the relevant Baselane states, or `review_unit_leases` for supplied records. The review counts records without usable unit IDs separately and pages matching leases; it does not establish occupancy or overlapping terms. The live review fetches fresh records for each page, and selected states and incomplete source data can exclude leases.

For all lease pages at once, `list_all_live_leases` checks page lengths, total counts, and unique IDs. It cannot detect every concurrent change or guarantee a point-in-time snapshot. Multi-page collection has synthetic tests and was exercised against two populated live pages; use individual pages for large responses.

Use `list_live_active_tenants` to find active tenant profiles; names and contact details are private. Pass a profile ID as a string to `tenant_profile_id` on `list_live_leases` or `list_all_live_leases` to review that tenant's leases. Use `review_live_lease_expirations` for current leases with end dates in an inclusive date range; undated leases are counted separately, and renewal terms require independent review.

To archive a tenant, review the profile and associated leases, then use `prepare_tenant_archive` with its numeric ID. Obtain explicit approval of the exact proposal and digest before calling `apply_live_graphql_mutation` with `confirm=true`. The preview does not verify tenant status or the effects on leases. This mutation has not been submitted to a live account; investigate an uncertain outcome before further action.

For tax-center review, use `list_live_tax_forms` for form metadata, `list_live_tax_entities` for entities, and `list_live_unmapped_tax_accounts` for Baselane's external-account mapping review. These reads do not download forms or modify mappings, and availability depends on the account.

To retrieve a listed tax form, use `get_live_tax_form_pdf` to return its PDF or `save_live_tax_form_pdf` to write it to a new private local file without returning its contents. Tax forms contain sensitive personal and financial information; use the requested form ID and handle the result privately. Download availability and permissions depend on the account.

For rent invoice review, `list_live_rent_invoices` accepts optional lease, invoice, state, and date range filters. Dates refer to due dates by default; set `date_type` to `PAYMENT_DATE` to use payment dates. Due-date and payment-date filtering were each checked against populated records for one month; the list has no documented completeness guarantee.

Use `review_live_rent_payment_dates` to summarize date-bounded invoice records by payment month and property, or `review_rent_payment_dates` for supplied records. Optional gross amounts are invoice face amounts, not cash received or balances. Recorded dates do not prove settlement. The live review uses the checked payment-date collector and inherits its single-day size limit, exclusions, and completeness caveats.

Use `review_live_rent_due_dates` or `review_rent_due_dates` to review invoices by due date. For stable offline pages, use `save_live_rent_invoice_snapshot` with a new name and an inclusive due-date or payment-date range, then `review_saved_rent_invoice_snapshot`. List captures with `list_saved_rent_invoice_snapshots`. These private local records may be stale or incomplete. For aging, `review_saved_rent_invoice_aging` requires a due-date capture, explicit current states, and an as-of date within the captured range; older and undated invoices are excluded.

Use `compare_saved_rent_invoice_snapshots` to review added, removed, and changed invoices across captures with identical date type, range, lease, and state filters. Changes reflect captured records, not proof of payment or deletion. After explicit approval, `delete_saved_rent_invoice_snapshot` with `confirm=true` permanently deletes the named local capture.

Use `inspect_saved_rent_invoice_snapshot` to check a capture's range, filters, count, and capture times without returning invoice records. Scope metadata can still be private.

Use `export_saved_rent_invoice_snapshot_csv` with an absolute private output path to export all captured invoices offline for spreadsheet review. The file contains private information and is not a lossless backup.

Use `get_live_workspace` to check the selected workspace before live work. Its ID and name are private; the check does not bind or validate the identity of an existing state directory.

Use `review_live_rent_invoice_aging` for a current invoice-state review grouped by days past due, or `review_rent_invoice_aging` for supplied invoice records. Select the relevant Baselane state explicitly and check payments and hidden invoices independently. The live review rejects a mismatch between the reported invoice count and returned records, but a matching count does not establish completeness. For a large date-bounded review, provide `due_date_start` to split due-date windows when responses are oversized or contain fewer invoices than reported. An incomplete single day still fails; narrow it with a lease or state filter. Invoices due earlier and those without due dates are excluded. Current invoice states are used even for past as-of dates; the result is not historical aging or a balance owed. Live results have unverified completeness and response-size limits.

Pass `lease_id` to the live aging review when reviewing a single lease or narrowing an oversized day's invoices. Returned invoice lease IDs are checked, but filtering and completeness remain subject to Baselane's API behavior.

The aging review's `property_breakdown` counts all matched invoices by property and age bucket, regardless of the detail page. A `null` property ID groups invoices without a usable property ID. These counts are not balances owed.

Set `include_amounts=true` on either aging review to include gross invoice amounts by age bucket and property across all matching records. These are invoice face amounts, not balances owed: payments, credits, currency consistency, and current collectability are not verified. Missing, invalid, or inexact amounts fail the amount review.

Pass `property_id` to either aging review to page through one property's invoices and counts. Filtering happens locally after the live read, so it does not reduce the source response size; invoices without usable property IDs are excluded.

For external-account tax mappings, review current accounts and entities, then call `prepare_tax_account_mappings` with the selected numeric account and entity IDs and the entity's `BASELANE` or `CUSTOM` type. Obtain explicit approval of the entire returned proposal and digest before submitting it unchanged with `apply_live_graphql_mutation` and `confirm=true`. The preview does not verify selections, and this mutation has not been submitted to a live account. Investigate uncertain results before any further action.

To request a receipts package, first identify and review the transaction IDs, date range, and optional entity IDs with the user. Call `prepare_tax_receipts_package`, obtain explicit approval of the entire returned proposal and digest, then submit it unchanged through `apply_live_graphql_mutation` with `confirm=true`. Treat any returned package URL as private; the response does not verify its contents or download. This mutation has not been submitted to a live account. If the result is uncertain, investigate the receipt and Baselane state before any further action.

Alternatively, `prepare_saved_tax_receipts_package` selects posted transactions marked as having uploaded documents from a named snapshot and creates a package preview. It accepts a date range and optional property and category filters. Review every selected ID and any entity IDs: the snapshot may be stale or incomplete, document flags do not establish tax relevance, and split parents and children can both appear. Use the explicit-ID tool when the selection needs adjustment.

Use `run_live_graphql_query` for a single read-only GraphQL query when the dedicated tools do not expose a needed field. Limit requested data to what is needed and treat the response as private. Prefer dedicated approval workflows for changes. For other API changes, use `prepare_live_graphql_mutation`, obtain explicit approval of the entire proposal and digest, and submit that exact proposal with `apply_live_graphql_mutation`. Check the resulting state independently. If the result is uncertain, inspect `get_graphql_mutation_receipt` by digest, or use `list_graphql_mutation_receipts`, and check live state before any further action; identical digests are blocked, but equivalent requests and other tools are not deduplicated. A missing receipt does not prove that the action did not occur.

For a separately approved later action with an identical GraphQL payload, independently verify the earlier outcome and prepare a distinct `intent_id`. It is part of the approval and receipt, not the Baselane request. Never change the intent to retry an uncertain action.

For stable pagination over a large ledger, export once with `baselane-workflows export-transactions` and search the saved file using `baselane-workflows search-transactions`; `search_transaction_snapshot` also searches supplied rows offline. A saved snapshot may be incomplete or stale and contains private financial data.

MCP clients can alternatively call `save_live_transaction_snapshot` with a new name, list names using `list_saved_transaction_snapshots`, inspect counts and split-parent capture with `inspect_saved_transaction_snapshot`, and page through it with `search_saved_transaction_snapshot`. These files live in the private state directory and may become stale. Set `include_split_parents=true` when saving a snapshot intended for P&L so omitted split parents can be checked offline.

To create a spreadsheet for offline review, call `export_saved_transaction_snapshot_csv` with a snapshot name and a new absolute output path on the MCP server, or use `baselane-workflows snapshot-to-csv --ledger ledger.json --output /absolute/private/path/ledger.csv` for a local JSON snapshot. Both accept transaction search filters and export all matching rows without a row limit. The CSV contains private financial data, is spreadsheet-oriented rather than lossless, and excludes separately captured split-parent metadata; keep the original snapshot. Formula-like text is escaped and amounts remain numeric.

After explicit approval for the named file, `delete_saved_transaction_snapshot` with `confirm=true` permanently deletes that local snapshot. Other copies and Baselane transactions are unaffected.

Review named snapshots using `review_saved_transaction_tags`, `suggest_saved_transaction_tags`, `review_saved_duplicate_transactions`, and `find_saved_transfer_candidates`. Compare two names with `compare_saved_transaction_snapshots`; a missing row does not establish deletion. These reviews are offline and do not authorize changes.

For live-session setup, direct the user to run `baselane-session-setup` in their own terminal and configure their MCP client with the resulting paths. The optional `--from-browser` mode reloads one signed-in local Baselane tab, captures its headers, and verifies the session; ask the user to save any unsaved browser work first. Never ask them to paste session headers into the conversation.

For unattended refresh of an existing session, the setup command supports `--refresh --from-browser --non-interactive` when `BASELANE_EXPECTED_WORKSPACE_ID` is set in the process environment. It verifies the workspace and account query before replacing headers and keeps the existing state. Use a dedicated signed-in browser tab without unsaved work; each refresh reloads it. Workspace matching does not prove account ownership.

To check a signed-in local browser when the default `check_browser_session` is unverified, ask the user to save any unsaved work before calling it with `refresh=true`. This reloads a Baselane tab and temporarily observes its App Check header to run a fixed read-only query. It does not configure the separate connector session.
