"""Pure 4-pillar scoring, cost modeling, and report assembly."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import tiktoken

from mcp_audit.config import (
    BUDGET_TOKEN_ANCHORS,
    CATALOG_TOOL_ANCHORS,
    CRITICAL_SCORE_CAP,
    CRITICAL_TOKENS,
    CRITICAL_TOOLS,
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_PRICE_PER_1M_INPUT,
    DEFAULT_TURNS_PER_DAY,
    DENSITY_PENALTY_MAX,
    DENSITY_PENALTY_START_TOKENS,
    DENSITY_PENALTY_STEP_TOKENS,
    GRADE_THRESHOLDS,
    HIGH_TOKENS,
    HIGH_TOOLS,
    MEDIUM_TOKENS,
    MISSING_ANNOTATIONS_MAX_PENALTY,
    MISSING_ANNOTATIONS_MIN_PENALTY,
    MODEL_PRICES_PER_1M,
    PILLAR_MAX,
    PROJECTION_LONG_DESC_MAX_SAVE,
    PROJECTION_LONG_DESC_MIN_TOKENS,
    PROJECTION_LONG_DESC_SAVE_RATIO,
    PROJECTION_MIN_REDUCTION_PCT,
    PROJECTION_MIN_TOKENS_SAVED,
    PROJECTION_SCOPE_TARGET_TOOLS,
    PROJECTION_SCOPE_TRIGGER_TOOLS,
    PROJECTION_SKIP_SCORE,
    PROJECTION_SKIP_TOKENS,
    PROJECTION_SLIM_TARGET_TOKENS,
    PROMPT_CACHE_DISCOUNT,
)
from mcp_audit.lints import (
    LINT_RULES,
    LintCode,
    evaluate_global_lints,
    evaluate_server_lints,
    evaluate_tool_lints,
    inspect_schema_structure,
)
from mcp_audit.models import (
    AuditReport,
    CompareReport,
    ReshaprProjection,
    ServerAudit,
    ToolAudit,
)


def _split_server_prefix(tool_name: str, is_gateway: bool) -> tuple[str, str]:
    if not is_gateway:
        return "default", tool_name
    for sep in ("__", "-"):
        if sep in tool_name:
            srv, short = tool_name.split(sep, 1)
            if srv and short:
                return srv, short
    return "default", tool_name


def _estimate_monthly_cost(tokens: int, turns_per_day: int, price_per_1m: float) -> float:
    return (tokens * turns_per_day * 30 / 1_000_000.0) * price_per_1m


def _piecewise_curve(val: float, anchors: tuple[tuple[int, float], ...]) -> float:
    """Linearly interpolate a value along monotonically increasing (x, y) anchor points."""
    if val <= anchors[0][0]:
        return anchors[0][1]
    for (x0, y0), (x1, y1) in zip(anchors, anchors[1:], strict=False):
        if val <= x1:
            return y0 + (y1 - y0) * ((val - x0) / (x1 - x0))
    return anchors[-1][1]


def _score_to_grade(score: int) -> str:
    for min_score, grade in GRADE_THRESHOLDS:
        if score >= min_score:
            return grade
    return "F"


def _server_severity(schema_tokens: int, tool_count: int) -> str:
    if schema_tokens >= CRITICAL_TOKENS or tool_count > CRITICAL_TOOLS:
        return "CRITICAL"
    if schema_tokens >= HIGH_TOKENS or tool_count > HIGH_TOOLS:
        return "HIGH"
    if schema_tokens >= MEDIUM_TOKENS:
        return "MEDIUM"
    return "OK"


def _deduct_pillar_rules(
    pillar: str,
    tools: list[ToolAudit],
    servers: list[ServerAudit],
    global_findings: list[str],
) -> int:
    """Sum capped penalties for all declarative lint rules belonging to `pillar`."""
    total_penalty = 0
    for rule in LINT_RULES.values():
        if rule.pillar != pillar:
            continue
        code = rule.code.value
        if rule.scope == "tool":
            hits = sum(1 for t in tools if code in t.findings)
            total_penalty += min(rule.cap, hits * rule.penalty)
        elif rule.scope == "server":
            if any(code in s.findings for s in servers):
                total_penalty += min(rule.cap, rule.penalty)
        elif rule.scope == "global":
            if code in global_findings:
                total_penalty += min(rule.cap, rule.penalty)
    return total_penalty


def _compute_score_and_grade(
    total_tokens: int,
    total_tools: int,
    servers: list[ServerAudit],
    tools: list[ToolAudit],
    global_findings: list[str],
) -> tuple[int, str, dict[str, int]]:
    """Compute a 0-100 score across Budget (30), Catalog (20), Ergonomics (30), and Safety (20)."""
    if total_tools == 0:
        return 0, "F", {"budget": 0, "catalog": 0, "ergonomics": 0, "safety": 0}

    # 1. Budget (0-30): piecewise token curve + per-tool density penalty
    budget_f = _piecewise_curve(total_tokens, BUDGET_TOKEN_ANCHORS)
    avg_tokens = total_tokens / total_tools
    if avg_tokens > DENSITY_PENALTY_START_TOKENS:
        budget_f -= min(
            DENSITY_PENALTY_MAX,
            (avg_tokens - DENSITY_PENALTY_START_TOKENS) / DENSITY_PENALTY_STEP_TOKENS,
        )
    budget = max(0, min(PILLAR_MAX["budget"], int(round(budget_f))))

    # 2. Catalog (0-20): tool-count curve minus server-level catalog rules (e.g. CRUD_WRAPPER)
    catalog_f = _piecewise_curve(total_tools, CATALOG_TOOL_ANCHORS)
    catalog_f -= _deduct_pillar_rules("catalog", tools, servers, global_findings)
    catalog = max(0, min(PILLAR_MAX["catalog"], int(round(catalog_f))))

    # 3. Ergonomics (0-30): driven by declarative LINT_RULES
    ergo = PILLAR_MAX["ergonomics"] - _deduct_pillar_rules("ergonomics", tools, servers, global_findings)
    ergo = max(0, min(PILLAR_MAX["ergonomics"], ergo))

    # 4. Safety & Output Control (0-20): declarative rules + proportional MISSING_ANNOTATIONS
    safety = PILLAR_MAX["safety"] - _deduct_pillar_rules("safety", tools, servers, global_findings)
    missing_ann = sum(1 for t in tools if LintCode.MISSING_ANNOTATIONS.value in t.findings)
    if missing_ann:
        safety -= min(
            MISSING_ANNOTATIONS_MAX_PENALTY,
            max(
                MISSING_ANNOTATIONS_MIN_PENALTY,
                int(round((missing_ann / total_tools) * MISSING_ANNOTATIONS_MAX_PENALTY)),
            ),
        )
    safety = max(0, min(PILLAR_MAX["safety"], safety))

    score = budget + catalog + ergo + safety
    if any(s.severity == "CRITICAL" for s in servers):
        score = min(score, CRITICAL_SCORE_CAP)
    score = max(0, min(100, score))

    return score, _score_to_grade(score), {
        "budget": budget,
        "catalog": catalog,
        "ergonomics": ergo,
        "safety": safety,
    }


def _compute_reshapr_projection(
    total_tokens: int,
    current_score: int,
    by_server: dict[str, list[ToolAudit]],
    turns_per_day: int,
    price_per_1m: float,
    current_cost: float,
    current_model_costs: dict[str, float],
) -> ReshaprProjection | None:
    """Estimate achievable token & cost reduction using reShapr catalog scoping + CustomTools."""
    if total_tokens <= 0 or (current_score >= PROJECTION_SKIP_SCORE and total_tokens < PROJECTION_SKIP_TOKENS):
        return None

    slim_triggers = (
        LintCode.BLOAT_SCHEMA.value,
        LintCode.HUGE_ENUM.value,
        LintCode.DEEP_NESTING.value,
        LintCode.ACTION_MULTIPLEXER.value,
    )
    projected_tools = 0
    projected_tokens = 0
    for srv_tools in by_server.values():
        slimmed: list[int] = []
        for t in srv_tools:
            if any(f in t.findings for f in slim_triggers):
                slimmed.append(min(t.schema_tokens, PROJECTION_SLIM_TARGET_TOKENS))
            elif LintCode.LONG_DESC.value in t.findings:
                saved = min(PROJECTION_LONG_DESC_MAX_SAVE, int(t.schema_tokens * PROJECTION_LONG_DESC_SAVE_RATIO))
                slimmed.append(max(PROJECTION_LONG_DESC_MIN_TOKENS, t.schema_tokens - saved))
            else:
                slimmed.append(t.schema_tokens)

        if len(srv_tools) > PROJECTION_SCOPE_TRIGGER_TOOLS:
            avg_tokens = sum(slimmed) / len(slimmed)
            projected_tools += PROJECTION_SCOPE_TARGET_TOOLS
            projected_tokens += int(round(avg_tokens * PROJECTION_SCOPE_TARGET_TOOLS))
        else:
            projected_tools += len(srv_tools)
            projected_tokens += sum(slimmed)

    tokens_saved = total_tokens - projected_tokens
    if tokens_saved < PROJECTION_MIN_TOKENS_SAVED:
        return None
    reduction_pct = tokens_saved / total_tokens * 100.0
    if reduction_pct < PROJECTION_MIN_REDUCTION_PCT:
        return None

    proj_score, proj_grade, _ = _compute_score_and_grade(projected_tokens, projected_tools, [], [], [])
    proj_cost = _estimate_monthly_cost(projected_tokens, turns_per_day, price_per_1m)
    model_savings = {
        m: max(0.0, current_model_costs[m] - _estimate_monthly_cost(projected_tokens, turns_per_day, p))
        for m, p in MODEL_PRICES_PER_1M.items()
    }
    return ReshaprProjection(
        projected_tools=projected_tools,
        projected_tokens=projected_tokens,
        projected_reduction_pct=reduction_pct,
        projected_score=proj_score,
        projected_grade=proj_grade,
        projected_monthly_savings_usd=max(0.0, current_cost - proj_cost),
        model_savings_usd=model_savings,
    )


def audit_tools(
    endpoint: str,
    protocol_version: str,
    server_info: dict[str, Any],
    raw_tools: list[dict[str, Any]],
    turns_per_day: int = DEFAULT_TURNS_PER_DAY,
    price_per_1m: float = DEFAULT_PRICE_PER_1M_INPUT,
) -> AuditReport:
    """Audit raw MCP tool definitions and return a scored AuditReport."""
    enc = tiktoken.get_encoding("o200k_base")

    srv_name_hint = str(server_info.get("name", "")).lower()
    hyphen_prefix_counts = Counter(t["name"].split("-", 1)[0] for t in raw_tools if "-" in t.get("name", ""))
    repeated_hyphen_servers = sum(1 for c in hyphen_prefix_counts.values() if c >= 2)
    has_dunder_prefix = any("__" in t.get("name", "") for t in raw_tools)
    is_gateway = (
        "litellm" in srv_name_hint
        or "gateway" in srv_name_hint
        or "mcp-config" in srv_name_hint
        or has_dunder_prefix
        or repeated_hyphen_servers >= 2
    )

    server_short_names: dict[str, set[str]] = {}
    for t in raw_tools:
        srv, sname = _split_server_prefix(t.get("name", ""), is_gateway)
        server_short_names.setdefault(srv, set()).add(sname)

    tool_audits: list[ToolAudit] = []
    by_server: dict[str, list[ToolAudit]] = {}

    for t in raw_tools:
        name = t.get("name", "")
        raw_desc = str(t.get("description") or "")
        desc = raw_desc.strip()
        schema = t.get("inputSchema") or {}
        props = schema.get("properties") if isinstance(schema, dict) else {}
        if not isinstance(props, dict):
            props = {}
        req = schema.get("required") if isinstance(schema, dict) else []
        if not isinstance(req, list):
            req = []

        max_depth, max_enum = inspect_schema_structure(schema, depth=0)

        # Standard LLM tool-calling APIs (OpenAI, Anthropic, Gemini) send name, description, and inputSchema.
        # outputSchema stays client-side for response validation, so exclude it from LLM prompt token billing.
        serialized = json.dumps({"name": name, "description": desc, "inputSchema": schema}, separators=(",", ":"))
        s_bytes = len(serialized.encode("utf-8"))
        s_tokens = len(enc.encode(serialized))

        server, short_name = _split_server_prefix(name, is_gateway)
        param_names = [str(k) for k in props.keys()]
        findings = evaluate_tool_lints(
            short_name=short_name,
            desc=desc,
            raw_desc=raw_desc,
            schema=schema,
            props=props,
            param_names=param_names,
            annotations=t.get("annotations"),
            schema_tokens=s_tokens,
            max_depth=max_depth,
            max_enum=max_enum,
            server_short_names=server_short_names.get(server, set()),
        )

        ta = ToolAudit(
            name=name,
            server=server,
            short_name=short_name,
            description=desc,
            param_count=len(props),
            required_params=[str(r) for r in req],
            all_params=param_names,
            max_depth=max_depth,
            max_enum_size=max_enum,
            schema_bytes=s_bytes,
            schema_tokens=s_tokens,
            findings=findings,
        )
        tool_audits.append(ta)
        by_server.setdefault(server, []).append(ta)

    global_findings = evaluate_global_lints(tool_audits, len(by_server))

    server_audits: list[ServerAudit] = []
    for srv_name, srv_tools in by_server.items():
        s_bytes = sum(t.schema_bytes for t in srv_tools)
        s_tokens = sum(t.schema_tokens for t in srv_tools)
        server_audits.append(
            ServerAudit(
                name=srv_name,
                tool_count=len(srv_tools),
                schema_bytes=s_bytes,
                schema_tokens=s_tokens,
                monthly_cost_usd=_estimate_monthly_cost(s_tokens, turns_per_day, price_per_1m),
                severity=_server_severity(s_tokens, len(srv_tools)),
                findings=evaluate_server_lints(srv_tools),
            )
        )

    server_audits.sort(key=lambda s: s.schema_tokens, reverse=True)
    tool_audits.sort(key=lambda t: t.schema_tokens, reverse=True)

    total_bytes = sum(t.schema_bytes for t in tool_audits)
    total_tokens = sum(t.schema_tokens for t in tool_audits)
    context_window_pct = (total_tokens / DEFAULT_CONTEXT_WINDOW) * 100.0 if DEFAULT_CONTEXT_WINDOW else 0.0
    total_cost = _estimate_monthly_cost(total_tokens, turns_per_day, price_per_1m)
    cache_factor = 1.0 - PROMPT_CACHE_DISCOUNT
    model_costs = {m: _estimate_monthly_cost(total_tokens, turns_per_day, p) for m, p in MODEL_PRICES_PER_1M.items()}
    cached_model_costs = {m: cost * cache_factor for m, cost in model_costs.items()}

    score, grade, score_breakdown = _compute_score_and_grade(
        total_tokens, len(tool_audits), server_audits, tool_audits, global_findings
    )
    projection = _compute_reshapr_projection(
        total_tokens=total_tokens,
        current_score=score,
        by_server=by_server,
        turns_per_day=turns_per_day,
        price_per_1m=price_per_1m,
        current_cost=total_cost,
        current_model_costs=model_costs,
    )

    return AuditReport(
        endpoint=endpoint,
        protocol_version=protocol_version,
        server_info=server_info,
        total_tools=len(tool_audits),
        total_bytes=total_bytes,
        total_tokens=total_tokens,
        turns_per_day=turns_per_day,
        price_per_1m=price_per_1m,
        monthly_cost_usd=total_cost,
        model_costs_usd=model_costs,
        score=score,
        grade=grade,
        score_breakdown=score_breakdown,
        global_findings=global_findings,
        servers=server_audits,
        tools=tool_audits,
        reshapr_projection=projection,
        context_window_tokens=DEFAULT_CONTEXT_WINDOW,
        context_window_pct=context_window_pct,
        cached_monthly_cost_usd=total_cost * cache_factor,
        cached_model_costs_usd=cached_model_costs,
    )


def compare_reports(before: AuditReport, after: AuditReport) -> CompareReport:
    token_delta = after.total_tokens - before.total_tokens
    reduction_pct = (
        ((before.total_tokens - after.total_tokens) / before.total_tokens * 100.0) if before.total_tokens else 0.0
    )
    monthly_savings = before.monthly_cost_usd - after.monthly_cost_usd
    cached_monthly_savings = before.cached_monthly_cost_usd - after.cached_monthly_cost_usd
    model_savings = {
        m: before.model_costs_usd.get(m, 0.0) - after.model_costs_usd.get(m, 0.0)
        for m in MODEL_PRICES_PER_1M
    }
    cached_model_savings = {
        m: before.cached_model_costs_usd.get(m, 0.0) - after.cached_model_costs_usd.get(m, 0.0)
        for m in MODEL_PRICES_PER_1M
    }
    return CompareReport(
        before=before,
        after=after,
        token_delta=token_delta,
        token_reduction_pct=reduction_pct,
        byte_delta=after.total_bytes - before.total_bytes,
        tool_delta=after.total_tools - before.total_tools,
        monthly_savings_usd=monthly_savings,
        model_savings_usd=model_savings,
        cached_monthly_savings_usd=cached_monthly_savings,
        cached_model_savings_usd=cached_model_savings,
    )
