---
name: baselane-mcp
description: Review Baselane ledger rows and preview monthly accruals offline.
---

# Baselane MCP

Run `baselane-mcp` as an MCP stdio server. `review_ledger` checks supplied rows and `preview_monthly_accruals` prepares accounting previews. Additional offline tools estimate balances, suggest transfer counterparts, preview property retags and build read-only GraphQL queries. `get_auth_status` reports connector availability. The opt-in live property retag requires a current preview and explicit approval of that exact proposal. Internal cash transfers require a fresh exact preview, explicit user approval, and independent verification of the result. See README.md for installation, privacy, and development details.
