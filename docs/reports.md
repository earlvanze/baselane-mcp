# Reports and tax documents

[Baselane MCP README](../README.md#documentation) · [Profit and loss](#profit-and-loss-review) · [Cash flow and tax documents](#cash-flow-and-tax-documents) · [Tax account mappings and receipts](#tax-account-mappings-and-receipts)

## Profit and loss review

`prepare_live_profit_loss` reads the visible, non-deleted transaction snapshot; `prepare_profit_loss` accepts caller-supplied rows in the same Baselane GraphQL format. Supply inclusive start and end dates, an assumed three-letter currency, and a mapping from category IDs to `income`, `expense`, or `exclude`. Use `list_live_categories` to discover IDs and review the classification of transfers, principal, and other non-operating activity. A property ID is optional. Manual entries are included and pending transactions excluded by default; both choices are configurable.

To review a named snapshot without another live request, save it with `save_live_transaction_snapshot(name, include_split_parents=true)` and call `prepare_saved_profit_loss` with that name and the same reporting arguments. Capturing split parents adds live reads when needed. Older snapshots or snapshots saved without parents can still report unsplit transactions, but a report stops if it needs missing split data; save a new snapshot with split parents and retry. Saved data may be stale and remains private financial data.

When a split touches the reporting period, the live report checks all of its visible allocations across the snapshot, including allocations dated outside the period. If its parent is omitted, the report reads it and verifies its active child list, including pending status. Older saved parent records may lack child pending status, so that comparison is unavailable for those records; the report counts them in `reconciled_parents_without_child_pending_status`. Save a new snapshot to include that comparison. Verified parents are used for reconciliation only and are not counted in report totals. Missing, changed, or unbalanced splits affecting the period stop the report; reconcile the ledger and retry. Splits entirely outside the period are not validated. Additional parent reads can take time on large ledgers.

A report was generated from a live read-only transaction snapshot with an empty classification map. This verifies that the read and report completed for that session; it does not validate classifications, totals against Baselane, or every split scenario.

Transaction dates must be valid dates or timestamps. For timestamps, the report uses the calendar date stated in the ledger without timezone conversion, matching the live transaction filters.

For split allocations, the manual-entry filter uses the parent's `isManual` value: Baselane may mark an allocation manual even when its parent is a bank-sourced transaction.

Amounts retain their ledger signs, so income plus signed expenses is the classified net. Excluded and unclassified amounts are displayed separately with transaction IDs; any unclassified rows require review even when their net is zero. Split parents are omitted only when all visible children are present, match the parent's pending status, and sum to the parent; each allocation uses its own date. Incomplete splits stop the report instead of guessing. Live reports can stop if Baselane hides part of a split. The source query excludes hidden and deleted rows, and pagination checks cannot guarantee a point-in-time snapshot. The currency and classification are user assertions, not verified account properties. Reconcile results against Baselane and your accounting policy; this is a review aid, not a financial statement.

Run the same P&L review locally against a saved snapshot, without sending the ledger through the MCP conversation. Create a JSON object mapping category IDs to `income`, `expense`, or `exclude`, then run:

```sh
baselane-workflows profit-loss --ledger /private/ledger.json --classifications /private/categories.json --start-date 2026-01-01 --end-date 2026-01-31 --currency USD
```

Optional `--property-id`, `--exclude-manual`, and `--include-pending` flags control the report. The output is JSON on standard output and includes transaction IDs; protect it as financial data. The command cannot establish that an exported snapshot is complete or current. The P&L review assumptions and split checks described above still apply.

## Cash flow and tax documents

With a configured live session, `get_live_cash_flow_report` reads Baselane's native cash-flow report. Pass a `filters` object using Baselane's filter names: `from`, `to`, `propertyId`, `unitId`, `tagId`, `uncategorized`, `entityIds`, and `untagged`. Baselane validates filter values. This native report is separate from the classification-based profit-and-loss review described above.

`list_live_tax_forms` returns tax form metadata. To retrieve a listed document, pass its `id` as a string to `get_live_tax_form_pdf`; the response contains the PDF as base64 and therefore includes private tax information. Alternatively, `save_live_tax_form_pdf` saves the PDF to a new private file on the server and returns its path and size without returning its contents. Give it an absolute path in a private directory; it refuses to overwrite an existing file. Downloads are limited to 5 MB. The download flow follows Baselane's application request and has been exercised against a live document; the file-saving tool has synthetic tests. Availability depends on the account and its permissions. `list_live_leases` returns a page for the requested Baselane lease states (for example, `['SCHEDULED']`); use `total_count`, `page`, and `page_size` to request subsequent pages. Results can change between pages. `get_live_rent_invoice_summary` returns Baselane's invoice status totals and failed payout summaries. These four read-only inventory and summary operations have been exercised against a live session; available data and permissions depend on the account.

## Tax account mappings and receipts

`list_live_tax_entities` lists tax entities, and `list_live_unmapped_tax_accounts` reads Baselane's external-account mapping review, including the tax year and any deadline returned by Baselane. These read-only queries have been exercised against a live session; availability depends on account permissions and Baselane feature availability. They do not create entities or change account mappings.

`prepare_tax_account_mappings` previews links from external accounts to tax entities. Supply mappings with integer `externalBankAccountId` and `taxEntityId`, and `taxEntityMappingType` of `BASELANE` or `CUSTOM` as returned by the tax entity listing. Review the current accounts and entities, the complete proposal, and its digest; after explicit approval, submit the unchanged proposal through `apply_live_graphql_mutation` with `confirm=true`. The preview does not verify that selections are current or complete. The request follows the app's mapping format and has synthetic tests; it has not been submitted to a live account.

`prepare_tax_receipts_package` builds a preview for Baselane's receipts-package request with explicit transaction IDs, date range, and optional entity IDs. It does not retrieve the IDs or verify that the selections are complete. Review the exact proposal, obtain approval, then submit it with `apply_live_graphql_mutation` using the unchanged proposal and digest and `confirm=true`. The response can contain a private package URL; protect it like the financial documents it grants access to. A successful response does not verify the package's contents or download. This mutation is based on the app's request and has synthetic tests; it has not been submitted to a live account.

Alternatively, `prepare_saved_tax_receipts_package` selects all posted transactions marked as having an uploaded document in a named saved snapshot for an inclusive date range, optionally restricted to a property and category. It creates the same reviewable proposal and includes the selected IDs; it does not impose a 500-row search-page limit. The saved snapshot can be stale or incomplete. Uploaded-document flags do not establish tax relevance, document contents, or association with the optional entity IDs. Split parents and children may both be selected. Review the IDs and filters, including entity IDs, before approval; use the explicit-ID tool if the selection needs adjustment. This workflow has synthetic tests and has not been submitted live; Baselane may impose request-size or transaction-count limits.

See [rent and leases](rent-and-leases.md) for invoice and lease reports.
