# Baselane MCP

[![Checks](https://github.com/earlvanze/baselane-mcp/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/earlvanze/baselane-mcp/actions/workflows/checks.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](#install-and-run)
[![MCP over stdio](https://img.shields.io/badge/MCP-stdio-0F766E?style=flat-square)](docs/setup.md#connect-an-mcp-client)
[![Offline workflows](https://img.shields.io/badge/Workflows-Offline-6D28D9?style=flat-square)](docs/accounting.md#offline-workflows)
[![MIT license](https://img.shields.io/badge/License-MIT-374151?style=flat-square)](docs/development.md#license-and-provenance)

**Review Baselane ledgers and prepare accounting workflows.**

An independent Model Context Protocol (MCP) server and local CLI. Start with a
CSV export for offline review, or configure a private Baselane session for live
reads and explicitly approved changes.

[Quick start](#install-and-run) · [MCP client setup](docs/setup.md#connect-an-mcp-client) · [Documentation](#documentation) · [Agent skill](SKILL.md)

## Install and run

Use Python 3.11 or later and Git. The install includes the Windows security
library on Windows. The last command lists the local workflows without
requiring a Baselane session.

### Linux and macOS

```sh
git clone https://github.com/earlvanze/baselane-mcp.git
cd baselane-mcp
python3 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/baselane-workflows --help
```

### Windows PowerShell

```powershell
git clone https://github.com/earlvanze/baselane-mcp.git
cd baselane-mcp
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\baselane-workflows.exe --help
```

### Try a local workflow

Review a CSV ledger export for missing tags, duplicate IDs, and invalid amounts.
This command runs locally without a Baselane session.

```sh
.venv/bin/baselane-workflows review-ledger --ledger /path/to/ledger.csv
```

In Windows PowerShell, use `.\.venv\Scripts\baselane-workflows.exe` and the path
to your CSV. See [offline workflows](docs/accounting.md#offline-workflows) for
the ledger columns and monthly accrual examples.

### Connect an MCP client

Configure your client to launch the installed `baselane-mcp` executable over
stdio. Try `review_ledger` or `preview_monthly_accruals` with caller-supplied
rows. For live tools, create a private session and verify the connection.
[Client configuration and authentication](docs/setup.md)

## Documentation

| Guide | What it covers |
| --- | --- |
| [Setup and authentication](docs/setup.md) | MCP client configuration, private session setup and renewal, workspace verification, tool allowlisting, and skill installation |
| [Ledger review and accounting](docs/accounting.md) | CSV ledger review, monthly accruals, and approved manual entries |
| [Transaction review and edits](docs/transactions.md) | Live search, saved exports, missing tags, duplicates, retagging, metadata edits, and splits |
| [Banking and transfers](docs/banking.md) | Balances, bank statements, transfer review, submission, and recovery |
| [Reports and tax documents](docs/reports.md) | Profit and loss, cash flow, tax forms, and receipts packages |
| [Rent collection, tenants, and leases](docs/rent-and-leases.md) | Invoice reviews and aging, tenant records, and lease snapshots |
| [Browser tools](docs/browser.md) | Session checks, page and frame inspection, and approved browser actions |
| [General GraphQL tools](docs/graphql.md) | General queries, mutation previews, and receipts |
| [Development, privacy, and provenance](docs/development.md) | Tests, privacy checks, and license scope |

## License

This independent integration is distributed under the [MIT License](LICENSE).
See the [license and provenance notes](docs/development.md#license-and-provenance)
for source attribution and Baselane's separate terms.
