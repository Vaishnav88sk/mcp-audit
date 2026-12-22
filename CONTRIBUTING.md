# Contributing to `mcp-lean`

## Local Setup

```bash
git clone https://github.com/Vaishnav88sk/mcp-lean.git && cd mcp-lean
uv venv .venv && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/ruff check src tests && .venv/bin/python -m pytest -v
```

## Project Layout

```text
src/mcp_lean/
├── config.py        # Tunable thresholds, score curves, reference prices, word lists
├── lints.py         # LintCode enum, LINT_RULES registry, and pure static detectors
├── scoring.py       # 4-pillar score math, cost calculation, and projections
├── models.py        # Core dataclasses (ToolAudit, ServerAudit, AuditReport)
├── loaders.py       # Streamable HTTP, stdio, mcp.json, and OpenAPI loaders
├── spec_parsers.py  # Offline GraphQL SDL and gRPC Protobuf parsers
├── exporter.py      # reShapr & LiteLLM plans and YAML blueprint rendering
├── templates/       # Packaged YAML blueprints and HTML report CSS
├── render.py        # Rich terminal, Markdown, and Shields.io badge output
├── html_report.py   # Offline visual HTML report renderer
└── cli.py           # CLI flags and entrypoint
```

## Adding or Tuning a Lint Rule

1. Put any new threshold or word list in `src/mcp_lean/config.py`.
2. Add the lint identifier to `LintCode`, register its pillar/penalty/cap in `LINT_RULES`, and add its detector in `src/mcp_lean/lints.py`.
3. Add matching recommendations in `src/mcp_lean/exporter.py` if applicable.
4. Add unit tests covering both failing and safe edge cases in `tests/test_auditor.py`, and update `docs/grading.md` and `docs/calculations.md`.

## Commits & Pull Requests

- Use simple, conventional commit messages (e.g. `feat:`, `fix:`, `docs:`, `refactor:`, `chore:`).
- Sign off all commits for DCO compliance (`git commit -s`).
- Run `ruff check src tests` and `pytest -v` before opening a PR.
