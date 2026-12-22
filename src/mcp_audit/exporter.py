"""Actionable reShapr & LiteLLM improvement plans and read-only YAML blueprints."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files

from mcp_audit.config import PROJECTION_SLIM_TARGET_TOKENS
from mcp_audit.lints import LintCode
from mcp_audit.models import AuditReport


@lru_cache(maxsize=8)
def _load_template(name: str) -> str:
    return files("mcp_audit.templates").joinpath(name).read_text(encoding="utf-8")

COMPLEXITY_LINTS = (
    LintCode.BLOAT_SCHEMA.value,
    LintCode.HUGE_ENUM.value,
    LintCode.DEEP_NESTING.value,
    LintCode.ACTION_MULTIPLEXER.value,
)
HYGIENE_LINTS = (
    LintCode.LONG_DESC.value,
    LintCode.SCHEMA_NOISE.value,
    LintCode.MISSING_PARAM_DESC.value,
)
SAFETY_LINTS = (
    LintCode.MISSING_ANNOTATIONS.value,
    LintCode.COERCIVE_DESC.value,
    LintCode.UNPROTECTED_DESTRUCTIVE.value,
)


@dataclass
class ReshaprRecommendation:
    finding: str
    feature: str
    detail: str
    impact: str


def build_litellm_suggestions(report: AuditReport) -> str | None:
    """Build a LiteLLM config snippet to restrict bloated catalogs via allowed_tools."""
    bloated = [
        s
        for s in report.servers
        if LintCode.BLOAT_CATALOG.value in s.findings or s.severity in ("CRITICAL", "HIGH")
    ]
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


def _join_phrases(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} or {items[1]}"
    return ", ".join(items[:-1]) + f", or {items[-1]}"


def build_reshapr_plan(report: AuditReport) -> list[ReshaprRecommendation]:
    """Build a quantified, read-only list of how reShapr can address detected MCP issues."""
    recs: list[ReshaprRecommendation] = []

    bloated_servers = [s for s in report.servers if LintCode.BLOAT_CATALOG.value in s.findings]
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
                finding=LintCode.BLOAT_CATALOG.value,
                feature="Operation Scoping",
                detail=(
                    f"{len(bloated_servers)} server(s) expose {total_sprawl_tools} tools "
                    f"({total_sprawl_tokens:,} tokens/turn). Expose only task-relevant operations."
                ),
                impact=impact,
            )
        )

    crud_servers = [s for s in report.servers if LintCode.CRUD_WRAPPER.value in s.findings]
    if crud_servers:
        crud_tools = sum(s.tool_count for s in crud_servers)
        recs.append(
            ReshaprRecommendation(
                finding=LintCode.CRUD_WRAPPER.value,
                feature="Intent-Driven CustomTools & Surface Split",
                detail=(
                    f"{len(crud_servers)} server(s) expose 1:1 REST/CRUD tool clusters ({crud_tools} tools). "
                    "Consolidate common workflows into focused task tools or separate operational and admin surfaces."
                ),
                impact="fewer sequential lookup/mutation round-trips & smaller active tool surface",
            )
        )

    bloated_tools = [t for t in report.tools if any(f in t.findings for f in COMPLEXITY_LINTS)]
    if bloated_tools:
        bloated_tokens = sum(t.schema_tokens for t in bloated_tools)
        est_after = sum(min(t.schema_tokens, PROJECTION_SLIM_TARGET_TOKENS) for t in bloated_tools)
        pct = ((bloated_tokens - est_after) / bloated_tokens * 100.0) if bloated_tokens else 0.0
        names = ", ".join(t.short_name for t in bloated_tools[:3])
        recs.append(
            ReshaprRecommendation(
                finding="BLOAT_SCHEMA / COMPLEXITY",
                feature="reShapr CustomTools",
                detail=(
                    f"{len(bloated_tools)} heavy or polymorphic tool(s) ({names}) consume "
                    f"{bloated_tokens:,} tokens/turn. Wrap with focused, flat task inputs."
                ),
                impact=f"{bloated_tokens:,} -> ~{est_after:,} tokens/turn (-{pct:.0f}% on bloated tools)",
            )
        )

    uuid_tools = [t for t in report.tools if LintCode.UUID_HEAVY_INPUT.value in t.findings]
    if uuid_tools:
        names = ", ".join(t.short_name for t in uuid_tools[:3])
        recs.append(
            ReshaprRecommendation(
                finding=LintCode.UUID_HEAVY_INPUT.value,
                feature="CustomTools (Zero-UUID Ergonomics)",
                detail=(
                    f"{len(uuid_tools)} tool(s) ({names}) require 2+ raw UUIDs or 3+ opaque *_id inputs. "
                    "Accept human-readable keys/slugs where available and resolve foreign keys server-side."
                ),
                impact="fewer intermediate lookup calls & lower ID transcription error risk",
            )
        )

    unbounded_tools = [t for t in report.tools if LintCode.UNBOUNDED_LIST.value in t.findings]
    if unbounded_tools:
        names = ", ".join(t.short_name for t in unbounded_tools[:3])
        recs.append(
            ReshaprRecommendation(
                finding=LintCode.UNBOUNDED_LIST.value,
                feature="ToolsOutputFilters (TOON)",
                detail=(
                    f"{len(unbounded_tools)} list/search tool(s) ({names}) lack pagination and can dump "
                    "large raw JSON responses."
                ),
                impact="~40-60% smaller runtime response payloads via compact + TOON (no backend rewrite)",
            )
        )

    hygiene_tools = [t for t in report.tools if any(f in t.findings for f in HYGIENE_LINTS)]
    if hygiene_tools:
        recs.append(
            ReshaprRecommendation(
                finding="SCHEMA HYGIENE",
                feature="CustomTools Schema Cleanup",
                detail=(
                    f"{len(hygiene_tools)} tool(s) have verbose descriptions, $schema/whitespace noise, "
                    "or undocumented parameters."
                ),
                impact="cleaner tool selection & lower per-turn prompt overhead",
            )
        )

    safety_tools = [t for t in report.tools if any(f in t.findings for f in SAFETY_LINTS)]
    if safety_tools:
        issues: list[str] = []
        if any(LintCode.MISSING_ANNOTATIONS.value in t.findings for t in safety_tools):
            issues.append("lack MCP safety annotations")
        if any(LintCode.COERCIVE_DESC.value in t.findings for t in safety_tools):
            issues.append("use imperative prompt steering")
        if any(LintCode.UNPROTECTED_DESTRUCTIVE.value in t.findings for t in safety_tools):
            issues.append("expose unguarded destructive actions")
        recs.append(
            ReshaprRecommendation(
                finding="SAFETY & GOVERNANCE",
                feature="reShapr MCP Runtime",
                detail=f"{len(safety_tools)} tool(s) {_join_phrases(issues)}.",
                impact="centralized auth/OAuth, scoped read-only surfaces, confirmation guardrails, and clean metadata",
            )
        )

    return recs


def build_reshapr_blueprints(report: AuditReport) -> dict[str, str]:
    """Build read-only example reShapr YAML blueprints illustrating how to fix top detected issues."""
    files: dict[str, str] = {}

    bloated_tools = [t for t in report.tools if any(f in t.findings for f in COMPLEXITY_LINTS)]
    unbounded_tools = [t for t in report.tools if LintCode.UNBOUNDED_LIST.value in t.findings]

    if bloated_tools:
        top = bloated_tools[0]
        svc_name = report.server_info.get("name", "my-service") if top.server == "default" else top.server
        svc_ver = str(report.server_info.get("version") or "1.0")
        keep_params = (top.required_params or top.all_params[:3])[:4] or ["query"]

        files["custom-tools.yaml (example)"] = _load_template("custom-tools.yaml").format(
            tool_name=top.name,
            param_count=top.param_count,
            schema_tokens=top.schema_tokens,
            svc_name=svc_name,
            svc_ver=svc_ver,
            short_name=top.short_name,
            prop_lines="\n".join(f"        {p}:\n          type: string" for p in keep_params),
            req_lines="\n".join(f"        - {p}" for p in keep_params),
            arg_lines="\n".join(f'      {p}: "${{{p}}}"' for p in keep_params),
        )

    filter_targets = bloated_tools[:1] + [t for t in unbounded_tools if t not in bloated_tools[:1]][:2]
    if filter_targets:
        anchor = filter_targets[0]
        svc_name = report.server_info.get("name", "my-service") if anchor.server == "default" else anchor.server
        svc_ver = str(report.server_info.get("version") or "1.0")
        files["output-filters.yaml (example)"] = _load_template("output-filters.yaml").format(
            svc_name=svc_name,
            svc_ver=svc_ver,
            filter_blocks="\n".join(
                f"  {t.short_name}:\n    compact: true\n    convertToToon: true" for t in filter_targets
            ),
        )

    return files
