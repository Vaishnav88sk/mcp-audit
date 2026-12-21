# reshapr-mcp-audit

Audit any Streamable HTTP MCP gateway (**LiteLLM**, **Agentgateway**, **reShapr**) or **OpenAPI spec** for schema token bloat, LLM ergonomics issues, and monthly input token spend—and export ready-to-attach **reShapr** context-control fixes.

## What It Checks

- **MCP Health Grade (`A+` to `F`, `0–100`):** Instant quality score based on token budget, catalog size, and schema complexity.
- **Multi-Model Monthly Cost:** Compares estimated input token spend across **GPT-4o**, **Claude Sonnet**, and **Gemini 2.5 Pro**.
- **LLM Ergonomics Lints:**
  - `BLOAT_CATALOG` — server exposes >20 tools
  - `BLOAT_SCHEMA` — tool schema ≥500 tokens or >10 parameters
  - `HUGE_ENUM` — enum with >15 values
  - `DEEP_NESTING` — JSON Schema nesting depth ≥4
  - `AMBIGUOUS_NAMES` — duplicate tool names across multiple upstream servers
  - `MISSING_DESC` / `LONG_DESC` — missing or overly verbose descriptions
- **Offline OpenAPI Audit (`--spec`):** Check any local or remote OpenAPI YAML/JSON file before deploying an MCP server.
- **Before vs. After Comparison (`--compare`):** Side-by-side token, grade, and dollar savings diff.
- **Auto-Export reShapr Fixes (`--export-reshapr`):** Writes `custom-tools.yaml`, `output-filters.yaml`, and `apply.sh` straight to disk.
- **CI/CD Ready (`--max-tokens` + `--markdown` + `--json`):** Enforce token budgets in GitHub Actions and publish Markdown summaries.

## Install

```bash
uv venv .venv && uv pip install --python .venv/bin/python -e .
```

## Examples

### 1. Audit a LiteLLM MCP Gateway (with reShapr fix suggestions)
```bash
reshapr-mcp-audit http://localhost:4000/mcp \
  --litellm-key "$LITELLM_MASTER_KEY" \
  --suggest-reshapr
```

### 2. Audit an OpenAPI spec offline (no running MCP server needed)
```bash
reshapr-mcp-audit --spec ./openapi.yaml --export-reshapr ./reshapr-fixes
```

### 3. Compare Before vs. After (e.g., Raw vs. reShapr CustomTool)
```bash
reshapr-mcp-audit --compare \
  http://localhost:7777/mcp/reshapr/open-meteo-raw-1-0-default \
  http://localhost:7777/mcp/reshapr/open-meteo-custom-1-0-default
```

### 4. GitHub Actions CI Token Budget Gate + PR Summary
```bash
reshapr-mcp-audit http://localhost:4000/mcp \
  --litellm-key "$LITELLM_MASTER_KEY" \
  --max-tokens 10000 \
  --markdown >> "$GITHUB_STEP_SUMMARY"
```

## Development

```bash
uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/pytest -v
```
