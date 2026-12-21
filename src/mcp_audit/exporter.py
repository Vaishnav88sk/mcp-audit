from __future__ import annotations

from dataclasses import dataclass

from mcp_audit.models import AuditReport


@dataclass
class ReshaprRecommendation:
    finding: str
    feature: str
    detail: str
    impact: str


def build_litellm_suggestions(report: AuditReport) -> str | None:
    """Build a LiteLLM config snippet to restrict bloated catalogs via allowed_tools."""
    bloated = [s for s in report.servers if "BLOAT_CATALOG" in s.findings or s.severity in ("CRITICAL", "HIGH")]
    if not bloated:
        return None
    lines = [
        "# Restrict exposed tools per MCP server in litellm_config.yaml",
        "mcp_servers:",
    ]
    for srv in bloated[:2]:
        sample = [t.short_name for t in report.tools if t.server == srv.name][:3]
        lines.append(f"  {srv.name}:")
        lines.append("    allowed_tools:")
        for op in sample:
            lines.append(f"      - {op}")
    return "\n".join(lines) + "\n"


def build_reshapr_plan(report: AuditReport) -> list[ReshaprRecommendation]:
    """Build a quantified, read-only list of how reShapr can address detected MCP issues."""
    recs: list[ReshaprRecommendation] = []

    bloated_servers = [s for s in report.servers if "BLOAT_CATALOG" in s.findings]
    if bloated_servers:
        total_sprawl_tools = sum(s.tool_count for s in bloated_servers)
        total_sprawl_tokens = sum(s.schema_tokens for s in bloated_servers)
        impact = (
            f"~{report.reshapr_projection.projected_tokens:,} tokens/turn "
            f"(-{report.reshapr_projection.projected_reduction_pct:.0f}%)"
            if report.reshapr_projection
            else "typically -70% to -85% schema tokens"
        )
        recs.append(
            ReshaprRecommendation(
                finding="BLOAT_CATALOG",
                feature="Operation Scoping",
                detail=f"{len(bloated_servers)} server(s) expose {total_sprawl_tools} tools ({total_sprawl_tokens:,} tokens/turn). Expose only task-relevant operations.",
                impact=impact,
            )
        )

    bloated_tools = [
        t
        for t in report.tools
        if any(f in t.findings for f in ("BLOAT_SCHEMA", "HUGE_ENUM", "DEEP_NESTING"))
    ]
    if bloated_tools:
        bloated_tokens = sum(t.schema_tokens for t in bloated_tools)
        est_after = sum(min(t.schema_tokens, 95) for t in bloated_tools)
        pct = ((bloated_tokens - est_after) / bloated_tokens * 100.0) if bloated_tokens else 0.0
        names = ", ".join(t.short_name for t in bloated_tools[:3])
        recs.append(
            ReshaprRecommendation(
                finding="BLOAT_SCHEMA / COMPLEXITY",
                feature="reShapr CustomTools",
                detail=f"{len(bloated_tools)} heavy tool(s) ({names}) consume {bloated_tokens:,} tokens/turn. Wrap with focused, flat task inputs.",
                impact=f"{bloated_tokens:,} -> ~{est_after:,} tokens/turn (-{pct:.0f}% on bloated tools)",
            )
        )

    unbounded_tools = [t for t in report.tools if "UNBOUNDED_LIST" in t.findings]
    if unbounded_tools:
        names = ", ".join(t.short_name for t in unbounded_tools[:3])
        recs.append(
            ReshaprRecommendation(
                finding="UNBOUNDED_LIST",
                feature="ToolsOutputFilters (TOON)",
                detail=f"{len(unbounded_tools)} list/search tool(s) ({names}) lack pagination and can dump large raw JSON responses.",
                impact="~40-60% smaller runtime response payloads via compact + TOON (no backend rewrite)",
            )
        )

    hygiene_tools = [
        t
        for t in report.tools
        if any(f in t.findings for f in ("LONG_DESC", "SCHEMA_NOISE", "MISSING_PARAM_DESC"))
    ]
    if hygiene_tools:
        recs.append(
            ReshaprRecommendation(
                finding="SCHEMA HYGIENE",
                feature="CustomTools Schema Cleanup",
                detail=f"{len(hygiene_tools)} tool(s) have verbose descriptions, $schema/whitespace noise, or undocumented parameters.",
                impact="cleaner tool selection & lower per-turn prompt overhead",
            )
        )

    safety_tools = [
        t
        for t in report.tools
        if any(f in t.findings for f in ("MISSING_ANNOTATIONS", "COERCIVE_DESC"))
    ]
    if safety_tools:
        recs.append(
            ReshaprRecommendation(
                finding="SAFETY & GOVERNANCE",
                feature="reShapr MCP Runtime",
                detail=f"{len(safety_tools)} tool(s) lack MCP safety annotations or contain imperative prompt steering.",
                impact="centralized auth/OAuth, quotas, rate limits, and clean tool metadata",
            )
        )

    return recs


def build_reshapr_blueprints(report: AuditReport) -> dict[str, str]:
    """Build read-only example reShapr YAML blueprints illustrating how to fix top detected issues."""
    files: dict[str, str] = {}

    bloated_tools = [
        t
        for t in report.tools
        if any(f in t.findings for f in ("BLOAT_SCHEMA", "HUGE_ENUM", "DEEP_NESTING"))
    ]
    unbounded_tools = [t for t in report.tools if "UNBOUNDED_LIST" in t.findings]

    if bloated_tools:
        top = bloated_tools[0]
        svc_name = (
            report.server_info.get("name", "my-service")
            if top.server == "default"
            else top.server
        )
        svc_ver = str(report.server_info.get("version") or "1.0")
        keep_params = (top.required_params or top.all_params[:3])[:4] or ["query"]

        prop_lines = "\n".join(f"        {p}:\n          type: string" for p in keep_params)
        req_lines = "\n".join(f"        - {p}" for p in keep_params)
        arg_lines = "\n".join(f'      {p}: "${{{p}}}"' for p in keep_params)

        files["custom-tools.yaml (example)"] = (
            f"# Example: shrink '{top.name}' ({top.param_count} params, {top.schema_tokens:,} tokens -> ~85 tokens)\n"
            f"apiVersion: reshapr.io/v1alpha1\n"
            f"kind: CustomTools\n"
            f"service:\n"
            f"  name: {svc_name}\n"
            f'  version: "{svc_ver}"\n'
            f"customTools:\n"
            f"  {top.short_name}_slim:\n"
            f'    tool: "{top.short_name}"\n'
            f'    description: "Task-focused wrapper for {top.short_name}."\n'
            f"    input:\n"
            f"      type: object\n"
            f"      properties:\n"
            f"{prop_lines}\n"
            f"      required:\n"
            f"{req_lines}\n"
            f"    arguments:\n"
            f"{arg_lines}\n"
        )

    filter_targets = bloated_tools[:1] + [t for t in unbounded_tools if t not in bloated_tools[:1]][:2]
    if filter_targets:
        anchor = filter_targets[0]
        svc_name = (
            report.server_info.get("name", "my-service")
            if anchor.server == "default"
            else anchor.server
        )
        svc_ver = str(report.server_info.get("version") or "1.0")
        filter_blocks = "\n".join(
            f"  {t.short_name}:\n    compact: true\n    convertToToon: true"
            for t in filter_targets
        )
        files["output-filters.yaml (example)"] = (
            f"# Example: compact + TOON response filtering (typically -40% to -60% payload tokens)\n"
            f"apiVersion: reshapr.io/v1alpha1\n"
            f"kind: ToolsOutputFilters\n"
            f"service:\n"
            f"  name: {svc_name}\n"
            f'  version: "{svc_ver}"\n'
            f"filters:\n"
            f"{filter_blocks}\n"
        )

    return files
