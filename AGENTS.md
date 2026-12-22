# AGENTS.md — `mcp-lean`

Guidance for AI coding agents working in this repository. Keep changes minimal, grounded in real MCP behavior, and free of speculation.

## Core Principles

- **Pure read-only static auditing:** Never add live tool execution or mutating probes to default CLI runs. `mcp-lean` inspects `tools/list` and offline API specs (OpenAPI, GraphQL, gRPC/Protobuf) safely for CI.
- **No inflated or assumed metrics:** Measure only what actually hits LLM tool-calling APIs (`name`, `description`, `inputSchema`). Do **not** include client-side `outputSchema` in LLM input token counts or cost estimates. Keep heuristic lints conservative to avoid false positives.
- **Python 3.10+ compatibility:** Target `py310` (`pyproject.toml`). Avoid 3.11+-only stdlib APIs (e.g. use `class X(str, Enum)` instead of `StrEnum`).
- **Keep assets out of Python code:** Store YAML blueprints and CSS in `src/mcp_lean/templates/` and load via `importlib.resources.files("mcp_lean.templates")`.

## Architecture

One-way dependency flow (no circular imports):

- `src/mcp_lean/config.py` — All tunable thresholds, score-curve anchors, grade cutoffs, model prices, and detector word lists.
- `src/mcp_lean/lints.py` — `LintCode` enum, declarative `LINT_RULES` registry (`pillar`, `penalty`, `cap`, `scope`), and pure static detectors.
- `src/mcp_lean/scoring.py` — 4-pillar score math (`Budget 30`, `Catalog 20`, `Ergonomics 30`, `Safety 20`), API cost math, and reShapr projections.
- `src/mcp_lean/models.py` — Core dataclasses (`ToolAudit`, `ServerAudit`, `AuditReport`, `CompareReport`, `ReshaprProjection`).
- `src/mcp_lean/loaders.py` & `src/mcp_lean/spec_parsers.py` — Streamable HTTP, stdio, `mcp.json`, OpenAPI, GraphQL SDL, and gRPC Protobuf loaders.
- `src/mcp_lean/exporter.py` & `src/mcp_lean/templates/` — reShapr/LiteLLM recommendations and packaged YAML/CSS templates.
- `src/mcp_lean/render.py`, `src/mcp_lean/html_report.py`, `src/mcp_lean/cli.py` — Rich CLI, Markdown, badge, HTML output, and CLI entrypoint.

## Adding or Changing a Lint Rule

1. Put thresholds or word lists in `src/mcp_lean/config.py`.
2. Add the code to `LintCode`, register its deduction in `LINT_RULES`, and implement the detector in `src/mcp_lean/lints.py`.
3. Add matching guidance in `src/mcp_lean/exporter.py` if actionable.
4. Update `docs/grading.md`, `docs/calculations.md`, and `tests/test_auditor.py` (test both triggering and safe non-triggering cases).

## Verification & Commits

Run before finishing any change:

```bash
.venv/bin/ruff check src tests
.venv/bin/python -m pytest -v
```

If touching `pyproject.toml` or `src/mcp_lean/templates/`, also verify `uv build --wheel` packages all files cleanly.

- Use simple, conventional commit messages (`feat:`, `fix:`, `docs:`, `refactor:`, `chore:`, `ci:`).
- Sign off commits for DCO compliance (`git commit -s`). Do not tag issues or PRs in commit messages.
