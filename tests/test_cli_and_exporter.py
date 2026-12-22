"""Unit tests for CLI argument handling, LiteLLM/reShapr exporters, and edge cases."""

from __future__ import annotations

import pytest

from mcp_lean.auditor import audit_tools
from mcp_lean.cli import _build_headers, _is_spec_target
from mcp_lean.cli import main as cli_main
from mcp_lean.exporter import build_litellm_suggestions, build_reshapr_plan


def test_build_headers_and_invalid_header(make_cli_args):
    hdrs = _build_headers(
        make_cli_args(
            litellm_key="sk-123",
            reshapr_key="rs-456",
            bearer="tok-789",
            header=["X-Tenant: acme", "X-Env: prod"],
        )
    )
    assert hdrs == {
        "x-litellm-api-key": "Bearer sk-123",
        "x-reshapr-key": "rs-456",
        "Authorization": "Bearer tok-789",
        "X-Tenant": "acme",
        "X-Env": "prod",
    }

    hdrs2 = _build_headers(make_cli_args(litellm_key="Bearer sk-already"))
    assert hdrs2["x-litellm-api-key"] == "Bearer sk-already"

    with pytest.raises(ValueError, match="Invalid header"):
        _build_headers(make_cli_args(header=["MalformedHeader"]))


def test_is_spec_target(fixture_path):
    assert _is_spec_target("https://example.com/openapi.yaml?raw=1")
    assert _is_spec_target("schema.graphql")
    assert _is_spec_target("service.proto")
    assert not _is_spec_target("https://mcp.example.com/mcp")
    assert _is_spec_target(str(fixture_path("graphql_no_ext")))


def test_cli_missing_target_and_invalid_header_exit_2(capsys):
    with pytest.raises(SystemExit) as exc:
        cli_main([])
    assert exc.value.code == 2
    assert "Error: provide an MCP URL" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc2:
        cli_main(["https://example.com/mcp", "-H", "NoColon"])
    assert exc2.value.code == 2
    assert "Invalid header" in capsys.readouterr().err


def test_cli_rich_suggest_reshapr_and_litellm_and_compare_gate(write_openapi_spec, capsys):
    big_p = write_openapi_spec("big.yaml", "Big API", operation_count=22, paginated=False)
    small_p = write_openapi_spec("small.yaml", "Small API", operation_count=1, paginated=True)

    cli_main(["--spec", str(big_p), "--suggest-reshapr", "--suggest-litellm"])
    out = capsys.readouterr().out
    assert "Operation Scoping" in out
    assert "allowed_tools:" in out

    cli_main(["--compare", str(big_p), str(small_p), "--markdown", "--max-tokens", "500"])
    cmp_out = capsys.readouterr().out
    assert "Before vs. After" in cmp_out

    with pytest.raises(SystemExit) as exc:
        cli_main(["--compare", str(big_p), str(small_p), "--json", "--max-tokens", "5"])
    assert exc.value.code == 1


def test_litellm_suggestions_only_emitted_for_bloated_or_high_servers(make_tool):
    lean_rep = audit_tools("http://localhost/mcp", "2026-07-28", {"name": "lean"}, [make_tool()])
    assert build_litellm_suggestions(lean_rep) is None
    assert build_reshapr_plan(lean_rep) == []

    bloated_tools = [make_tool(name=f"svc__op_{i}") for i in range(25)]
    bloated_rep = audit_tools("http://localhost/mcp", "2026-07-28", {"name": "gateway"}, bloated_tools)
    snippet = build_litellm_suggestions(bloated_rep)
    assert snippet is not None
    assert "allowed_tools:" in snippet
    assert "svc:" in snippet
    plan = build_reshapr_plan(bloated_rep)
    assert any(r.finding == "BLOAT_CATALOG" for r in plan)
