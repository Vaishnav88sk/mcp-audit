# mcp-lean

[![PyPI](https://img.shields.io/pypi/v/mcp-lean.svg)](https://pypi.org/project/mcp-lean/)
[![Python](https://img.shields.io/pypi/pyversions/mcp-lean.svg)](https://pypi.org/project/mcp-lean/)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](https://github.com/Vaishnav88sk/mcp-lean/blob/main/LICENSE)

**Lighthouse for MCP servers.** Audit any MCP server (**Streamable HTTP**, **stdio**, or IDE **`mcp.json`**) or API contract (**OpenAPI**, **GraphQL**, **gRPC/Protobuf**) for schema token bloat, LLM ergonomics, safety gaps, and API cost—with quantified improvement plans powered by **[reShapr](https://reshapr.io)**.

---

## Why `mcp-lean`?

Every MCP tool definition gets injected into your LLM prompt on **every single turn**.

- Bloated catalogs quietly burn thousands of tokens per turn and degrade tool selection.
- 1:1 REST/CRUD wrappers, polymorphic action multiplexers, UUID-heavy inputs, undocumented params, `$schema` noise, coercive prompts, unguarded destructive ops, and unbounded list tools hurt reliability and blow up runtime context.
- `mcp-lean` scores your MCP setup across **4 transparent pillars** (`Budget`, `Catalog`, `Ergonomics`, `Safety`), shows **context window %** alongside **uncached vs. 90%-cached API cost**, and explains how to fix every issue—pure read-only inspection, zero server changes.

---

## 10-Second Quick Start

Run directly with `uvx` (no clone or install needed):

```bash
uvx mcp-lean https://docs.mcp.cloudflare.com/mcp
```

```text
╭──────────────────────────── mcp-lean — MCP Health Audit ─────────────────────────────╮
│ Target: https://docs.mcp.cloudflare.com/mcp                                          │
│ Server: docs-ai-search 0.5.0  |  Protocol: 2026-07-28                                │
│ Health Grade: A (89/100)                                                             │
│   Budget     ██████████ 30/30    Catalog    ██████████ 20/20                         │
│   Ergonomics ████████░░ 24/30    Safety     ████████░░ 15/20                         │
│ Catalog Total: 2 tools | 994 bytes | 247 schema tokens / turn (0.12% of 200k context)│
│ Est. Monthly API Cost (10,000 turns/day — uncached / 90% cached):                    │
│   GPT-6.3 Astra: $593/mo ($59 cached)   |  Claude Fable 5.2: $593/mo ($59 cached)    │
│   Claude Opus 5.5: $296/mo ($30 cached) |  Gemini 4 Neon: $222/mo ($22 cached)       │
│   Grok 4.7: $148/mo ($15 cached)        |  DeepSeek V4 Pro: $49/mo ($5 cached)       │
│ reShapr Tip: Input schemas are compact, but you can strengthen runtime control       │
│ with TOON output filters for unbounded responses (--suggest-reshapr).                │
╰──────────────────────────────────────────────────────────────────────────────────────╯
```

---

## Common Commands

```bash
# Audit an OpenAPI, GraphQL, or gRPC Protobuf spec offline & see quantified reShapr savings
uvx mcp-lean --spec ./openapi.yaml --suggest-reshapr
uvx mcp-lean --spec ./schema.graphql --suggest-reshapr
uvx mcp-lean --spec ./service.proto --suggest-reshapr

# Audit a local stdio MCP server or your IDE mcp.json
uvx mcp-lean --stdio "npx -y @modelcontextprotocol/server-filesystem /tmp"
uvx mcp-lean --config ~/.cursor/mcp.json

# Export a self-contained offline visual HTML report
uvx mcp-lean https://mcp.context7.com/mcp --html report.html

# Compare Before vs. After (HTTP, OpenAPI, GraphQL, gRPC, or stdio)
uvx mcp-lean --compare https://mcp.context7.com/mcp https://mcp.deepwiki.com/mcp

# Enforce a token budget in CI (exits 1 if exceeded)
uvx mcp-lean --spec ./openapi.yaml --max-tokens 10000 --markdown >> "$GITHUB_STEP_SUMMARY"
```

Or install permanently with `pip install mcp-lean` / `uv tool install mcp-lean`.

---

## How reShapr Helps

Pass `--suggest-reshapr` on any audit to see a finding-by-finding improvement breakdown (with estimated token/payload savings) plus read-only example YAML for **[reShapr](https://github.com/reshaprio/reshapr)**:

- **Bloated catalogs & heavy schemas** → `CustomTools` & operation scoping (`-70%` to `-90%+` input tokens)
- **Unbounded list/search tools** → `ToolsOutputFilters` with TOON (`~40–60%` smaller live responses, zero backend rewrite)
- **Missing safety annotations & governance** → centralized OAuth/API keys, quotas, and clean tool metadata

---

## Documentation

- **[How Calculations Work](./docs/calculations.md)** — exact formulas & worked examples for tokens, 4-pillar scores, visual bars, API cost, and projected savings
- **[Grading, Lints & Cost Model](./docs/grading.md)** — 4-pillar 100-point rubric, all 18 lint codes, uncached vs. cached API cost formula, and projection rules
- **[CLI & CI Reference](./docs/cli.md)** — all flags, exit codes, `--html` / `--badge` / `--compare` examples, and GitHub Actions setup

---

## Development

```bash
git clone https://github.com/Vaishnav88sk/mcp-lean.git && cd mcp-lean
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/ruff check src tests && .venv/bin/python -m pytest -v
```

Key modules under `src/mcp_lean/`: `config.py` (thresholds & prices), `lints.py` (18 static rules), `scoring.py` (4-pillar math & projections), `loaders.py` / `spec_parsers.py` (HTTP, stdio, `mcp.json`, OpenAPI/GraphQL/gRPC), `exporter.py` + `templates/` (reShapr YAML blueprints & report CSS), and `render.py` / `html_report.py`.

## License

Apache 2.0 — see [LICENSE](https://github.com/Vaishnav88sk/mcp-lean/blob/main/LICENSE).
