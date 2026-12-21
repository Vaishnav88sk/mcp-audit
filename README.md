# mcp-lean

[![PyPI](https://img.shields.io/pypi/v/mcp-lean.svg)](https://pypi.org/project/mcp-lean/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-lean.svg)](https://pypi.org/project/mcp-lean/)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/Vaishnav88sk/mcp-audit/blob/main/LICENSE)

**Lighthouse for MCP servers.** Audit any MCP server (**Streamable HTTP**, **stdio**, or IDE **`mcp.json`**) or **OpenAPI spec** for schema token bloat, LLM ergonomics issues, and monthly input token cost—with projected savings and ready-to-apply remediation configs for **[reShapr](https://github.com/reshaprio/reshapr)**.

---

## Why `mcp-lean`?

Every tool exposed by an MCP server gets injected into your LLM's prompt on **every single turn**—before the user even types a message.

- Wrapping a raw 40-endpoint API can quietly burn **15,000–50,000+ input tokens per turn** (thousands of dollars/month at scale).
- Deeply nested JSON schemas, giant enums, overlapping descriptions, and unbounded list endpoints confuse tool selection and flood context windows.

`mcp-lean` measures the exact schema footprint, scores your server from **`A+` to `F`**, flags ergonomics issues, and generates ready-to-run fixes to cut context bloat by up to 90%+.

---

## 10-Second Quick Start

Try it right now with zero install or local files:

```bash
uvx mcp-lean --spec https://petstore3.swagger.io/api/v3/openapi.json
```

### Sample Output

```text
╭──────────────────────── mcp-lean — MCP Health Audit ─────────────────────────╮
│ Target: https://petstore3.swagger.io/api/v3/openapi.json                     │
│ Server: Swagger Petstore - OpenAPI 3.0 1.0.27 | Protocol: openapi-3.0.4      │
│ Health Grade: A (86/100)                                                     │
│ Catalog Total: 19 tools  |  6,897 bytes  |  1,636 schema tokens / turn       │
│ Est. Monthly Cost (10,000 turns/day):                                        │
│   GPT-6.3 Astra: $3,926/mo | Claude Fable 5.2: $3,926/mo | Claude Opus 5.5: $1,963/mo
│   Gemini 4 Neon: $1,472/mo | Grok 4.7: $982/mo           | DeepSeek V4 Pro: $324/mo
│ Projected with reShapr: ~689 tokens/turn (-58% | Est. Grade A+ | Save ~$1,136/mo)
╰──────────────────────────────────────────────────────────────────────────────╯
```

---

## Installation

```bash
# Run directly without installing (recommended)
uvx mcp-lean --help

# Or install globally with pip / uv
pip install mcp-lean
uv tool install mcp-lean
```

Requires Python `3.10+`.

---

## What It Checks

- **MCP Health Grade (`A+` to `F`, `0–100`):** Transparent 4-pillar score across **Budget (`30`)**, **Catalog (`20`)**, **Ergonomics (`30`)**, and **Safety & Output (`20`)**.
- **Multi-Model Monthly Cost:** Compares estimated monthly schema spend across **GPT-6.3 Astra**, **Claude Fable 5.2**, **Claude Opus 5.5**, **Gemini 4 Neon**, **Grok 4.7**, and **DeepSeek V4 Pro** (or any custom rate via `--price-per-1m`).
- **Projected Savings:** Estimates achievable token, grade, and monthly cost reductions with [reShapr](https://github.com/reshaprio/reshapr) catalog scoping and custom tools.
- **LLM Ergonomics Lints:**

| Lint Code | Trigger | Why It Matters |
|---|---|---|
| `BLOAT_CATALOG` | Server exposes >20 tools | Tool sprawl degrades model selection accuracy and inflates prompt cost |
| `BLOAT_SCHEMA` | Tool ≥500 tokens or >10 params | Overloaded parameter schemas waste tokens and cause argument hallucinations |
| `HUGE_ENUM` | Enum with >15 values | Giant enum lists bloat input schemas every turn |
| `DEEP_NESTING` | JSON Schema depth ≥4 | Deeply nested objects are error-prone for LLMs to construct |
| `AMBIGUOUS_NAMES` | Duplicate short names across servers | Causes cross-server tool collisions in multi-MCP gateways |
| `OVERLAPPING_DESC` | Duplicate descriptions across tools | Confuses the LLM when deciding which tool to invoke |
| `UNBOUNDED_LIST` | List/search tool missing pagination params | Risk of dumping huge raw JSON payloads into context |
| `MISSING_PARAM_DESC` | Tool parameter lacks a `description` | Forces the LLM to guess parameter formats and constraints |
| `SCHEMA_NOISE` | Redundant `$schema` URI or raw tab/newline bloat | Wastes input tokens on boilerplate with zero LLM value |
| `MISSING_ANNOTATIONS` | Missing MCP safety hints (`readOnlyHint`, etc.) | Clients can't distinguish safe reads from destructive writes |
| `COERCIVE_DESC` | Imperative steering (`ALWAYS`/`MUST`/`NEVER`) | Prompt-hijacking / tool-poisoning smell in tool descriptions |
| `MISSING_DESC` / `LONG_DESC` | Empty or >300-char description | Missing intent or unnecessarily verbose prose |

---

## Usage Examples

### 1. Audit an OpenAPI spec offline (no running server needed)
```bash
uvx mcp-lean --spec ./openapi.yaml
```

### 2. Audit a local `stdio` MCP server
```bash
uvx mcp-lean --stdio "npx -y @modelcontextprotocol/server-filesystem /tmp"
```

### 3. Audit your entire IDE `mcp.json` (Claude Desktop, Cursor, VS Code)
```bash
uvx mcp-lean --config ~/.cursor/mcp.json
```

### 4. Audit any Streamable HTTP MCP server or gateway
```bash
uvx mcp-lean http://localhost:4000/mcp \
  --bearer "$MCP_API_TOKEN" \
  --suggest-reshapr
```

### 5. Compare Before vs. After (`--compare`)
Works with any mix of HTTP endpoints, OpenAPI specs, or `stdio:<cmd>` targets:
```bash
uvx mcp-lean --compare \
  http://localhost:7777/mcp/reshapr/open-meteo-raw-1-0-default \
  http://localhost:7777/mcp/reshapr/open-meteo-custom-1-0-default
```

### 6. Export an offline visual HTML report or README Health Badge
```bash
# Self-contained offline HTML report (grade ring, pillar bars, cost cards, lints)
uvx mcp-lean --spec ./openapi.yaml --html report.html

# Shareable Shields.io badge
uvx mcp-lean --spec ./openapi.yaml --badge
```

### 7. Enforce Token Budgets in GitHub Actions CI
Use the composite action:
```yaml
- uses: Vaishnav88sk/mcp-audit@v0.1.3
  with:
    spec: ./openapi.yaml
    max-tokens: 10000
```

Or run the CLI directly to publish a PR summary:
```bash
uvx mcp-lean http://localhost:4000/mcp \
  --bearer "$MCP_API_TOKEN" \
  --max-tokens 10000 \
  --markdown >> "$GITHUB_STEP_SUMMARY"
```

---

## Fixing Bloat with reShapr

When `mcp-lean` detects bloated catalogs, complex schemas, or unbounded list tools, it can generate starter **[reShapr](https://github.com/reshaprio/reshapr)** resources to slim both input schemas and response payloads (with TOON compression):

```bash
# 1. Audit and export custom-tools.yaml, output-filters.yaml, and apply.sh
uvx mcp-lean --spec ./openapi.yaml --export-reshapr ./reshapr-fixes

# 2. Review and attach to your reShapr service
cd ./reshapr-fixes && ./apply.sh

# 3. Verify your Before vs. After savings
uvx mcp-lean --compare ./openapi.yaml http://localhost:7777/mcp/reshapr/my-service-1-0-default
```

---

## CLI Reference

| Flag | Description |
|---|---|
| `url` | Streamable HTTP MCP endpoint URL |
| `--spec <path\|url>` | Audit an OpenAPI 3.x / Swagger 2.0 YAML or JSON file offline |
| `--stdio "<cmd>"` | Spawn and audit a local stdio MCP server |
| `--config <path>` | Audit all enabled servers in a Claude Desktop / Cursor / VS Code `mcp.json` |
| `--compare <A> <B>` | Side-by-side Before vs. After token, grade, and cost diff |
| `--turns-per-day <N>` | Estimated LLM turns/day for monthly cost math (default: `10000`) |
| `--price-per-1m <USD>` | Custom input token price per 1M tokens (default: `4.00`) |
| `--max-tokens <N>` | CI gate: exit with status `1` if total schema tokens exceed `N` |
| `--top <N>` | Number of largest tool schemas to display (default: `10`) |
| `--suggest-litellm` | Print `allowed_tools` scoping snippet for `litellm_config.yaml` |
| `--suggest-reshapr` | Print starter `CustomTools` & `ToolsOutputFilters` YAML |
| `--export-reshapr <dir>` | Write `custom-tools.yaml`, `output-filters.yaml`, and `apply.sh` to `<dir>` |
| `--markdown` | Output GitHub-flavored Markdown report |
| `--html <file>` | Write a self-contained offline visual HTML report to `<file>` |
| `--badge` | Output a Shields.io Markdown health badge |
| `--json` | Output machine-readable JSON |
| `--litellm-key` / `--reshapr-key` / `--bearer` / `-H` | Authentication and custom HTTP headers |
| `--timeout <sec>` | Request / stdio timeout in seconds (default: `30`) |

### Exit Codes

- `0` — Audit succeeded (and stayed within `--max-tokens` if set)
- `1` — Total schema tokens exceeded `--max-tokens` budget (CI gate failure)
- `2` — Invalid arguments or target could not be audited

---

## Development

```bash
git clone https://github.com/Vaishnav88sk/mcp-audit.git
cd mcp-audit
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest -v
```

## License

Apache 2.0 — see [LICENSE](https://github.com/Vaishnav88sk/mcp-audit/blob/main/LICENSE).
