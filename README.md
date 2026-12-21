# mcp-lean

[![PyPI](https://img.shields.io/pypi/v/mcp-lean)](https://pypi.org/project/mcp-lean/)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

Audit any MCP server (**Streamable HTTP**, **stdio**, or IDE **`mcp.json`**) or **OpenAPI spec** for schema token bloat, LLM ergonomics issues, and monthly input token spend—with projected savings and ready-to-apply fixes for **LiteLLM** and **reShapr**.

## What It Checks

- **MCP Health Grade (`A+` to `F`, `0–100`):** Instant quality score based on token budget, catalog size, and schema complexity.
- **Multi-Model Monthly Cost:** Compares estimated input token spend across **GPT-6.3 Astra**, **Claude Fable 5.2**, **Claude Opus 5.5**, **Gemini 4 Neon**, **Grok 4.7**, and **DeepSeek V4 Pro** (or any custom rate via `--price-per-1m`).
- **Projected reShapr Savings:** Automatically estimates the token, grade, and monthly cost improvement achievable with **reShapr** custom tools and catalog scoping.
- **LLM Ergonomics Lints:**
  - `BLOAT_CATALOG` — server exposes >20 tools
  - `BLOAT_SCHEMA` — tool schema ≥500 tokens or >10 parameters
  - `HUGE_ENUM` — enum with >15 values
  - `DEEP_NESTING` — JSON Schema nesting depth ≥4
  - `AMBIGUOUS_NAMES` — duplicate tool names across multiple upstream servers
  - `OVERLAPPING_DESC` — duplicate descriptions across tools that confuse LLM selection
  - `UNBOUNDED_LIST` — list/search tools missing pagination or limit parameters (high raw-response bloat risk)
  - `MISSING_DESC` / `LONG_DESC` — missing or overly verbose descriptions
- **Audit Anywhere:**
  - Streamable HTTP MCP gateways (**LiteLLM**, **Agentgateway**, **reShapr**)
  - Local **stdio** MCP servers (`--stdio`)
  - Claude Desktop / Cursor / VS Code **`mcp.json`** configs (`--config`)
  - Offline **OpenAPI** YAML/JSON specs (`--spec`)
- **Before vs. After Comparison (`--compare`):** Side-by-side token, grade, and dollar savings diff.
- **Actionable Fixes:**
  - `--suggest-litellm` — generates `allowed_tools` scoping for `litellm_config.yaml`
  - `--suggest-reshapr` / `--export-reshapr <dir>` — generates `custom-tools.yaml`, `output-filters.yaml` (with TOON), and `apply.sh` to shrink schemas & responses by 90%+
- **CI/CD & Badges (`--max-tokens`, `--markdown`, `--badge`, `--json`):** Enforce token budgets in GitHub Actions, publish PR summaries, and generate Shields.io health badges.

## Install / Run

```bash
# Run directly with uvx (no clone needed)
uvx mcp-lean --spec ./openapi.yaml

# Or install with pip / uv
pip install mcp-lean

# Or install locally from source
uv venv .venv && uv pip install --python .venv/bin/python -e .
```

## Examples

### 1. Audit an OpenAPI spec offline & export reShapr fixes
```bash
uvx mcp-lean --spec ./openapi.yaml --export-reshapr ./reshapr-fixes
```

### 2. Audit a local stdio MCP server
```bash
uvx mcp-lean --stdio "npx -y @modelcontextprotocol/server-filesystem /tmp"
```

### 3. Audit your entire Claude Desktop / Cursor `mcp.json`
```bash
uvx mcp-lean --config ~/.cursor/mcp.json
```

### 4. Audit a LiteLLM MCP Gateway
```bash
uvx mcp-lean http://localhost:4000/mcp \
  --litellm-key "$LITELLM_MASTER_KEY" \
  --suggest-litellm \
  --suggest-reshapr
```

### 5. Compare Before vs. After
```bash
uvx mcp-lean --compare \
  http://localhost:7777/mcp/reshapr/open-meteo-raw-1-0-default \
  http://localhost:7777/mcp/reshapr/open-meteo-custom-1-0-default
```

### 6. Generate a README Health Badge
```bash
uvx mcp-lean --spec ./openapi.yaml --badge
```

### 7. GitHub Actions CI Token Budget Gate
```yaml
- uses: Vaishnav88sk/mcp-audit@v0.1.1
  with:
    spec: ./openapi.yaml
    max-tokens: 10000
```

Or run the CLI directly in CI:
```bash
uvx mcp-lean http://localhost:4000/mcp \
  --litellm-key "$LITELLM_MASTER_KEY" \
  --max-tokens 10000 \
  --markdown >> "$GITHUB_STEP_SUMMARY"
```

## Development

```bash
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```
