# Baselane MCP

A safety-first starting point for a Baselane Model Context Protocol server. The server currently reports connector availability; it does not connect to Baselane or modify financial records. The package also includes a reusable pagination consistency check adapted from `lofty-cpai-core`.

## Install and run

Requires Python 3.11 or newer.

```sh
python -m pip install .
baselane-mcp
```

Configure your MCP client to launch `baselane-mcp` over standard input/output. `get_auth_status` reports that no connector is configured. Authentication, ledger and statement exports, transaction splitting, and P&L operations are not yet implemented.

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
