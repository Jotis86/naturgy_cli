# `naturgy` MCP server

`naturgy mcp` (or the `naturgy-mcp` entrypoint) starts a read-only stdio MCP server so AI agents
can query your Naturgy España account without shell access.

## Installation

Install the optional `mcp` extra:

```bash
uv tool install 'naturgy-cli[mcp]'
```

Sign in once from your terminal before calling tools:

```bash
naturgy auth login
```

The MCP server reads the token file on every tool call (using the same lookup order as the CLI,
including `$NATURGY_TOKENS_FILE` and `--tokens`). When the daily session expires, run
`naturgy auth login` again in your terminal — you do not need to restart the MCP server.

## Client configuration

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "naturgy": {
      "command": "naturgy",
      "args": ["mcp"]
    }
  }
}
```

For other MCP clients, use `naturgy mcp` (or `naturgy-mcp`) over stdio. You can pass global CLI
flags before `mcp`, for example `naturgy --tokens /path/to/tokens.json mcp`.

## Tools

| Tool | Equivalent CLI command |
| --- | --- |
| `naturgy_auth_status(check?)` | `naturgy auth status [--check]` |
| `naturgy_me()` | `naturgy me` |
| `naturgy_supplies(supply?)` | `naturgy supplies [--supply ...]` |
| `naturgy_consumption(period?, date_from?, date_to?, family?, supply?)` | `naturgy consumption` |
| `naturgy_readings(supply?)` | `naturgy readings` |
| `naturgy_debt(supply?)` | `naturgy debt` |
| `naturgy_cases()` | `naturgy cases` |
| `naturgy_invoices_list(supply?)` | `naturgy invoices list` |
| `naturgy_invoices_show(invoice_id)` | `naturgy invoices show <id>` |
| `naturgy_battery_status()` | `naturgy battery status` |
| `naturgy_battery_history(page?, limit?, supply?)` | `naturgy battery history` |
| `naturgy_battery_evolution(year?)` | `naturgy battery evolution` |
| `naturgy_battery_assignments(supply?)` | `naturgy battery assignments` |

Every tool returns a JSON object. Errors (expired session, rate limit, invalid arguments) are
returned as `{"error": {...}}` instead of raising an exception, so the agent can explain what
happened.

## Safety and limits

- **Strictly read-only:** `naturgy invoices claim` is not exposed.
- **No filesystem writes:** `naturgy invoices download` is not exposed.
- **Manual sign-in only:** `auth login`, `auth logout`, and `auth import` are not exposed; your
  password is always entered directly in a terminal.
- **Normalized output only:** `--raw` is not exposed, so IBANs stay masked.
