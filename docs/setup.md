# Setup and authentication

[Baselane MCP README](../README.md#documentation) · [Private session](#set-up-a-private-live-session) · [MCP client](#connect-an-mcp-client) · [Workspace verification](#verify-connection-and-workspace) · [Agent skill](#optional-agent-skill)

## Python environment

Install the server using the [README quick start](../README.md#install-and-run).
For the commands below, activate the virtual environment or use the full
executable paths under `.venv/bin` on Unix or `.venv\Scripts` on Windows.
The MCP tools `review_ledger` and `preview_monthly_accruals` accept
caller-supplied rows without a live session.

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

Sign in to Baselane in your browser and obtain the required request header values locally using your browser's developer tools. At the masked prompts, paste the `cookie` or `authorization` value and any required `x-firebase-appcheck` and `x-firebase-gmpid` values. Leave unavailable fields empty. Do not put these values in command arguments, shell history, chat, logs, or the repository. The command creates `headers.json` and a `state` directory and prints an environment JSON object with their paths for your MCP client configuration. It refuses to overwrite an existing headers file. `--verify` makes a fixed read-only query and reports only whether it succeeded; omit it to create the file without a network request. If verification fails, the new headers file is removed so you can rerun setup; the state directory is retained. A failure can mean the session expired or a required header is missing.

Alternatively, if a local Chromium browser has remote debugging enabled on loopback, sign in and leave exactly one Baselane tab open, or set `BASELANE_CDP_TARGET_ID` to select one. Save any unsaved browser work, then add `--from-browser` to the setup command. It reloads that tab, captures the necessary headers from its Baselane GraphQL traffic, and verifies them with a read-only query. It does not print the headers; on failed verification a new headers file is removed. Set `BASELANE_CDP_PORT` if the debugging port is not `9222`. The debugging endpoint grants powerful access to the browser: bind it to loopback and use it only in a trusted local environment. This capture method was exercised against a signed-in Baselane session; authentication and browser behavior may change.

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

### Limit the exposed tool catalog

The server exposes its full tool catalog by default. To reduce the number of tools presented to a client, set `BASELANE_TOOL_ALLOWLIST` in that MCP server's `env` to comma-separated exact tool names, such as `get_auth_status,verify_connector_authentication,list_live_bank_balances`. Restart the client after changing it. Both discovery and calls are limited to the named tools; empty, duplicate, or unknown names stop startup. Include every tool needed for a workflow, including preview, apply, and receipt tools where applicable. This setting reduces the catalog, but is not an authorization boundary against anyone who can change the server environment or launch their own process.

## Verify connection and workspace

`verify_connector_authentication` runs the same read-only account query through the configured connector and returns a status without account records. Both checks return `unverified` if the query fails, including when a session needs an additional token or permission; this does not prove that the user is logged out. Browser verification with `refresh=true` has been exercised against a live signed-in session; browser and API behavior can change.

`get_live_workspace` reads the selected Baselane workspace ID and name through the configured connector. Use it to check the workspace before live workflows; the result contains private workspace information. This is a read of the current selection, not automatic identity binding for the session or its state directory. Workspace selection may change, and an older or expired session may not be readable. The query was exercised in a signed-in browser session; the MCP wrapper has synthetic tests.

For an additional workspace check, set `BASELANE_EXPECTED_WORKSPACE_ID` in the MCP client's private environment configuration to the exact ID returned by `get_live_workspace`. The connector then checks the selected workspace before every live GraphQL request and stops if it cannot verify a match. This adds a network request each time. To discover the current ID after a mismatch, temporarily remove the setting and restart the client. Keep workspace IDs private.

This check does not bind existing receipts or state directories to an account, and the workspace can still change between the check and the operation. Use separate private state directories for different workspaces and avoid switching workspaces during a workflow. A failed check during a mutation workflow can leave a conservative uncertain receipt; inspect and reconcile it using the documented receipt workflow before retrying.

To check the workspace during session setup or refresh too, set `BASELANE_EXPECTED_WORKSPACE_ID` in the setup command's environment; an MCP client's environment settings are not automatically inherited by a separate terminal. Setup then verifies both the workspace and account query before installing new headers, even without `--verify`. A failed check removes the staged headers and preserves any existing headers and state. This checks the selected workspace, not account ownership, and has the same separate-request race as the connector check.

## Optional agent skill

The repository's [SKILL.md](../SKILL.md) provides workflow guidance for agents that support skills. To install it, create a `baselane-mcp` directory in your agent's skills directory and copy `SKILL.md` into it, following your agent's instructions for the location and any reload required. For example, on a Unix-like system, if your agent uses `~/.agents/skills`:

```sh
mkdir -p ~/.agents/skills/baselane-mcp
cp SKILL.md ~/.agents/skills/baselane-mcp/SKILL.md
```

The skill is optional and does not install or configure the MCP server. Install the server and connect it to your client as described above; use your agent's actual skills directory if it differs from the example. Update the copied skill when you update the server.
