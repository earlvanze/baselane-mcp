# Baselane MCP

A safety-first starting point for a Baselane Model Context Protocol server. It provides offline ledger review and accrual planning, and does not connect to Baselane or modify financial records. The package includes a reusable pagination consistency check adapted from `lofty-cpai-core`.

## Install and run

Requires Python 3.11 or newer.

```sh
python -m pip install .
baselane-mcp
```

Configure your MCP client to launch `baselane-mcp` over standard input/output. The MCP tools `review_ledger` and `preview_monthly_accruals` work with caller-supplied rows. `get_auth_status` reports that no connector is configured. Authentication, ledger and statement exports, transaction splitting, and P&L operations are not yet implemented.

## Offline workflows

Supply a local CSV ledger export with the applicable columns. The review flags missing property or category values, duplicate or missing Baselane IDs, and invalid amounts. Some untagged rows may be valid; each finding requires human review. Parent and split rows are not aggregated.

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

The output is JSON printed to standard output and can contain private financial information. Store it securely. The planner uses `marker|kind|property|month|amount` in ledger notes to identify existing entries, and stops on conflicting amounts or overlapping active templates. An incomplete or stale export can still lead to an incomplete preview: reconcile against current records before any separate posting. It does not create ledger entries or transfer funds.

## Funds and transaction review tools

These MCP tools accept caller-supplied data and perform no network requests:

- `estimate_bank_balance` rolls an end-of-day account snapshot forward or backward using uniquely identified posted movements. The caller must explicitly assert that the movement list is complete; the tool cannot verify that assertion or determine account ownership.
- `find_transfer_candidates` suggests opposite-account, equal-and-opposite entries within a chosen date window. A candidate is not proof of a transfer, and one entry may have multiple candidates. Verify account ownership, references and source evidence before any action.
- `preview_property_retag` creates a property-only proposal tied to the current transaction ID, date, amount, account, existing property and stated evidence. Its SHA-256 digest identifies the proposal; it is not authorization or proof that the supplied data is current. No apply operation is included.
- `build_transactions_query` constructs a fixed, paginated, read-only GraphQL request for integration with an operator-controlled connector. It does not execute the request or handle credentials. Schema compatibility can change, and consumers must check pagination and GraphQL errors.

### Connector integration for property retagging

`baselane_mcp.retag` provides a guarded live property-retag workflow for developers integrating a connector. `preview` reads the current transaction and produces a digest. `apply` rereads it, requires the identical digest, records an `applying` receipt before issuing a single `updateTransactions` mutation, and checks the updated transaction afterwards. A timeout, malformed response or failed readback raises `UncertainWrite`; reconcile the live transaction before any retry.

This is an integration library, not an enabled MCP mutation tool: the application must provide an authenticated connector, transaction-scoped cross-process locking, durable receipts that reject an already applying or uncertain transaction, and a user confirmation bound to the exact preview. The repository does not yet supply those components or a live transfer workflow. Never treat a preview digest alone as user approval. Test the connector and current Baselane schema before use.

## Safety and privacy

The former script wrappers were removed because their arguments did not reliably match the underlying scripts and some could modify live financial data. A future connector must authenticate through an operator-controlled session, isolate operators, protect credentials and financial records, and provide tested preview, explicit authorization, and readback for any financial mutation. The pagination helper rejects changes in reported totals, missing or duplicate IDs, and incomplete pages; it cannot detect every concurrent change to a live ledger.

Do not commit operator profiles, addresses, account identifiers, credentials, exports, or browser session data. Use synthetic fixtures. Run the privacy check with an operator-specific denylist stored outside this repository:

```sh
SCRUB_DENYLIST_FILE=/path/outside/repository/denylist.txt python tools/scrub_gate.py
```

Each nonempty, non-comment line in the denylist is a private term. The generic scanner is heuristic, so review every change and file name as well. Git history can retain previously committed data even after files are removed from the current tree.

## Development

```sh
python -m unittest discover -s tests
```

This project is independent of Baselane and is not an official Baselane product.
