# CLI & CI Reference

## Usage Examples

### 1. Audit an OpenAPI, GraphQL, or gRPC Protobuf spec offline (file or URL)
```bash
uvx mcp-lean --spec ./openapi.yaml
uvx mcp-lean --spec ./schema.graphql --suggest-reshapr
uvx mcp-lean --spec ./service.proto --suggest-reshapr
uvx mcp-lean --spec https://raw.githubusercontent.com/stripe/openapi/master/openapi/spec3.yaml --suggest-reshapr
```

### 2. Audit any Streamable HTTP MCP server or gateway
```bash
uvx mcp-lean https://mcp.context7.com/mcp --suggest-reshapr

# With Bearer authentication or custom headers
uvx mcp-lean http://localhost:4000/mcp --bearer "$MCP_API_TOKEN"
uvx mcp-lean http://localhost:4000/mcp -H "X-Tenant: acme"
```

### 3. Audit a local `stdio` MCP server
```bash
uvx mcp-lean --stdio "npx -y @modelcontextprotocol/server-filesystem /tmp"
uvx mcp-lean --stdio "npx -y @playwright/mcp@latest"
```

### 4. Audit your IDE `mcp.json` (Claude Desktop, Cursor, VS Code)
```bash
uvx mcp-lean --config ~/.cursor/mcp.json
```

### 5. Compare Before vs. After (`--compare`)
Works with any combination of HTTP endpoints, API specs (OpenAPI, GraphQL, gRPC/Protobuf), or `stdio:<cmd>` targets:
```bash
uvx mcp-lean --compare \
  https://mcp.context7.com/mcp \
  https://mcp.deepwiki.com/mcp
```

### 6. Export a visual HTML report or README badge
```bash
# Self-contained offline HTML report (also works with --compare)
uvx mcp-lean https://mcp.context7.com/mcp --html report.html

# Shields.io Markdown health badge
uvx mcp-lean --spec ./openapi.yaml --badge
```

### 7. GitHub Actions CI Token Budget Gate
Use the composite action:
```yaml
- uses: Vaishnav88sk/mcp-lean@v0.3.0
  with:
    spec: ./openapi.yaml
    max-tokens: 10000
```

Or invoke the CLI directly in CI:
```bash
uvx mcp-lean http://localhost:4000/mcp \
  --bearer "$MCP_API_TOKEN" \
  --max-tokens 10000 \
  --markdown >> "$GITHUB_STEP_SUMMARY"
```

---

## All CLI Flags

| Flag | Description |
|---|---|
| `url` | Streamable HTTP MCP endpoint URL |
| `--spec <path\|url>` | Audit an OpenAPI (YAML/JSON), GraphQL (`.graphql`/`.gql`), or gRPC Protobuf (`.proto`) spec offline |
| `--stdio "<cmd>"` | Spawn and audit a local stdio MCP server |
| `--config <path>` | Audit all enabled servers in a Claude Desktop / Cursor / VS Code `mcp.json` |
| `--compare <A> <B>` | Side-by-side Before vs. After token, grade, and cost diff |
| `--turns-per-day <N>` | Estimated LLM turns/day for monthly cost math (default: `10000`) |
| `--price-per-1m <USD>` | Custom input token price per 1M tokens (default: `4.00`) |
| `--max-tokens <N>` | CI gate: exit with status `1` if total schema tokens exceed `N` |
| `--top <N>` | Number of largest tool schemas to display (default: `10`) |
| `--suggest-reshapr` | Print a quantified improvement plan & read-only example YAML for reShapr |
| `--suggest-litellm` | Print `allowed_tools` scoping snippet for `litellm_config.yaml` |
| `--markdown` | Output GitHub-flavored Markdown report |
| `--html <file>` | Write a self-contained offline visual HTML report to `<file>` |
| `--badge` | Output a Shields.io Markdown health badge |
| `--json` | Output machine-readable JSON |
| `--bearer <token>` | Send `Authorization: Bearer <token>` header |
| `--litellm-key <key>` | Send `x-litellm-api-key: Bearer <key>` header |
| `--reshapr-key <key>` | Send `x-reshapr-key: <key>` header |
| `-H, --header "K: V"` | Extra HTTP header (repeatable) |
| `--timeout <sec>` | HTTP / stdio timeout in seconds (default: `30`) |
| `-V, --version` | Show installed `mcp-lean` version |

---

## Exit Codes

| Code | Meaning |
|---:|---|
| `0` | Audit succeeded (and stayed within `--max-tokens` if set) |
| `1` | Total schema tokens exceeded `--max-tokens` budget (CI gate failure) |
| `2` | Invalid arguments or target could not be audited |
