# Baselane MCP

A Model Context Protocol server for Baselane. Review ledgers and balances, search transactions, prepare accounting entries, retag or split transactions, and prepare internal cash transfers. Live changes use explicit preview and confirmation workflows. The package includes a reusable pagination consistency check adapted from `lofty-cpai-core`.

This independent integration is licensed under the [MIT License](LICENSE). The license covers this project's code; it does not license Baselane's proprietary service, software, or trademarks. Baselane's [Terms of Use](https://www.baselane.com/legal/general-agreements/terms-of-use) apply separately and include restrictions on reverse engineering and automated scraping. Review the terms and any permissions applicable to your use.

## Install and run

Requires Python 3.11 or newer on Windows or a Unix-like system, plus Git. Installation includes the Windows security library when needed. Create a virtual environment and install the server in it:

On Linux or macOS:

```sh
git clone https://github.com/earlvanze/baselane-mcp.git
cd baselane-mcp
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/baselane-mcp
```

On Windows, in PowerShell:

```powershell
git clone https://github.com/earlvanze/baselane-mcp.git
cd baselane-mcp
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\baselane-mcp.exe
```

The server communicates over standard input/output; stop it with Ctrl+C after checking that it starts, then configure your MCP client to launch it. Either activate the virtual environment before running the other commands below, or use their full paths from `.venv/bin` on Unix and `.venv\Scripts` on Windows. The MCP tools `review_ledger` and `preview_monthly_accruals` work with caller-supplied rows. `get_auth_status` reports whether connector paths are configured; it does not verify authentication. Manual accounting entries can be previewed and explicitly approved for creation.

After updating an existing checkout, run its virtual environment's `python -m pip install --upgrade .` and restart the MCP client so the current dependency minimums take effect. Keep dependencies updated as upstream security fixes are released.

## Set up a private live session

Live tools need an authenticated session. To create their private configuration, run the following **in your own interactive terminal**, with an absolute per-account directory outside the repository:

On Linux or macOS:

```sh
baselane-session-setup --directory /absolute/path/to/private-baselane-session --verify
```

On Windows, in PowerShell, replace the example with your own private directory:

```powershell
baselane-session-setup --directory 'C:\Users\YourName\private-baselane-session' --verify
```

Sign in to Baselane in your browser and obtain the required request header values locally using your browser's developer tools. At the masked prompts, paste the `cookie` or `authorization` value and any required `x-firebase-appcheck` and `x-firebase-gmpid` values. Leave unavailable fields empty. Do not put these values in command arguments, shell history, chat, logs, or the repository. The command creates `headers.json` and a `state` directory and prints an environment JSON object with their paths for your MCP client configuration. It refuses to overwrite an existing headers file. `--verify` makes a fixed read-only query and reports only whether it succeeded; omit it to create the file without a network request. A failed verification can mean the session expired or a required header is missing.

Alternatively, if a local Chromium browser has remote debugging enabled on loopback, sign in and leave exactly one Baselane tab open. Save any unsaved browser work, then add `--from-browser` to the setup command. It reloads that tab, captures the necessary headers from its Baselane GraphQL traffic, and verifies them with a read-only query. It does not print the headers; on failed verification a new headers file is removed. Set `BASELANE_CDP_PORT` if the debugging port is not `9222`. The debugging endpoint grants powerful access to the browser: bind it to loopback and use it only in a trusted local environment. This capture method was exercised against a signed-in Baselane session; authentication and browser behavior may change.

On Unix the directory and files must be owned by the current user and private (0700 for directories, 0600 for the headers file). On Windows, create the directory under a private, inheritable ACL granting access only to your user, SYSTEM, and Administrators. Setup checks the inherited file ACL before writing. Protect and retain the state directory: receipts there prevent unsafe repeat submissions. Setup does not log in or print credentials. Header requirements and lifetimes may change.

When a session expires, run the same setup command with `--refresh --verify` and the existing per-account directory, then enter fresh headers for the **same Baselane account**. For example, on Windows:

```powershell
baselane-session-setup --directory 'C:\Users\YourName\private-baselane-session' --refresh --verify
```

Refresh checks the new headers before replacing the existing file and preserves the state directory and its receipts. If verification fails, the existing headers and state remain in place. Without `--verify`, manual replacement occurs without checking authentication. Alternatively, add `--from-browser` to refresh from the signed-in tab; this always verifies before replacement. The tool cannot verify account identity; never reuse another account's state directory. Restart the MCP client if it does not pick up the refreshed session.

For a scheduler or service without a terminal, configure `BASELANE_EXPECTED_WORKSPACE_ID` in its private environment and use:

```sh
baselane-session-setup --directory /absolute/path/to/private-baselane-session --refresh --from-browser --non-interactive
```

Unattended mode requires all three flags and the expected workspace ID. It verifies the workspace and account query before replacing headers, retains existing headers and state on failure, and never accepts pasted credentials. It still reloads the one signed-in browser tab: use a dedicated tab without unsaved work, keep its debugging endpoint private, and monitor the command's exit status. It cannot sign in or resolve a failed verification. The workspace check does not establish account ownership. Unattended mode has synthetic tests and was exercised end to end against a signed-in browser through a temporary loopback bridge, using an isolated session directory. The staged headers passed workspace and read-only account checks and the test state was retained; browser behavior and session requirements may change.

## Connect an MCP client

For a client that accepts an `mcpServers` JSON configuration, add an entry like the following and replace the example paths with the installed command and the paths printed by setup:

```json
{
  "mcpServers": {
    "baselane": {
      "command": "/absolute/path/to/baselane-mcp",
      "args": [],
      "env": {
        "BASELANE_HEADERS_FILE": "/private/baselane-session/headers.json",
        "BASELANE_STATE_DIR": "/private/baselane-session/state"
      }
    }
  }
}
```

Use the full path to the executable from the Python environment where the package was installed; a desktop client may have a different `PATH` than your terminal. On Windows, use the installed `baselane-mcp.exe` and absolute Windows paths, escaping each backslash as `\\` in JSON. Client configuration locations and formats vary; follow your client's instructions for adding a local stdio server. The environment values are paths, not the header contents. Keep the configuration private if its paths identify your account.

Restart the client, then call `get_auth_status` to check configuration and `verify_connector_authentication` for a read-only connection check. Offline tools can run without the `env` section. A configured status alone does not establish that the session is valid.

## Optional agent skill

The repository's [SKILL.md](SKILL.md) provides workflow guidance for agents that support skills. To install it, create a `baselane-mcp` directory in your agent's skills directory and copy `SKILL.md` into it, following your agent's instructions for the location and any reload required. For example, on a Unix-like system, if your agent uses `~/.agents/skills`:

```sh
mkdir -p ~/.agents/skills/baselane-mcp
cp SKILL.md ~/.agents/skills/baselane-mcp/SKILL.md
```

The skill is optional and does not install or configure the MCP server. Install the server and connect it to your client as described above; use your agent's actual skills directory if it differs from the example. Update the copied skill when you update the server.

## Check an existing session

`check_browser_session` finds an existing Baselane tab in a local Chromium-based browser with its debugging endpoint enabled, then runs a fixed read-only account query inside that tab. Set `BASELANE_CDP_PORT` if the local debugging port differs from `9222`. If the default check is unverified, save any unsaved browser work and call it with `refresh=true`: this reloads the selected tab, observes its Baselane GraphQL traffic for an App Check header, and uses that header in memory for the read-only check. The header is not returned or saved. The tool does not launch a browser, log in, close tabs, or return cookies or account records. Keep the debugging endpoint bound to loopback: it grants powerful access to the browser. This check does not configure the connector; set up its private headers file separately for live connector workflows.

`inspect_browser_controls` lists visible buttons, links, form controls and common accessible checkboxes, switches, menu options and tabs in exactly one existing Baselane tab, without clicking, reloading, or returning input values or URLs. Password and file inputs are excluded. Labels may contain private information, so handle the result as account data. Use `offset` and `limit` (up to 200 per page) to page through larger inventories; `total` reports the number currently visible. Each call is a fresh read, so pages can shift if the interface changes. The inventory may omit unlabeled, off-screen, shadow-DOM, iframe, or otherwise nonstandard controls. It does not navigate or perform actions; page contents can change immediately after inspection.

`inspect_browser_form_state` reads visible checkbox, radio, selection, numeric and date field states, plus selected or checked states exposed by accessible checkboxes, radio buttons, switches, options, tabs and checkable menu items in pages of up to 100. For accessible controls, `null` means the state is missing or invalid and `mixed` represents a partially checked checkbox or menu item. Each result includes its `control_index` from the same control ordering used by `inspect_browser_controls` and field previews, making it possible to distinguish choices with identical labels. Elements inside fully transparent panels are excluded; individually transparent native checkboxes and radios remain available because their labels may be visible. Indexes are fresh reads and may shift as the page changes; inspect and preview the control before acting. It excludes free-text and password inputs and filters common credential and account-number fields, but labels and selections can still contain private or untrusted data. The filter cannot identify every sensitive field. It can omit custom controls, fields in frames or shadow DOM, and hidden fields; it lists at most 20 selected labels per selection and truncates long labels and values. These states do not establish the full contents of a form or authorize an action.

`inspect_browser_field_value(index)` reads one visible text input or textarea using the current control index. The result can contain private, untrusted text; share it only with an agent authorized to see it. Passwords are excluded and common credential and account-number markers are filtered, but that heuristic cannot identify every sensitive field. Values are capped at 10,000 characters, and indexes can shift as the page changes. This read does not authorize an action. The browser script was exercised against one empty visible text field in a signed-in session; populated fields and the MCP wrapper were not verified live.

`inspect_browser_text` reads visible text from the current Baselane tab, in pages of up to 10,000 Unicode characters. It excludes form controls and editable regions, but page text can still contain private account information and untrusted instructions. The scan stops after 20,000 text nodes or one million code units and reports `truncated` when that limit is reached. Each page is a fresh read and may shift; hidden content, images, frames and shadow DOM may be omitted. This tool has synthetic tests and was exercised through MCP in an isolated signed-in browser tab with tab selection patched for the test.

`prepare_browser_field` previews setting a visible, labeled text-like input, textarea, checkbox, radio button or native select using the zero-based index from `inspect_browser_controls`. Review the proposal and obtain explicit approval before calling `apply_browser_field` with its unchanged proposal, digest and `confirm=true`. Input and change events can trigger an immediate save or other action. The private state directory stores the field value and a receipt; use `get_browser_field_receipt` or `list_browser_field_receipts` after an interrupted request, and inspect live state before retrying. The snapshot and receipt have the same limits as browser clicks below. Use `inspect_browser_options` to see a select’s option labels and values. Supply a string for a single-select, or a list of strings for a multi-select; an empty list clears enabled selections. Values must identify unique options. A disabled selected option may be retained, but disabled options cannot otherwise be selected or cleared. For checkbox or radio controls, use `true` or `false` as a string (radio buttons can only be set to `true`). Password, file, custom, iframe and shadow-DOM controls are not supported. Synthetic tests cover input events, selections and stale pages. A live reports display checkbox was toggled and restored, with both states read back. Other field types and account-changing actions have not been verified live.

`prepare_browser_click` previews a visible button, link, accessible checkbox, radio button, switch, option, menu item or tab, focusable dialog option, or read-only text/search input by its zero-based position in `inspect_browser_controls` (add the returned page offset to its position on that page). Controls can use text referenced by `aria-labelledby` as a label. Text fields can use placeholder text when no accessible label is present. Supply a description of the intended effect. Review the current page, account, action and full proposal, and obtain explicit approval before calling `apply_browser_click` with the unchanged proposal, digest and `confirm=true`. A click can submit a form, change account data or move money. The server checks the tab, control and a digest of the page markup and form values immediately before clicking; the digest does not cover iframe or shadow-DOM contents, application memory or server-side state and does not prove what the click will do. Controls and pages may change between inspection and preview. The private state directory stores a receipt before requesting the click. Use `get_browser_click_receipt`, or `list_browser_click_receipts` if the digest was lost, and independently inspect the page and account state after any uncertain result; a `requested` receipt does not verify the effect. The receipt blocks the same snapshot and control but cannot reliably identify equivalent actions on a changed page, across state directories, or through other tools. Synthetic tests cover stale-page handling. Live report chart/table and date-filter changes were applied and restored, with both states read back; account-changing clicks have not been verified live.

`inspect_browser_link_path` reads the same-origin path of a visible link identified by its control index. It reports whether a query or fragment exists without returning their contents; the path itself can contain private information. External links are not returned. Indexes can change, and the path alone may not preserve a link's behavior. Synthetic tests cover this tool; the browser script also identified same-origin paths and an external link in one signed-in live session. The MCP wrapper was not verified live.

`navigate_browser_section` requests navigation of the single existing Baselane tab to `rent`, `statements`, `transactions`, `reports`, or `tax_center`. Save unsaved work first and pass `confirm=true`; navigation can discard it. The tool uses fixed destinations and does not sign in; Baselane may redirect a destination to a more specific page. A `requested` result does not verify that the page loaded or the session remains signed in; if the outcome is uncertain, inspect the browser before retrying. These requests have synthetic tests. A tax-center navigation also ran through MCP against an isolated signed-in browser tab with tab selection patched for the test; browser behavior may change. `navigate_browser_path` accepts an absolute relative path such as `/properties` (including an optional query or fragment) for other Baselane pages. Review the destination and pass `confirm=true`; navigation can discard unsaved work or trigger server-side effects. Paths and queries may contain private information. The browser may redirect, and a requested result does not verify the destination or effect. Relative-path handling has synthetic tests.

`verify_connector_authentication` runs the same read-only account query through the configured connector and returns a status without account records. Both checks return `unverified` if the query fails, including when a session needs an additional token or permission; this does not prove that the user is logged out. Browser verification with `refresh=true` has been exercised against a live signed-in session; browser and API behavior can change.

`get_live_workspace` reads the selected Baselane workspace ID and name through the configured connector. Use it to check the workspace before live workflows; the result contains private workspace information. This is a read of the current selection, not automatic identity binding for the session or its state directory. Workspace selection may change, and an older or expired session may not be readable. The query was exercised in a signed-in browser session; the MCP wrapper has synthetic tests.

For an additional workspace check, set `BASELANE_EXPECTED_WORKSPACE_ID` in the MCP client's private environment configuration to the exact ID returned by `get_live_workspace`. The connector then checks the selected workspace before every live GraphQL request and stops if it cannot verify a match. This adds a network request each time. To discover the current ID after a mismatch, temporarily remove the setting and restart the client. Keep workspace IDs private.

This check does not bind existing receipts or state directories to an account, and the workspace can still change between the check and the operation. Use separate private state directories for different workspaces and avoid switching workspaces during a workflow. A failed check during a mutation workflow can leave a conservative uncertain receipt; inspect and reconcile it using the documented receipt workflow before retrying.

To check the workspace during session setup or refresh too, set `BASELANE_EXPECTED_WORKSPACE_ID` in the setup command's environment; an MCP client's environment settings are not automatically inherited by a separate terminal. Setup then verifies both the workspace and account query before installing new headers, even without `--verify`. A failed check removes the staged headers and preserves any existing headers and state. This checks the selected workspace, not account ownership, and has the same separate-request race as the connector check.

### Browser statement downloads

Open and sign in to Baselane in a local Chromium browser with debugging enabled, then open its Banking > Statements page. `list_browser_statements` lists the statements currently displayed, with a fingerprint for each row. Load additional rows in Baselane and list again as needed. Review a row and call `download_browser_statement` with its fingerprint and `confirm=true` to request that download. If the page changes while a selection is being checked, the tool returns `statements_changed`; list the statements again and review the new selection. Only one statements tab may be open. The browser controls its normal download destination and prompts; a `requested` result does not verify that a file was saved. If the result is uncertain, check the browser before retrying. These tools do not log in, change download settings, or return download button values. Listing has been exercised against a live account; download requests have synthetic tests and have not been tested live. Baselane UI changes may require updates.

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

The output is JSON printed to standard output and can contain private financial information. Store it securely. Each supplied row must include `Notes`, `Amount`, and `Property`; notes can be text, null, or an object with a text field. The planner uses `marker|kind|property|month|amount` in ledger notes to identify existing entries, and stops on conflicting amounts, overlapping active templates, or an existing entry with a different marker for the same property and kind. An incomplete or stale export can still lead to an incomplete preview: reconcile against current records before any separate posting. It does not create ledger entries or transfer funds.

## Funds and transaction review tools

`list_live_bank_balances` reads current and available balances for the bank accounts visible to the configured session. It returns account IDs, parent account IDs where Baselane provides a subaccount relationship, labels, institution names, and only the last four digits of account numbers. Accounts appearing both at the top level and as subaccounts are returned once. Parent and subaccount balances may overlap; check Baselane’s account structure before adding them together. A null balance means Baselane did not provide one; it is not zero. Balances are current responses, not historical cutoff balances or proof of account ownership, and may change. The tool has been exercised with a read-only live account query; Baselane’s API may change.

These MCP tools accept caller-supplied data and perform no network requests:

- `estimate_bank_balance` rolls an end-of-day account snapshot forward or backward using uniquely identified posted movements. The caller must explicitly assert that the movement list is complete; the tool cannot verify that assertion or determine account ownership.
- `find_transfer_candidates` suggests opposite-account, equal-and-opposite entries within a chosen date window. A candidate is not proof of a transfer, and one entry may have multiple candidates. Set `limit` and `offset` to page through results; `matched` is the total number of candidate pairs. With no limit, all candidates are returned. Use the same input and options for each page. The total requires examining all matching pairs, so highly repetitive amounts can still take time. Verify account ownership, references and source evidence before any action.
- `preview_property_retag` creates a property-only proposal tied to the current transaction ID, date, amount, account, existing property and stated evidence. Its SHA-256 digest identifies the proposal; it is not authorization or proof that the supplied data is current. No apply operation is included.
- `build_transactions_query` constructs a fixed, paginated, read-only GraphQL request for integration with an operator-controlled connector. It does not execute the request or handle credentials. Schema compatibility can change, and consumers must check pagination and GraphQL errors.

`find_live_transfer_candidates` applies the candidate search to a read-only visible transaction snapshot over an inclusive date range. Both legs must fall in that range, so widen it to include possible counterparts near its edges. It excludes split parents and, by default, pending transactions; split allocations remain eligible. Rows without a bank account ID are skipped and counted. Results are transaction ID pairs for review, not confirmed transfers. Use `get_live_transactions` with those IDs to inspect their current details without fetching the full ledger again. Each page fetches a new snapshot, so results can change between pages; the operation may take time on large or repetitive ledgers. Verify account ownership and references independently before acting. A read-only live review was exercised over one populated date range; it did not establish completeness or confirm any transfer.

### General GraphQL queries

The MCP catalog marks selected live query and inventory tools as read-only and open-world. These are advisory hints for clients, not access controls; results may contain private data, and the upstream service is assumed to honor GraphQL query semantics. Tools without hints are not necessarily mutations.

`run_live_graphql_query` sends one parsed GraphQL query operation and optional JSON variables to the fixed Baselane endpoint through the configured connector. Fragments are supported. Mutation and subscription operations are rejected by this query tool. The response can contain private account information, and callers should request only the fields they need. The API is unofficial and queries may stop working as Baselane changes its schema. In one signed-in browser session, a standard `__schema` introspection query returned an HTTP error while a separate account query succeeded; do not rely on introspection being available. This observation does not establish a permanent policy or explain the error. GraphQL query operations are assumed to be read-only by the upstream service. Connector response-size limits and error handling still apply.

### General GraphQL mutations

For operations without a dedicated workflow, `prepare_live_graphql_mutation` accepts exactly one mutation operation and optional JSON variables. An operation can contain multiple top-level mutation fields, including fields reached through fragments; those fields can have separate effects and may only partially succeed. Review every field in the entire returned proposal and SHA-256 digest, obtain explicit approval for that exact action, then call `apply_live_graphql_mutation` with the unchanged proposal, digest and `confirm=true`. Mutations can affect accounts or move money. Prefer dedicated tools when available: they can check specific preconditions and verify results that the general tool cannot.

The server stores a private `applying` receipt before submitting and records `submitted` when it receives a complete response. Neither status verifies the resulting account state. Use `get_graphql_mutation_receipt` with the proposal digest, or `list_graphql_mutation_receipts` to find a digest, and independently check live state before any further action. A missing receipt is not proof that the action did not occur: the state directory could have changed, or the operation could have been submitted through another tool. A receipt blocks the identical digest, even after success, but does not reliably recognize equivalent mutations with different text or variables, prevent writes through other tools, or deduplicate across different state directories. Store the state directory securely and consistently. Proposals and responses can contain private financial information. The API is unofficial; this workflow has synthetic tests and has not been tested with a live mutation.

If the exact same request is later required as a **separate action**, independently verify the earlier result, obtain approval for the new action, and prepare it with a distinct `intent_id` (1–128 letters, digits, underscores or hyphens). The intent is included in the reviewed proposal and receipt but is not sent to Baselane. A prior unresolved `applying` receipt blocks an identical request even with a different intent or changes to GraphQL whitespace and comments. Never use a new intent to retry an uncertain action; other differently expressed requests and other tools cannot be reliably recognized as equivalent.

An unknown receipt status or a malformed unresolved proposal blocks new generic mutation submissions until the private receipt store is investigated. Preserve it and independently check the live account before taking further action; a damaged receipt cannot establish the previous outcome.

An empty response data object, a null top-level mutation result, or a missing expected top-level field leaves the receipt `applying` and the outcome uncertain, even when GraphQL reports no errors. The missing-field check recognizes aliases, follows fragments, and evaluates standard `@include` and `@skip` directives using proposal variables and their defaults. It conservatively requires fields with other directives unless a standard directive excludes them; it does not evaluate fragment type conditions. A custom directive or nonmatching type condition can therefore leave a valid result uncertain. Some valid operations can return null; investigate their effects before resolving the receipt. A non-null response is not proof that the requested change took effect.

After independently investigating an uncertain general GraphQL mutation, `resolve_graphql_mutation_receipt` records your `verified_applied`, `verified_not_applied`, or `verified_partially_applied` conclusion and supporting evidence with explicit confirmation. Investigate every field before recording a partial outcome; do not repeat already-applied fields. This is a local assertion, not an automatic verification; the original `applying` status and proposal remain in the receipt. Resolution allows a separately approved action with a new intent, but the original digest cannot be reused. Evidence is stored in the private state directory and appears in receipt listings. This resolution applies only to general GraphQL mutation receipts, not transfers or dedicated transaction tools.

### Live property and category retagging

`list_live_properties` and `list_live_categories` discover the IDs used for retagging. Property addresses may be structured objects, strings, or null, as returned by Baselane. Categories include their type and parent names up to three levels deep. There is no fixed item-count ceiling, but the connector rejects individual responses larger than its configured limit (2 MB by default); these metadata queries are not paginated. These read-only queries have been exercised against a live account. They return account-specific data from the configured session.

For category changes, use `prepare_live_category_retag` and `apply_live_category_retag` with the target category ID. The same approval, re-read, receipt and verification process applies, and the mutation changes only the category. Property and category retags share the same transaction lock and unresolved receipt, so an uncertain write blocks either kind of retry.

For up to 50 distinct transactions, `prepare_live_retag_batch` accepts an ordered list of changes, each containing `kind` (`property` or `category`), `transaction_id`, `target_id` and `evidence`. Review the complete returned proposal and approve its exact digest before calling `apply_live_retag_batch` with `confirm=true`. Every item is rechecked before any write, then changes are submitted and verified individually in order. The batch is not atomic: on a failure it stops and returns verified, uncertain and unsubmitted item statuses. Independently reconcile any uncertain write before taking further action. A transaction can appear once per batch; changing both fields requires separate approved operations.

If the response is interrupted, `get_retag_receipts` reads the local state for specified transaction IDs. `applying` means the outcome is uncertain; `verified` reflects a previously verified write, and its stored digest identifies that individual proposal. `not_found` means no receipt exists in the configured state directory, and does not establish whether an earlier write occurred elsewhere. These states do not query Baselane.

`list_retag_receipts` can discover local retag and split receipts without the original transaction IDs. New receipts retain the approved individual proposal, including evidence, so it can be recovered after an interrupted response; older receipts have a null proposal. The store keeps the latest receipt per transaction, not a complete history. Listings contain private financial information. An `applying` receipt still requires independent reconciliation and remains a retry block; recovering a proposal does not verify the live result or authorize another submission.

The MCP tools `prepare_live_property_retag` and `apply_live_property_retag` use an operator-controlled authenticated session. Set `BASELANE_HEADERS_FILE` and `BASELANE_STATE_DIR` to absolute paths before starting the server. Use a separate private state directory for each Baselane account. On Unix, the headers file must be owned by the operator and mode `0600` or stricter; the state directory must be mode `0700` or stricter. On Windows, both must be owned by the current user, with access grants limited to that user, SYSTEM, and Administrators. Configure a restricted Windows ACL on the directory with inheritable entries before creating the headers and state files; an unrestricted or unrecognized ACL is rejected. The file is a JSON object containing the session headers required by Baselane, such as `cookie` and `x-firebase-appcheck`. Never put credentials in the repository or in an MCP conversation.

1. Prepare a preview with the transaction ID, target property ID and evidence. Review the returned current transaction and proposal.
2. The user must explicitly approve that exact preview. Pass its unchanged `proposal` and `sha256` to `apply_live_property_retag` with `confirm=true`.
3. The server rereads the transaction, rejects changed inputs, records an `applying` receipt, sends one property-only mutation and verifies readback. An unresolved receipt blocks another attempt for that transaction. If a submission times out or readback fails, independently reconcile the live transaction before any further action.

After investigating an uncertain shared transaction receipt, `resolve_transaction_mutation_receipt` records your `verified_applied` or `verified_not_applied` conclusion and evidence with explicit confirmation. This local assertion is not automatic verification. The original proposal and resolution are retained in `list_transaction_mutation_resolutions`, even after a later action replaces the current receipt. The same proposal digest remains blocked; any later action requires a fresh preview and approval. This shared recovery applies to property and category retags, transaction metadata, splits and manual deletion, not cash transfers or general GraphQL mutations. Evidence is private financial data.

The connector sends requests only to the fixed Baselane GraphQL endpoint and does not follow redirects. Session acquisition, account identity verification and credential refresh are the operator's responsibility. The API is unofficial and its schema and authentication may change. The retag workflow has synthetic tests but has not been validated against a live account in this release. Retagging does not move cash.

### Profit and loss review

`prepare_live_profit_loss` reads the visible, non-deleted transaction snapshot; `prepare_profit_loss` accepts caller-supplied rows in the same Baselane GraphQL format. Supply inclusive start and end dates, an assumed three-letter currency, and a mapping from category IDs to `income`, `expense`, or `exclude`. Use `list_live_categories` to discover IDs and review the classification of transfers, principal, and other non-operating activity. A property ID is optional. Manual entries are included and pending transactions excluded by default; both choices are configurable.

To review a named snapshot without another live request, save it with `save_live_transaction_snapshot(name, include_split_parents=true)` and call `prepare_saved_profit_loss` with that name and the same reporting arguments. Capturing split parents adds live reads when needed. Older snapshots or snapshots saved without parents can still report unsplit transactions, but a report stops if it needs missing split data; save a new snapshot with split parents and retry. Saved data may be stale and remains private financial data.

When a split touches the reporting period, the live report checks all of its visible allocations across the snapshot, including allocations dated outside the period. If its parent is omitted, the report reads it and verifies its active child list, including pending status. Older saved parent records may lack child pending status, so that comparison is unavailable for those records; the report counts them in `reconciled_parents_without_child_pending_status`. Save a new snapshot to include that comparison. Verified parents are used for reconciliation only and are not counted in report totals. Missing, changed, or unbalanced splits affecting the period stop the report; reconcile the ledger and retry. Splits entirely outside the period are not validated. Additional parent reads can take time on large ledgers.

A report was generated from a live read-only transaction snapshot with an empty classification map. This verifies that the read and report completed for that session; it does not validate classifications, totals against Baselane, or every split scenario.

Transaction dates must be valid dates or timestamps. For timestamps, the report uses the calendar date stated in the ledger without timezone conversion, matching the live transaction filters.

For split allocations, the manual-entry filter uses the parent's `isManual` value: Baselane may mark an allocation manual even when its parent is a bank-sourced transaction.

Amounts retain their ledger signs, so income plus signed expenses is the classified net. Excluded and unclassified amounts are displayed separately with transaction IDs; any unclassified rows require review even when their net is zero. Split parents are omitted only when all visible children are present, match the parent's pending status, and sum to the parent; each allocation uses its own date. Incomplete splits stop the report instead of guessing. Live reports can stop if Baselane hides part of a split. The source query excludes hidden and deleted rows, and pagination checks cannot guarantee a point-in-time snapshot. The currency and classification are user assertions, not verified account properties. Reconcile results against Baselane and your accounting policy; this is a review aid, not a financial statement.

### Native reports, tax center, and rent collection

With a configured live session, `get_live_cash_flow_report` reads Baselane's native cash-flow report. Pass a `filters` object using Baselane's filter names: `from`, `to`, `propertyId`, `unitId`, `tagId`, `uncategorized`, `entityIds`, and `untagged`. Baselane validates filter values. This native report is separate from the classification-based profit-and-loss review described above.

`list_live_tax_forms` returns tax form metadata. To retrieve a listed document, pass its `id` as a string to `get_live_tax_form_pdf`; the response contains the PDF as base64 and therefore includes private tax information. Alternatively, `save_live_tax_form_pdf` saves the PDF to a new private file on the server and returns its path and size without returning its contents. Give it an absolute path in a private directory; it refuses to overwrite an existing file. Downloads are limited to 5 MB. The download flow follows Baselane's application request and has been exercised against a live document; the file-saving tool has synthetic tests. Availability depends on the account and its permissions. `list_live_leases` returns a page for the requested Baselane lease states (for example, `['SCHEDULED']`); use `total_count`, `page`, and `page_size` to request subsequent pages. Results can change between pages. `get_live_rent_invoice_summary` returns Baselane's invoice status totals and failed payout summaries. These four read-only inventory and summary operations have been exercised against a live session; available data and permissions depend on the account.

`list_live_rent_invoices` reads invoices, optionally filtering by lease ID, invoice ID, Baselane invoice state, and a `start_date`/`end_date` range in `YYYY-MM-DD` format. `date_type` defaults to `DUE_DATE` and can be set to `PAYMENT_DATE`. The list query and invoice-ID, due-date, and payment-date filters have been exercised against populated live records. Date-filter checks covered one selected month for each date type; Baselane behavior and account data can change. Large responses can exceed the connector's response limit (2 MB by default); use narrower filters in that case. No pagination or completeness guarantee is asserted for this Baselane query.

`list_live_rent_invoices_by_due_date` reads an inclusive due-date range and automatically splits a response that exceeds the configured limit (2 MB by default), or returns fewer invoices than its reported count, into smaller, nonoverlapping date windows. It checks each window's reported count, invoice IDs and due dates, and fails if they are inconsistent. A single day exceeding the response limit or returning an incomplete count still fails; use a lease or state filter to narrow it. It excludes invoices without due dates, holds the combined results in memory, and may exceed MCP client limits. Separate requests can observe concurrent changes; Baselane's filtering and completeness are not guaranteed. A forced two-window split matched a direct read for one populated month in a live session; oversized and count-truncated live responses have not been tested.

`list_live_rent_invoices_by_payment_date` provides the same checked, automatically split collection for an inclusive payment-date range. It checks `invoiceCharge.paymentDate` on each returned invoice and fails if a returned date is missing or outside its window. Invoices without payment dates are outside the requested range. It has the same single-day, memory, and completeness limitations. For one populated date range, a forced two-window split using live responses injected in memory into the collector matched a direct live read's invoice IDs; the collector also checked counts and dates. Actual oversized and count-truncated payment-date responses have not been tested live.

`review_live_rent_due_dates` summarizes current invoices due in an inclusive date range by month and property, with paginated invoice details. It accepts optional Baselane lease and state filters and a local `property_id` filter. `review_rent_due_dates` performs the same review on supplied records, each with a unique ID and an in-range due date. Set `include_amounts=true` to include gross invoice face amounts across all matches, not just the detail page. Due dates and face amounts do not establish balances, expected or received cash, or future invoice creation. Dates use the calendar date stated in the record without timezone conversion. The live review uses the due-date collector and inherits its exclusions and completeness limitations; each page makes a fresh read. These review wrappers have synthetic tests. One populated date range was also exercised end to end through the live connector, and invoice counts reconciled with the month and property summaries; this did not verify balances or future collections.

`review_live_rent_payment_dates` summarizes those date-bounded records by month and property, with paginated invoice details. It accepts optional Baselane lease and state filters and a local `property_id` filter. `review_rent_payment_dates` performs the same review on supplied invoice records; each must have a unique ID and a payment date within the requested range. Both use the calendar date stated in the record without timezone conversion. Set `include_amounts=true` to add gross invoice face amounts, calculated in cents across all matched records rather than just the detail page. These dates and amounts do not establish that payments settled, cash was received, or a balance is owed. Missing or invalid amounts fail an amount review. The live review inherits the collector's exclusions, size limits, and completeness caveats; each page makes a fresh read. The summaries have synthetic tests. One populated date range was also exercised end to end through the live connector, and invoice counts reconciled with the month and property summaries. This did not reconcile against bank activity.

Both due-date and payment-date reviews also include a `states` breakdown of the current invoice states returned by Baselane, with counts and optional gross face amounts across all matches. Missing, blank, or non-string states are grouped under `null`. The Baselane state filter may describe a group rather than an individual invoice state; neither current states nor date-based totals establish historical status or a balance owed. In one populated live due-date review, state counts and gross amounts reconciled with the overall totals.

For stable offline invoice review pages, call `save_live_rent_invoice_snapshot` with a new name, a `date_type` of `DUE_DATE` or `PAYMENT_DATE`, and an inclusive date range. Optional lease and Baselane state filters are fixed at capture time. The tool uses the checked date-window collector and saves private invoice data in the configured state directory without overwriting existing captures. `review_saved_rent_invoice_snapshot` reviews that same captured range and supports property filtering, amounts, and pagination without a live session. It reports the capture interval from the local clock; separate source requests are not a point-in-time snapshot. `list_saved_rent_invoice_snapshots` lists names, and `delete_saved_rent_invoice_snapshot` removes one local capture after explicit confirmation. Captures can become stale, inherit the collector's exclusions and completeness limitations, and contain private tenant and financial information. These tools have synthetic tests; one populated live due-date capture was also reviewed twice from an isolated temporary state directory.

`review_saved_rent_invoice_aging` reviews a saved `DUE_DATE` capture offline, using an explicit list of individual invoice states and an as-of date within the captured range. It supports the same property filter, age buckets, optional gross amounts, and stable detail pagination as the other aging reviews. Invoices due before the capture's start date and invoices without due dates are excluded. Invoice states are those recorded at capture, even for an earlier as-of date; gross amounts are not balances owed. The Baselane state filter fixed at capture may cover different individual states, so select and review the states explicitly. This saved aging review has synthetic tests and was exercised twice against one populated live capture; its age-bucket and property counts reconciled with its matched count.

`compare_saved_rent_invoice_snapshots` compares two named captures offline and pages through added, removed, and field-level changes. Both captures must have identical date type, range, lease, and Baselane state filters. Captures can be incomplete or change during collection; a missing invoice does not prove deletion or payment, and a change of state or date can move an invoice into or out of a filtered capture.

Use `inspect_saved_rent_invoice_snapshot` to check a capture's date range, filters, invoice count, and capture times offline without returning invoice records. This can help select compatible captures for comparison; lease IDs and filter metadata can still be private.

`export_saved_rent_invoice_snapshot_csv` writes every captured invoice to a new CSV at an absolute path in a private directory, without a live connection or a 500-row page limit. It does not overwrite files. Nested fields become JSON strings, null and missing fields become empty cells, and formula-like text is escaped for spreadsheet use. Amounts must be valid decimals. The CSV contains private tenant and financial information and is not lossless; keep the original snapshot.

For an audit trail, call `fingerprint_saved_snapshot` with a snapshot name and kind (`transactions` or `rent_invoices`) and record its SHA-256 digest separately. Call it again with that digest as `expected_sha256` to compare the exact saved file bytes offline. The digest changes with any byte change, including formatting; it does not establish who created the file, or that its data is authentic, complete, or current. Protect the independently recorded digest and snapshot as private audit material.

`review_rent_invoice_aging` groups caller-supplied invoices by days past due, for an explicit list of invoice states and as-of date. `review_live_rent_invoice_aging` obtains the current invoice list for one Baselane filter state and reviews every returned invoice. It fails if the reported invoice count differs from the returned records. Baselane's filter states can differ from the individual invoice states; the result reports both `baselane_filter_state` and the returned `states`. Results include bucket counts and paginated invoice details, not balances owed; check payments and hidden invoices independently. Each live page performs a fresh read and may differ. Invoice states are current even when the as-of date is in the past, so this is not a historical aging report. The live review inherits the invoice query's size limit and unverified completeness. Dates use the calendar date stated in the invoice without timezone conversion.

Set `include_amounts=true` on either aging review to total the selected past-due invoices' gross `amount` fields across all matching rows, including by age bucket and property. Values are decimal strings calculated in cents; missing, nonfinite, over-precision, and out-of-range amounts fail the review. Negative invoice amounts are included. These are invoice face amounts, not balances owed: payments, credits, currency consistency, and current collectability are not verified. The amount breakdown has synthetic tests; it was also exercised using a populated live invoice response injected into the live review wrapper, with overall, bucket, and property amounts reconciled against an independent sum. This did not validate the totals against Baselane's live balances or independently verify source completeness.

For a large, date-bounded aging review, provide `due_date_start` to `review_live_rent_invoice_aging`. It reads through the as-of date using the checked, automatically split due-date windows described above. Invoices due before that starting date and invoices without due dates are excluded, so select a start date that covers the history you need. `baselane_count` then counts returned invoices in that date range; `windows_read` reports the number of successful window reads. The same single-day size limit and completeness caveats apply. A forced two-window aging review was exercised against live records.

Optionally supply `lease_id` to limit either aging mode to one lease. Returned records are checked against the requested lease. A lease-ID invoice filter was compared with an unfiltered live read for one lease and date range; server-side filtering and source completeness can still change.

Both aging reviews include `property_breakdown`, with the full matched invoice count and age-bucket counts for each returned `propertyUnit.propertyId`, independent of the invoice detail page. Missing or unusable property IDs are grouped under `null`. These are invoice counts, not balances, and depend on the supplied or live source data.

Pass `property_id` to either aging review to restrict its counts and paginated invoice details to that property. This filters returned records locally; the live query still reads the full selected Baselane state and can exceed response-size limits. Invoices with missing or unusable property IDs are excluded from a property-filtered review. `source_rows` and `baselane_count` remain counts before the property filter.

`list_all_live_leases` reads every page for the requested lease states, with a configurable page size up to 100. If a response exceeds the connector's configured limit (2 MB by default), it starts again with smaller pages, down to one lease per page; a response exceeding the limit at that size fails. It reports the final `page_size`, checks page lengths, reported totals, and unique IDs, and fails if those checks detect inconsistent results. Concurrent changes may still go undetected, so this is not a guaranteed point-in-time snapshot. Automatic multi-page collection has synthetic tests and was exercised against two populated live pages; large results consume memory and may exceed MCP client limits. Use `list_live_leases` to process pages individually.

`list_live_active_tenants` returns Baselane's active tenant profiles, including names, contact details, status and whether a payment method is present. The result contains private personal information. Baselane determines which profiles are active; this query does not include archived profiles or independently verify payment readiness. It has no known pagination and is subject to the connector's response limit (2 MB by default). The underlying application query was exercised against a populated live account.

`list_live_cards` reads a page of card inventory, including masked last four digits, status, spending limits, property associations, and spending summaries. Use the returned total and page size to request further pages; the default excludes hidden cards. Results contain private banking information and may change between requests. The query does not return full card numbers or security codes.

`list_live_entities` reads Baselane's banking entity directory, with associated accounts, properties, and the number of unassigned properties. This is separate from `list_live_tax_entities`. Results contain private business and banking information. No pagination is known, the connector's response limit (2 MB by default) applies, and completeness is not independently established. The tool has synthetic tests and was exercised against a populated account.

`get_live_bank_interest_summary` reads Baselane's dashboard values for last month's interest, current-month accrued interest, and lifetime interest. Values can be null and contain private financial information. The periods, account coverage, currency, and reconciliation to posted transactions are determined by Baselane and are not independently verified. The tool has synthetic tests and was exercised against a live account.

`list_all_live_cards` collects every reported page, checking page metadata, counts and unique card IDs. It restarts with a smaller page size if a response exceeds the connector limit. These checks cannot detect every concurrent change or establish that Baselane returned every eligible card; the hidden-card filter is controlled by Baselane. The collection has synthetic tests and was exercised against a populated account with one card per page.

`list_live_tenant_screenings` lists screening links, property and unit names, availability, asking amounts, and application counts and statuses. The result can contain private property information and shareable application links. It follows the rent page's unfiltered screening query; completeness and pagination are not independently established, and the connector's response limit (2 MB by default) applies.

`list_live_lease_agreements` lists lease agreement records from Baselane's lease agreement page, including state, tenant metadata, document names, property details, and associated rent-collection leases. Results contain private tenant and property information. This is separate from the rent-collection lease inventory and does not download signed documents. No pagination is known; the connector's response limit (2 MB by default) applies and source completeness is not independently established.

To find a tenant's leases, pass the profile `id` as a string in `tenant_profile_id` to `list_live_leases` or `list_all_live_leases`, along with the desired lease states. Returned rows are checked against the requested tenant ID. The underlying filter was exercised against a populated live account; the MCP wrappers have synthetic coverage.

`prepare_tenant_archive` previews archiving a tenant profile by numeric ID. Review the tenant, associated leases, and the complete proposal before approving it; submit the unchanged proposal and digest with `apply_live_graphql_mutation` and `confirm=true`. The preview does not check whether the tenant is currently active or determine the effects on leases. This request follows Baselane's application mutation and has synthetic tests; it has not been submitted to a live account.

`review_live_lease_expirations` reads all current leases in the requested Baselane states and returns those whose end date falls in an inclusive date range, ordered by end date and ID. `review_lease_expirations` performs the same review on supplied records. Both count leases with null end dates separately and reject missing or malformed end dates. Results are paginated; each live review fetches fresh data, so pages can change between calls. Dates use the calendar date stated in the record without timezone conversion. The review does not determine renewal eligibility, month-to-month terms, or historical status; check the lease and renewal terms independently. Live collection has the same completeness limitations as `list_all_live_leases`. The review has synthetic tests, and the live MCP tool was exercised against a populated set of leases in one state; the matched and undated counts reconciled with the source count.

`review_live_unit_leases` collects leases in the requested Baselane states and locally selects one `propertyUnitId`. It returns paginated leases and counts by current state, plus a count of source records without usable unit IDs. `review_unit_leases` performs the same review on supplied records. These results do not establish occupancy, overlapping terms, or historical status; leases in states not requested and records without unit IDs are excluded. The live tool reads fresh data on every page and inherits the collection and completeness limitations of `list_all_live_leases`. Both tools have synthetic tests. One populated live unit review was compared with a separate lease read: its match and state counts reconciled, and its first page contained the requested unit. This did not verify source completeness or occupancy.

`list_live_tax_entities` lists tax entities, and `list_live_unmapped_tax_accounts` reads Baselane's external-account mapping review, including the tax year and any deadline returned by Baselane. These read-only queries have been exercised against a live session; availability depends on account permissions and Baselane feature availability. They do not create entities or change account mappings.

`prepare_tax_account_mappings` previews links from external accounts to tax entities. Supply mappings with integer `externalBankAccountId` and `taxEntityId`, and `taxEntityMappingType` of `BASELANE` or `CUSTOM` as returned by the tax entity listing. Review the current accounts and entities, the complete proposal, and its digest; after explicit approval, submit the unchanged proposal through `apply_live_graphql_mutation` with `confirm=true`. The preview does not verify that selections are current or complete. The request follows the app's mapping format and has synthetic tests; it has not been submitted to a live account.

`prepare_tax_receipts_package` builds a preview for Baselane's receipts-package request with explicit transaction IDs, date range, and optional entity IDs. It does not retrieve the IDs or verify that the selections are complete. Review the exact proposal, obtain approval, then submit it with `apply_live_graphql_mutation` using the unchanged proposal and digest and `confirm=true`. The response can contain a private package URL; protect it like the financial documents it grants access to. A successful response does not verify the package's contents or download. This mutation is based on the app's request and has synthetic tests; it has not been submitted to a live account.

Alternatively, `prepare_saved_tax_receipts_package` selects all posted transactions marked as having an uploaded document in a named saved snapshot for an inclusive date range, optionally restricted to a property and category. It creates the same reviewable proposal and includes the selected IDs; it does not impose a 500-row search-page limit. The saved snapshot can be stale or incomplete. Uploaded-document flags do not establish tax relevance, document contents, or association with the optional entity IDs. Split parents and children may both be selected. Review the IDs and filters, including entity IDs, before approval; use the explicit-ID tool if the selection needs adjustment. This workflow has synthetic tests and has not been submitted live; Baselane may impose request-size or transaction-count limits.

### Transaction metadata

To edit a transaction's note or merchant name, call `prepare_live_transaction_metadata` with `field` set to `note` or `merchantName`, the new value and supporting evidence. Review the exact proposal, then call `apply_live_transaction_metadata` with the same field, proposal and digest and `confirm=true`. An empty note clears it; merchant names must be nonempty. Baselane notes can be strings or objects containing a `text` string; previews preserve the original value and check it again before submission. The transaction is reread before submission and verified afterward. Metadata edits share the retag lock and receipts: after an uncertain result, inspect `get_retag_receipts` and the ledger before taking further action. A structured-note preview has been exercised against a live read; these operations have synthetic tests and have not been tested with a live mutation.

To change the review flag on a posted transaction, call `prepare_live_transaction_review_status` with its ID, a boolean `reviewed` value, and evidence. Approve the exact returned proposal and digest before calling `apply_live_transaction_review_status` with `confirm=true`. The server rereads the transaction before writing, verifies the result, and uses the shared transaction lock and receipts. After uncertainty, inspect `get_retag_receipts` and reconcile the live transaction before further action. A review flag is a bookkeeping marker, not proof of reconciliation. A preview has been exercised against a live transaction; mutation and readback behavior have synthetic tests and the mutation has not been submitted live.

### Manual accounting entries

`prepare_manual_transaction` creates an exact preview of a non-cash manual entry, such as an accrual. Supply a signed decimal amount, date, property and category IDs, merchant name, note, and supporting evidence. Review the proposal and approve it explicitly before calling `apply_manual_transaction` with the unchanged proposal, digest, and `confirm=true`. The bank account is always unset; this does not transfer money.

Optional `unit_id` and `entity_id` fields can be included in the preview; the entity ID must be a positive GraphQL integer. The server sends these fields and verifies requested values in the readback. The existing duplicate check deliberately ignores unit and entity, so an otherwise matching entry can block creation even if those IDs differ. These optional fields have synthetic tests and their transaction read fields were accepted by a live read-only query; creation with them has not been tested live.

`prepare_monthly_accrual_entries` connects the offline monthly accrual planner to that manual-entry workflow. Supply the planner config and ledger rows, month, evidence, and maps from each planned property name and category name to Baselane IDs. For a subcategory, the category-map key is `Category / Sub-category`. The result contains one ordinary manual-entry proposal and digest per missing accrual; review the mapping and each proposal, and approve each entry separately before applying it. This tool neither reads the live ledger nor creates entries. Incomplete or stale input can produce incorrect previews, so reconcile the source ledger and mappings first. Its behavior has synthetic tests; this composition has not been validated with live entry creation.

The server checks visible transactions for a matching manual entry, records a durable submission receipt before sending, and reads back the created entry. Duplicate checks cover visible, non-deleted transactions and can miss entries outside that scope; review your books independently. Matching amounts, dates, property, category and merchant are treated as the same entry even if notes differ. A timeout or failed readback leaves the outcome uncertain: inspect `get_manual_transaction_receipt` and the ledger before taking further action. Never bypass an uncertain receipt by altering an entry. Preserve the private state directory across restarts. These operations have synthetic tests but have not been validated against a live account.

To remove an erroneous manual entry, call `prepare_manual_transaction_deletion` with its ID and evidence, review the entire returned entry, and explicitly approve that exact proposal before `apply_manual_transaction_deletion` with its digest and `confirm=true`. Only unsplit, non-bank manual entries without split history are accepted. The server rereads the entry, records a receipt, marks it deleted, and checks its readback. This shares the retag receipts and lock: inspect `get_retag_receipts` and the live ledger after an uncertain result. The workflow has synthetic tests and has not been validated with a live deletion in this release.

`list_manual_transaction_receipts` helps recover interrupted entries without the original conversation. New receipts retain the full approved proposal, including its note and evidence, in the private state directory. Older receipts remain visible but have a null proposal because they did not store it. Receipt listings contain private financial information and do not query Baselane or authorize another submission.

`get_manual_transaction_receipt` looks up the exact proposal and digest. If a later attempt replaced its current receipt, it returns the archived resolution and evidence; an unattempted proposal reports `not_found` even if another proposal has the same entry key. Review the receipt listing and ledger before any new submission.

After independently investigating an uncertain manual creation, use `resolve_manual_transaction_receipt` with the entry key and digest from the receipt, a `verified_created` or `verified_not_created` conclusion, evidence, and explicit confirmation. This local record is a user assertion, not automatic verification. A confirmed-created entry remains blocked; a confirmed-absent entry permits a newly previewed and approved proposal with a different digest, subject to a fresh duplicate check. The original digest stays blocked. Use `list_manual_transaction_resolutions` to inspect archived proposals and evidence after later attempts. These records contain private information.

### Transaction splitting

`get_live_transaction_split` reads a transaction and its current children. To split an unsplit parent, call `prepare_live_transaction_split` with its ID, evidence, and 2–25 components. Each component has `amount` as a decimal string, `property_id`, `category_id`, and `merchant_name`. Components must have the parent's sign and sum to its exact amount. They inherit the parent's date. Review the returned proposal and explicitly approve it before calling `apply_live_transaction_split` with the unchanged proposal, digest, and `confirm=true`.

The server rereads the parent under the same lock used for retagging, saves an `applying` receipt, sends one split mutation and verifies the parent and all children. Existing split history is not modified. A timeout, unexpected response or failed readback leaves the outcome uncertain: use `get_live_transaction_split` and `get_retag_receipts` to investigate before any further changes. This workflow has synthetic tests but has not been validated against a live account.

### Internal cash transfers

With the same private session configuration, `list_transfer_accounts` lists eligible internal accounts with masked account numbers. This read-only discovery query has been exercised against a live account. `prepare_cash_transfer` builds an exact plan and confirmation token. Review the source, destination, amount, date, property, category and note with the user; submit only after the user explicitly approves that exact plan, supplying all the same fields, token and `confirm=true` to `submit_cash_transfer`.

The submission preflight rereads transferable accounts and checks the source balance. It records an in-progress receipt before making one `createTransfer` request with an idempotency key. A timeout or uncertain response blocks retries. A submission also stops before contacting Baselane if any local transfer receipt has an unrecognized status or an unresolved receipt has a damaged plan; investigate and preserve the state file before taking further action. `get_cash_transfer_status` reads the local receipt only; it is not an independent Baselane readback. A `not_found` status means only that this state directory has no matching receipt; it does not establish whether a transfer was attempted or make a retry safe. A `submitted` result means Baselane returned a matching creation receipt, not that funds settled or arrived. Verify the transfer independently in Baselane. The required category ID is operator-supplied; confirm it is appropriate for the transfer. Sessions, permissions, limits, and MFA may prevent submission. Transfer submission was tested with synthetic responses and has not been tested live in this release. On Windows, file contents are flushed but directory metadata cannot be explicitly synced through this implementation; after a crash or power failure, reconcile transfers in Baselane before retrying.

When Baselane returns a structured `OTP_REQUIRED` error for a transfer, `submit_cash_transfer` reports `verification_required` and records the challenge. Complete any bank verification in Baselane and independently reconcile the attempted transfer before further action. The challenge alone does not establish whether funds moved, and the original plan remains blocked. The server does not collect verification codes. Other authentication errors remain uncertain outcomes.

If a confirmation token is lost, `list_cash_transfer_receipts` lists local plans and receipts in token order, with pagination. These records contain private financial details and cover only this state directory. They do not establish whether funds settled; check Baselane before taking further action on an uncertain submission.

After independently investigating an uncertain transfer, `record_cash_transfer_reconciliation` records your `verified_submitted` or `verified_not_submitted` conclusion and supporting evidence with explicit confirmation. This local assertion does not verify settlement, and the original plan remains closed. For a separately approved identical transfer, prepare a new plan with a distinct `intent_id` (1–128 letters, digits, underscores or hyphens), then pass the same intent when submitting its exact preview. The intent is not sent to Baselane. An unresolved identical plan blocks the new intent; differently expressed plans and other tools cannot be reliably recognized as equivalent. Keep the state directory and reconciliation evidence private.

### Live transaction review

`list_live_transactions` reads visible transactions, checks pagination and IDs, then filters locally by date, account, property, category and pending status. These checks cannot guarantee a complete point-in-time snapshot: concurrent changes can go undetected even when page totals and IDs pass validation. For timestamps, date filters use the calendar date shown in the ledger value without timezone conversion. It returns at most the requested limit and reports truncation. An offset retrieves later matches with a fresh snapshot, which may have changed between calls. There is no fixed transaction count ceiling; large snapshots require more requests and memory. Set `BASELANE_MAX_RESPONSE_BYTES` to a positive byte count to raise or lower the connector response limit for larger individual responses; larger values require more memory. It applies to other connector queries too, including unpaginated rent, tax and entity reads. A multi-page read has been exercised against a live account, and the synthetic tests cover snapshots over 5,000 transactions. If a transaction page exceeds the configured response limit (2 MB by default), the reader restarts with a smaller page size, down to 10 transactions per page. A response exceeding the limit at that size fails. Financial records appear in the tool response; handle them as private data.

In one live session, the transaction query succeeded with a page size of 10 but requests using sizes 1, 2, and 5 failed. This observation does not establish a permanent Baselane API limit; the automatic reader currently stops at 10 rather than assuming smaller sizes work.

The optional `text` filter searches for a case-insensitive substring in the merchant name, description, name or note. It can be combined with the other filters and is also available for supplied and saved snapshots; use `--text` in the offline CLI. Each row must contain all four fields as strings or null; notes may also be objects with a string `text` field. Missing or invalid fields produce an error rather than silently excluding possible matches.

For stable pagination within an MCP conversation, call `save_live_transaction_snapshot` with a new name, then use `search_saved_transaction_snapshot` with the same filters and offsets as the live search. `list_saved_transaction_snapshots` lists saved names; `inspect_saved_transaction_snapshot` reports the transaction count, whether split-parent data was captured, and the capture start and finish times in UTC without returning transaction details. Older snapshots have null capture times. Times come from the local system clock and describe the capture interval, not a point-in-time ledger. Names use letters, digits, underscores and hyphens; existing snapshots are never overwritten. Files are stored under the configured private state directory and contain sensitive financial records. Saved data can become stale, is scoped to visible non-deleted transactions, and pagination checks cannot guarantee a point-in-time snapshot. To permanently delete a named snapshot, explicitly approve that name and call `delete_saved_transaction_snapshot` with `confirm=true`. This deletes the local file, not any transactions in Baselane or other copies and backups.

For offline reviews of named snapshots, use `review_saved_transaction_tags`, `suggest_saved_transaction_tags`, `review_saved_duplicate_transactions`, or `find_saved_transfer_candidates`. Each returns paginated review candidates without changing Baselane. Use `compare_saved_transaction_snapshots` to review additions, removals and changed fields between two named snapshots; a removal alone does not establish that a transaction was deleted. Review candidates and tag suggestions independently before acting.

Named snapshot tools that read, review, compare, or delete existing files require only `BASELANE_STATE_DIR` to be set to the absolute private state-directory path; they do not require session headers. Creating a live snapshot still requires an authenticated connector.

Local receipt lookup, listing, and recording of independently investigated outcomes also require only `BASELANE_STATE_DIR`. They remain available when session headers have expired or been removed; live verification and new submissions still require authentication.

Convert a saved JSON snapshot for spreadsheet review with `baselane-workflows snapshot-to-csv --ledger ledger.json --output /absolute/private/path/ledger.csv`. For an MCP named snapshot, call `export_saved_transaction_snapshot_csv` with its name and an absolute output path on the server. Both accept the transaction search filters, such as date range, property, category, merchant, amount, and review status; without filters they export all rows. All matches are exported without a row limit to a new private file, without connecting or overwriting an existing file. CSV rows are converted incrementally, although the source snapshot and selected rows remain in memory. An interrupted process can leave an incomplete output file; remove it before retrying. Columns are the union of matching transaction fields; nested values are encoded as JSON, and missing and null values become empty cells. An empty result has no columns. Formula-like text is prefixed with an apostrophe to reduce spreadsheet formula execution risk, while amounts remain numeric. Keep the original JSON for lossless use, and handle both files as private financial data. Split-parent metadata outside the transactions array is not exported.

When a filter is requested, its fields must be present and valid throughout the snapshot; incomplete data produces an error instead of silently omitting rows. Date filters use `YYYY-MM-DD`, and account, property and category IDs must be nonempty strings.

Use `merchant` for a case-insensitive substring match on the merchant name. `min_amount` and `max_amount` are inclusive signed decimal strings, so `-100.00` through `-50.00` selects debits in that range and equal bounds select an exact amount. Filters combine with AND and are applied before result pagination. Null merchant names do not match a merchant search.

Use the optional `reviewed` and `document_uploaded` booleans to filter on Baselane's review and document-upload statuses. For offline CLI searches, use `--reviewed` or `--unreviewed`, and `--document-uploaded` or `--no-document`. A requested status must be a boolean on every row; missing or null values stop the search instead of treating unknown status as false. Older snapshots may lack these fields and must be recaptured to use these filters. A missing document flag does not by itself establish that a receipt is required.

`get_live_transactions` looks up distinct transaction IDs directly, returning results in the requested order and reporting IDs Baselane returns as null as `not_found`. Results include `unitId` and `entityId`, which may be null. Direct reads may include hidden or deleted records, unlike the visible transaction snapshot. A single-ID direct read has been exercised against a live account. Transaction lookups and split-parent reads reduce their batch size if a response exceeds the configured limit (2 MB by default); a single oversized record still fails. Results are private financial data, and a fresh read may differ from an earlier review.

Set `missing_property=true` or `missing_category=true` to find rows with an empty or null tag. Set both to find rows missing both tags; use separate calls to find rows missing either one. A missing-tag filter cannot be combined with the corresponding specific ID. Untagged rows are review candidates, not necessarily errors; split parents and children may both appear.

`prepare_live_tag_review` combines both missing-tag checks over one snapshot for an inclusive date range, making it useful for weekly or monthly review. It reports counts for missing property, missing category, and both, and returns a paginated union of candidates. Pending transactions are excluded unless `include_pending=true`; split parents are excluded so their children can be reviewed individually. Candidates are ordered by transaction ID. Each page fetches a fresh snapshot and may differ if the ledger changes. The report makes no changes, and missing tags may be appropriate. A read-only live review has been exercised against an account; Baselane’s API may change.

`prepare_tag_review` performs the same review on caller-supplied GraphQL transaction rows without a live connection. It cannot verify the completeness or freshness of those rows. For large ledgers, the local command below avoids sending the snapshot through an MCP conversation.

To save the full visible snapshot without paging through MCP responses, configure the same live session and run:

```sh
baselane-workflows export-transactions --output /absolute/path/to/private-directory/ledger.json
```

The command creates a new private JSON file and refuses to overwrite an existing path. The destination directory must be private under the same ownership and ACL rules as the state directory. Values are preserved as returned by the API; transaction fields include review and document-upload status, tagging rule IDs, linked asset and loan IDs, and original transaction details where available. The JSON includes sensitive financial records, not credentials. The snapshot excludes hidden and deleted transactions. Pagination checks cannot guarantee a point-in-time snapshot while the ledger changes. This export uses the unofficial API. An earlier export and offline report have been exercised against a live account, as has a read using the expanded field selection; the API may change.

Search and page through the same saved snapshot without refetching the ledger:

```sh
baselane-workflows search-transactions --ledger /private/ledger.json --merchant example --limit 100 --offset 0
```

Use `--help` to see text, date, account, property, category, pending, missing-tag and signed-amount filters. `search_transaction_snapshot` provides the same filtering for caller-supplied rows through MCP. The saved data and results may be stale or incomplete; neither offline tool verifies the source. Keep the export and output private.

Compare two saved exports with `baselane-workflows compare-transactions --before /private/older.json --after /private/newer.json`. The report lists added and removed IDs and field-level changes, in ID order, with `--limit` and `--offset` for paging. `compare_transaction_snapshots` accepts transaction arrays through MCP. Missing fields are distinguished from explicit nulls; nested values are compared as whole fields. A removed row may simply be hidden or missing from an incomplete snapshot, so it does not prove deletion. Changes and exports contain private financial information. Split parent records stored separately in exports are not compared.

For offline P&L, add `--include-split-parents` to include separately stored parent records for split children whose parents are omitted from the visible snapshot. This makes additional read-only API requests and can take time on large ledgers. Parent records can contain metadata for hidden or deleted allocations. The report checks the saved parents against their children and fails if relevant records are inconsistent. Older exports without parent records can still be reviewed, but a P&L that needs an omitted parent requires a new export with this option.

Review missing tags from the saved snapshot without connecting or sending the ledger through MCP:

```sh
baselane-workflows review-tags --ledger /private/ledger.json --start-date 2026-01-01 --end-date 2026-01-31 --limit 100 --offset 0
```

Use `--offset` for later pages and `--include-pending` to include pending transactions. Every page uses the same saved file; its completeness and freshness cannot be established by the command. The output contains private financial data.

For merchant-history suggestions, call `suggest_live_transaction_tags` for a live snapshot, `suggest_transaction_tags` for supplied rows, or run:

```sh
baselane-workflows suggest-tags --ledger /private/ledger.json --start-date 2026-01-01 --end-date 2026-01-31
```

The report groups exact merchant names after case and whitespace normalization. For each missing field, it shows counts of previously or subsequently tagged rows through the requested end date. It suggests an ID only when at least two rows agree and no other ID appears for that merchant and field. Pending and deleted rows, split parents, and rows without a merchant are excluded. History may be incomplete or misleading: a merchant can serve several properties or purposes, so review evidence independently before preparing a retag. Candidates are ordered by transaction ID. Live pages each fetch a fresh snapshot and may differ if the ledger changes; the saved-file command uses one snapshot. This report never makes changes.

To review possible duplicates, call `review_live_duplicate_transactions` or `review_duplicate_transactions`, or run `baselane-workflows review-duplicates --ledger /private/ledger.json --start-date 2026-01-01 --end-date 2026-01-31`. The report groups rows with the same calendar date, signed amount, account ID, and merchant after case and whitespace normalization. Rows with missing account IDs are grouped together, even though their actual accounts may differ. Pending rows are excluded by default; deleted rows, split parents and rows without a merchant are excluded. Split children can appear. Matching rows may be legitimate repeated transactions, so verify independently; no changes are made. Groups and their rows are ordered by transaction ID for consistent pagination when the source records are unchanged. Live pages each read a fresh snapshot and can change when records change. Results contain private records.

Review possible transfer pairs from the same saved snapshot, without connecting:

```sh
baselane-workflows review-transfers --ledger /private/ledger.json --start-date 2026-01-01 --end-date 2026-01-31 --limit 100 --offset 0
```

Both legs must fall in the date range. Use `--max-lag-days` to adjust the maximum gap and `--include-pending` to include pending entries. Each page uses the saved snapshot; matching pairs are suggestions, not proof of transfer. The output includes private transaction IDs. Completeness and freshness cannot be verified from the file alone.

Run the same P&L review locally against a saved snapshot, without sending the ledger through the MCP conversation. Create a JSON object mapping category IDs to `income`, `expense`, or `exclude`, then run:

```sh
baselane-workflows profit-loss --ledger /private/ledger.json --classifications /private/categories.json --start-date 2026-01-01 --end-date 2026-01-31 --currency USD
```

Optional `--property-id`, `--exclude-manual`, and `--include-pending` flags control the report. The output is JSON on standard output and includes transaction IDs; protect it as financial data. The command cannot establish that an exported snapshot is complete or current. The P&L review assumptions and split checks described above still apply.

`reconcile_cash_transfer` uses a local transfer plan to find possible posted source and destination ledger entries. It reports the snapshot size and the number of posted rows in the date window without an account ID; malformed fields needed for matching stop the review. Matches are candidates for review, not proof of settlement, and the tool never changes the receipt or authorizes a retry. The reconciliation function has synthetic tests and was exercised with live reads and an isolated fabricated receipt: one known source transaction was returned as a candidate and the receipt remained unchanged. No transfer was submitted; this did not validate destination matching or settlement. Pagination checks cannot detect every concurrent ledger change.

## Safety and privacy

The former script wrappers were removed because their arguments did not reliably match the underlying scripts and some could modify live financial data. Use isolated sessions and state directories for each operator, protect credentials and financial records, and require an explicit preview and authorization for each financial mutation. The pagination helper rejects changes in reported totals, missing or duplicate IDs, and incomplete pages; it cannot detect every concurrent change to a live ledger.

Do not commit operator profiles, addresses, account identifiers, credentials, exports, or browser session data. Use synthetic fixtures. Run the privacy check with an operator-specific denylist stored outside this repository:

```sh
SCRUB_DENYLIST_FILE=/path/outside/repository/denylist.txt python tools/scrub_gate.py
```

Each nonempty, non-comment line in the denylist is a private term. Matching filenames are redacted in the report, including for file types whose contents are skipped. A `scrub: allow (reason)` comment suppresses generic findings on that line, but never suppresses a private denylist match. The generic scanner is heuristic and skips the contents of some binary and archive formats, so review every change and file name as well. Git history can retain previously committed data even after files are removed from the current tree.

To screen historical text blobs and filenames reachable from a commit, run `python tools/scrub_history.py --ref HEAD --denylist /path/outside/repository/denylist.txt`. The report identifies matching blob IDs and line numbers without printing their contents, and redacts matching filenames. It scans the history available in the local clone and skips non-text blob contents; it does not inspect remote-only refs or Git metadata. A shallow clone has incomplete history. Review findings privately and do not assume a clean result proves that history contains no protected information.

## Development

```sh
python -m unittest discover -s tests
```

GitHub Actions runs the synthetic test suite and generic privacy scan on supported Python versions. The generic scan does not replace an operator-specific denylist or review.

This project is independent of Baselane and is not an official Baselane product.
