# reshapr-mcp-audit

Audit any Streamable HTTP MCP gateway (**LiteLLM**, **Agentgateway**, **reShapr**, or any remote MCP server) for **schema token bloat**, **estimated monthly LLM spend**, and **tool ergonomics issues**—and auto-generate **reShapr** context-control fixes (`--io`, `CustomTools`, `ToolsOutputFilters` + TOON).

## Why?

Every MCP tool definition registered in a gateway is sent to the LLM on **every single turn** before any tool is even called. A single unfiltered enterprise API (like GitHub GraphQL) can add **80,000+ schema tokens per turn**—slowing down responses, hurting tool selection accuracy, and inflating LLM bills.

`reshapr-mcp-audit` connects read-only to your MCP endpoint (supporting both stateless **MCP `2026-07-28`** and legacy **`2025-11-25`**), tokenizes every tool schema with `o200k_base`, and shows exactly which servers and tools are burning your context window.

## Install / Run

```bash
# Run locally with uv
uv venv .venv && uv pip install --python .venv/bin/python -e .

# Or once published to PyPI:
uvx reshapr-mcp-audit http://localhost:4000/mcp --litellm-key sk-...
```

## Usage

### Audit a LiteLLM MCP Gateway
```bash
reshapr-mcp-audit http://localhost:4000/mcp \
  --litellm-key sk-demo-litellm-local \
  --suggest-reshapr
```

### Audit a reShapr Exposition directly
```bash
reshapr-mcp-audit http://localhost:7777/mcp/reshapr/open-meteo-raw-1-0-default \
  --reshapr-key <your-key>
```

### Use as a CI/CD Token Budget Gate
Fail a build if total MCP schema tokens exceed your budget (e.g. `10,000` tokens):
```bash
reshapr-mcp-audit http://localhost:4000/mcp \
  --litellm-key "$LITELLM_MASTER_KEY" \
  --max-tokens 10000
```

### JSON output for dashboards & scripts
```bash
reshapr-mcp-audit http://localhost:4000/mcp --litellm-key "$LITELLM_MASTER_KEY" --json
```
