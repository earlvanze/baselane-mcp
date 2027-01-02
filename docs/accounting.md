# Ledger review and manual accounting

[Baselane MCP README](../README.md#documentation) · [Offline workflows](#offline-workflows) · [Manual accounting entries](#manual-accounting-entries)

## Offline workflows

Supply a local CSV ledger export with the applicable columns. The review flags missing property or category values, duplicate or missing Baselane IDs, and invalid amounts. Some untagged rows may be valid; each finding requires human review. Parent and split rows are not aggregated.

For `review-ledger`, use the CSV headers `BaselaneId`, `Property`, `Category`,
and `Amount`.

```sh
baselane-workflows review-ledger --ledger /path/to/ledger.csv
baselane-workflows preview-accruals --ledger /path/to/ledger.csv --config /path/to/accruals.json --month 2026-02
```

The preview reads the ledger `Notes`, `Amount`, and `Property` columns and an operator-provided configuration like this synthetic example:

```json
{
  "posting_day": 28,
  "account": "Example account",
  "templates": [{
    "property": "Example property", "kind": "tax", "amount": "10.25",
    "label": "Tax Accrual", "category": "Taxes", "marker": "ACCRUAL",
    "effective_from_month": "2026-01", "effective_through_month": null
  }]
}
```

The output is JSON printed to standard output and can contain private financial information. Store it securely. Each supplied row must include `Notes`, `Amount`, and `Property`; notes can be text, null, or an object with a text field. The planner uses `marker|kind|property|month|amount` in ledger notes to identify existing entries, and stops on conflicting amounts, overlapping active templates, or an existing entry with a different marker for the same property and kind. An incomplete or stale export can still lead to an incomplete preview: reconcile against current records before any separate posting. It does not create ledger entries or transfer funds.

## Manual accounting entries

`prepare_manual_transaction` creates an exact preview of a non-cash manual entry, such as an accrual. Supply a signed decimal amount, date, property and category IDs, merchant name, note, and supporting evidence. Review the proposal and approve it explicitly before calling `apply_manual_transaction` with the unchanged proposal, digest, and `confirm=true`. The bank account is always unset; this does not transfer money.

Optional `unit_id` and `entity_id` fields can be included in the preview; the entity ID must be a positive GraphQL integer. The server sends these fields and verifies requested values in the readback. The existing duplicate check deliberately ignores unit and entity, so an otherwise matching entry can block creation even if those IDs differ. These optional fields have synthetic tests and their transaction read fields were accepted by a live read-only query; creation with them has not been tested live.

`prepare_monthly_accrual_entries` connects the offline monthly accrual planner to that manual-entry workflow. Supply the planner config and ledger rows, month, evidence, and maps from each planned property name and category name to Baselane IDs. For a subcategory, the category-map key is `Category / Sub-category`. The result contains one ordinary manual-entry proposal and digest per missing accrual; review the mapping and each proposal, and approve each entry separately before applying it. This tool neither reads the live ledger nor creates entries. Incomplete or stale input can produce incorrect previews, so reconcile the source ledger and mappings first. Its behavior has synthetic tests; this composition has not been validated with live entry creation.

The server checks visible transactions for a matching manual entry, records a durable submission receipt before sending, and reads back the created entry. Duplicate checks cover visible, non-deleted transactions and can miss entries outside that scope; review your books independently. Matching amounts, dates, property, category and merchant are treated as the same entry even if notes differ. A timeout or failed readback leaves the outcome uncertain: inspect `get_manual_transaction_receipt` and the ledger before taking further action. Never bypass an uncertain receipt by altering an entry. Preserve the private state directory across restarts. These operations have synthetic tests but have not been validated against a live account.

To remove an erroneous manual entry, call `prepare_manual_transaction_deletion` with its ID and evidence, review the entire returned entry, and explicitly approve that exact proposal before `apply_manual_transaction_deletion` with its digest and `confirm=true`. Only unsplit, non-bank manual entries without split history are accepted. The server rereads the entry, records a receipt, marks it deleted, and checks its readback. This shares the retag receipts and lock: inspect `get_retag_receipts` and the live ledger after an uncertain result. The workflow has synthetic tests and has not been validated with a live deletion in this release.

`list_manual_transaction_receipts` helps recover interrupted entries without the original conversation. New receipts retain the full approved proposal, including its note and evidence, in the private state directory. Older receipts remain visible but have a null proposal because they did not store it. Receipt listings contain private financial information and do not query Baselane or authorize another submission.

`get_manual_transaction_receipt` looks up the exact proposal and digest. If a later attempt replaced its current receipt, it returns the archived resolution and evidence; an unattempted proposal reports `not_found` even if another proposal has the same entry key. Review the receipt listing and ledger before any new submission.

After independently investigating an uncertain manual creation, use `resolve_manual_transaction_receipt` with the entry key and digest from the receipt, a `verified_created` or `verified_not_created` conclusion, evidence, and explicit confirmation. This local record is a user assertion, not automatic verification. A confirmed-created entry remains blocked; a confirmed-absent entry permits a newly previewed and approved proposal with a different digest, subject to a fresh duplicate check. The original digest stays blocked. Use `list_manual_transaction_resolutions` to inspect archived proposals and evidence after later attempts. These records contain private information.
