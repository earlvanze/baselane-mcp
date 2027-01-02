# Development, privacy, and provenance

[Baselane MCP README](../README.md#documentation) · [Tests](#development) · [Safety and privacy](#safety-and-privacy) · [License and provenance](#license-and-provenance)

## Development

```sh
python -m unittest discover -s tests
```

GitHub Actions runs the synthetic test suite and generic privacy scan on supported Python versions. The generic scan does not replace an operator-specific denylist or review.

## Safety and privacy

The former script wrappers were removed because their arguments did not reliably match the underlying scripts and some could modify live financial data. Use isolated sessions and state directories for each operator, protect credentials and financial records, and require an explicit preview and authorization for each financial mutation. The pagination helper rejects changes in reported totals, missing or duplicate IDs, and incomplete pages; it cannot detect every concurrent change to a live ledger.

Do not commit operator profiles, addresses, account identifiers, credentials, exports, or browser session data. Use synthetic fixtures. Run the privacy check with an operator-specific denylist stored outside this repository:

```sh
SCRUB_DENYLIST_FILE=/path/outside/repository/denylist.txt python tools/scrub_gate.py
```

Each nonempty, non-comment line in the denylist is a private term. Matching filenames are redacted in the report, including for file types whose contents are skipped. A `scrub: allow (reason)` comment suppresses generic findings on that line, but never suppresses a private denylist match. The generic scanner is heuristic and skips the contents of some binary and archive formats, so review every change and file name as well. Git history can retain previously committed data even after files are removed from the current tree.

To screen historical text blobs and filenames reachable from a commit, run `python tools/scrub_history.py --ref HEAD --denylist /path/outside/repository/denylist.txt`. The report identifies matching blob IDs and line numbers without printing their contents, and redacts matching filenames. It scans the history available in the local clone and skips non-text blob contents; it does not inspect remote-only refs or Git metadata. A shallow clone has incomplete history. Review findings privately and do not assume a clean result proves that history contains no protected information.

## License and provenance

This independent integration is licensed under the [MIT License](../LICENSE). The license covers this project's code; it does not license Baselane's proprietary service, software, or trademarks. Baselane's [Terms of Use](https://www.baselane.com/legal/general-agreements/terms-of-use) apply separately and include restrictions on reverse engineering and automated scraping. Review the terms and any permissions applicable to your use. Do not copy Baselane's proprietary code or assets into this repository without permission.

The pagination consistency check in `src/baselane_mcp/service.py` and parts of the monthly accrual planner in `src/baselane_mcp/workflows.py` are identified as adapted from `lofty-cpai-core`. No separate license was found in the local source repository when this provenance was reviewed; rights to that source and the origins of all other integration material have not been independently verified. The MIT notice does not grant rights the project's contributors do not hold.
