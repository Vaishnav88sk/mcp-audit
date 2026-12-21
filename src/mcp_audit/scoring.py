from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

import tiktoken

from mcp_audit.models import (
    DEFAULT_CONTEXT_WINDOW,
    DEFAULT_PRICE_PER_1M_INPUT,
    DEFAULT_TURNS_PER_DAY,
    LIST_TOOL_WORDS,
    MODEL_PRICES_PER_1M,
    PAGINATION_PARAMS,
    PROMPT_CACHE_DISCOUNT,
    AuditReport,
    CompareReport,
    ReshaprProjection,
    ServerAudit,
    ToolAudit,
)


def _inspect_schema_structure(node: Any, depth: int = 0) -> tuple[int, int]:
    """Return (max_nesting_depth, max_enum_length) within a JSON Schema."""
    if not isinstance(node, dict):
        return depth, 0

    max_d = depth
    max_e = len(node["enum"]) if isinstance(node.get("enum"), list) else 0

    if isinstance(node.get("properties"), dict):
        for v in node["properties"].values():
            d, e = _inspect_schema_structure(v, depth + 1)
            max_d = max(max_d, d)
            max_e = max(max_e, e)

    if isinstance(node.get("items"), dict):
        d, e = _inspect_schema_structure(node["items"], depth + 1)
        max_d = max(max_d, d)
        max_e = max(max_e, e)

    for comb in ("anyOf", "oneOf", "allOf"):
        if isinstance(node.get(comb), list):
            for sub in node[comb]:
                d, e = _inspect_schema_structure(sub, depth + 1)
                max_d = max(max_d, d)
                max_e = max(max_e, e)

    return max_d, max_e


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


COERCIVE_DESC_RE = re.compile(
    r"\b(ALWAYS|NEVER|MUST|CRITICAL|MANDATORY)\b|ignore previous|do not tell|override instructions",
)


def _interp(val: float, x0: float, y0: float, x1: float, y1: float) -> float:
    if val <= x0:
        return y0
    if val >= x1:
        return y1
    return y0 + (y1 - y0) * ((val - x0) / (x1 - x0))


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

    # 1. Budget score (0-30): smooth piecewise-linear curve + per-tool density penalty
    if total_tokens <= 400:
        budget_f = 30.0
    elif total_tokens <= 2_000:
        budget_f = _interp(total_tokens, 400, 30.0, 2_000, 22.0)
    elif total_tokens <= 8_000:
        budget_f = _interp(total_tokens, 2_000, 22.0, 8_000, 12.0)
    elif total_tokens <= 25_000:
        budget_f = _interp(total_tokens, 8_000, 12.0, 25_000, 4.0)
    else:
        budget_f = _interp(total_tokens, 25_000, 4.0, 60_000, 0.0)

    avg_tokens = total_tokens / total_tools
    if avg_tokens > 250:
        budget_f -= min(6.0, (avg_tokens - 250) / 50.0)
    budget = max(0, min(30, int(round(budget_f))))

    # 2. Catalog score (0-20): smooth penalty for tool sprawl
    if total_tools <= 8:
        catalog_f = 20.0
    elif total_tools <= 20:
        catalog_f = _interp(total_tools, 8, 20.0, 20, 13.0)
    elif total_tools <= 50:
        catalog_f = _interp(total_tools, 20, 13.0, 50, 4.0)
    else:
        catalog_f = _interp(total_tools, 50, 4.0, 110, 0.0)
    catalog = max(0, min(20, int(round(catalog_f))))

    # 3. Ergonomics score (0-30): schema complexity, descriptions, param docs, noise, ambiguity
    ergo = 30
    bloat_tools = sum(1 for t in tools if "BLOAT_SCHEMA" in t.findings)
    huge_enums = sum(1 for t in tools if "HUGE_ENUM" in t.findings)
    deep_nesting = sum(1 for t in tools if "DEEP_NESTING" in t.findings)
    missing_desc = sum(1 for t in tools if "MISSING_DESC" in t.findings)
    long_desc = sum(1 for t in tools if "LONG_DESC" in t.findings)
    missing_param_desc = sum(1 for t in tools if "MISSING_PARAM_DESC" in t.findings)
    schema_noise = sum(1 for t in tools if "SCHEMA_NOISE" in t.findings)

    ergo -= min(10, bloat_tools * 4)
    ergo -= min(6, huge_enums * 3)
    ergo -= min(6, deep_nesting * 3)
    ergo -= min(6, missing_desc * 2)
    ergo -= min(6, int(round(long_desc * 2)))
    ergo -= min(6, missing_param_desc * 2)
    ergo -= min(3, schema_noise)

    if "AMBIGUOUS_NAMES" in global_findings:
        ergo -= 6
    if "OVERLAPPING_DESCRIPTIONS" in global_findings:
        ergo -= 4
    ergo = max(0, min(30, ergo))

    # 4. Safety & Output Control score (0-20): unbounded lists, safety annotations, coercive prompts
    safety = 20
    unbounded = sum(1 for t in tools if "UNBOUNDED_LIST" in t.findings)
    missing_ann = sum(1 for t in tools if "MISSING_ANNOTATIONS" in t.findings)
    coercive = sum(1 for t in tools if "COERCIVE_DESC" in t.findings)

    safety -= min(8, unbounded * 3)
    if missing_ann:
        # Proportional penalty up to 6 pts when tools lack MCP safety hints (readOnlyHint/destructiveHint)
        safety -= min(6, max(2, int(round((missing_ann / total_tools) * 6))))
    safety -= min(6, coercive * 2)
    safety = max(0, min(20, safety))

    score = budget + catalog + ergo + safety
    if any(s.severity == "CRITICAL" for s in servers):
        score = min(score, 55)
    score = max(0, min(100, score))

    if score >= 95:
        grade = "A+"
    elif score >= 85:
        grade = "A"
    elif score >= 75:
        grade = "B"
    elif score >= 60:
        grade = "C"
    elif score >= 40:
        grade = "D"
    else:
        grade = "F"

    return score, grade, {
        "budget": budget,
        "catalog": catalog,
        "ergonomics": ergo,
        "safety": safety,
    }


def _is_unbounded_list_tool(short_name: str, param_names: list[str]) -> bool:
    tokens = re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", short_name).lower())
    if not tokens:
        return False
    first = tokens[0]
    looks_like_list = (
        first in LIST_TOOL_WORDS
        or (first in {"get", "fetch"} and len(tokens) >= 2 and (tokens[1] in {"all", "list", "many"} or tokens[-1] in {"list", "search"}))
    )
    if not looks_like_list:
        return False
    lower_params = {p.lower() for p in param_names}
    return not bool(lower_params & PAGINATION_PARAMS)


def _normalize_desc(desc: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", "", desc.lower())).strip()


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
    # Do not suggest reShapr on already-lean, low-token servers
    if total_tokens <= 0 or (current_score >= 85 and total_tokens < 1_000):
        return None

    projected_tools = 0
    projected_tokens = 0
    for srv_tools in by_server.values():
        slimmed: list[int] = []
        for t in srv_tools:
            if any(f in t.findings for f in ("BLOAT_SCHEMA", "HUGE_ENUM", "DEEP_NESTING")):
                slimmed.append(min(t.schema_tokens, 95))
            elif "LONG_DESC" in t.findings:
                saved = min(60, int(t.schema_tokens * 0.35))
                slimmed.append(max(40, t.schema_tokens - saved))
            else:
                slimmed.append(t.schema_tokens)

        if len(srv_tools) > 15:
            kept_count = 8
            avg_tokens = sum(slimmed) / len(slimmed)
            projected_tools += kept_count
            projected_tokens += int(round(avg_tokens * kept_count))
        else:
            projected_tools += len(srv_tools)
            projected_tokens += sum(slimmed)

    tokens_saved = total_tokens - projected_tokens
    if tokens_saved < 200:
        return None
    reduction_pct = tokens_saved / total_tokens * 100.0
    if reduction_pct < 20.0:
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

    tool_audits: list[ToolAudit] = []
    by_server: dict[str, list[ToolAudit]] = {}

    for t in raw_tools:
        name = t.get("name", "")
        desc = (t.get("description") or "").strip()
        schema = t.get("inputSchema") or {}
        props = schema.get("properties") if isinstance(schema, dict) else {}
        if not isinstance(props, dict):
            props = {}
        req = schema.get("required") if isinstance(schema, dict) else []
        if not isinstance(req, list):
            req = []

        max_depth, max_enum = _inspect_schema_structure(schema, depth=0)

        llm_def = {"name": name, "description": desc, "inputSchema": schema}
        serialized = json.dumps(llm_def, separators=(",", ":"))
        s_bytes = len(serialized.encode("utf-8"))
        s_tokens = len(enc.encode(serialized))

        server, short_name = _split_server_prefix(name, is_gateway)
        findings: list[str] = []
        if s_tokens >= 500 or len(props) > 10:
            findings.append("BLOAT_SCHEMA")
        if max_enum > 15:
            findings.append("HUGE_ENUM")
        if max_depth >= 4:
            findings.append("DEEP_NESTING")
        if not desc:
            findings.append("MISSING_DESC")
        elif len(desc) > 300:
            findings.append("LONG_DESC")
        if props and any(
            not (isinstance(v, dict) and str(v.get("description") or "").strip())
            for v in props.values()
        ):
            findings.append("MISSING_PARAM_DESC")
        raw_desc = str(t.get("description") or "")
        if (isinstance(schema, dict) and "$schema" in schema) or "\t\t" in raw_desc or "\n\n\n" in raw_desc:
            findings.append("SCHEMA_NOISE")
        if desc and COERCIVE_DESC_RE.search(desc):
            findings.append("COERCIVE_DESC")
        annotations = t.get("annotations")
        has_safety_hint = isinstance(annotations, dict) and any(
            k in annotations for k in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
        )
        if not has_safety_hint:
            findings.append("MISSING_ANNOTATIONS")
        if _is_unbounded_list_tool(short_name, [str(k) for k in props.keys()]):
            findings.append("UNBOUNDED_LIST")

        ta = ToolAudit(
            name=name,
            server=server,
            short_name=short_name,
            description=desc,
            param_count=len(props),
            required_params=[str(r) for r in req],
            all_params=[str(k) for k in props.keys()],
            max_depth=max_depth,
            max_enum_size=max_enum,
            schema_bytes=s_bytes,
            schema_tokens=s_tokens,
            findings=findings,
        )
        tool_audits.append(ta)
        by_server.setdefault(server, []).append(ta)

    # Detect duplicate/ambiguous short tool names across multiple servers
    global_findings: list[str] = []
    if not tool_audits:
        global_findings.append("EMPTY_CATALOG")
    if len(by_server) >= 2:
        short_counts = Counter(t.short_name for t in tool_audits)
        dup_shorts = {s for s, c in short_counts.items() if c > 1}
        if dup_shorts:
            global_findings.append("AMBIGUOUS_NAMES")
            for ta in tool_audits:
                if ta.short_name in dup_shorts and "AMBIGUOUS_NAME" not in ta.findings:
                    ta.findings.append("AMBIGUOUS_NAME")

    # Detect duplicate / overlapping tool descriptions that confuse LLM tool selection
    norm_descs = [_normalize_desc(t.description) for t in tool_audits]
    desc_counts = Counter(d for d in norm_descs if len(d) >= 15)
    dup_descs = {d for d, c in desc_counts.items() if c > 1}
    if dup_descs:
        global_findings.append("OVERLAPPING_DESCRIPTIONS")
        for ta, nd in zip(tool_audits, norm_descs, strict=True):
            if nd in dup_descs and "OVERLAPPING_DESC" not in ta.findings:
                ta.findings.append("OVERLAPPING_DESC")

    server_audits: list[ServerAudit] = []
    for srv_name, srv_tools in by_server.items():
        s_bytes = sum(t.schema_bytes for t in srv_tools)
        s_tokens = sum(t.schema_tokens for t in srv_tools)
        cost = _estimate_monthly_cost(s_tokens, turns_per_day, price_per_1m)
        s_findings: list[str] = []
        if len(srv_tools) > 20:
            s_findings.append("BLOAT_CATALOG")
        if any("BLOAT_SCHEMA" in t.findings for t in srv_tools):
            s_findings.append("BLOAT_SCHEMA")
        if any("HUGE_ENUM" in t.findings for t in srv_tools):
            s_findings.append("HUGE_ENUM")
        if any("DEEP_NESTING" in t.findings for t in srv_tools):
            s_findings.append("DEEP_NESTING")
        if any("UNBOUNDED_LIST" in t.findings for t in srv_tools):
            s_findings.append("UNBOUNDED_LIST")
        if any("COERCIVE_DESC" in t.findings for t in srv_tools):
            s_findings.append("COERCIVE_DESC")
        if any("MISSING_PARAM_DESC" in t.findings for t in srv_tools):
            s_findings.append("MISSING_PARAM_DESC")
        if all("MISSING_ANNOTATIONS" in t.findings for t in srv_tools):
            s_findings.append("MISSING_ANNOTATIONS")
        if sum(1 for t in srv_tools if "LONG_DESC" in t.findings) >= 3:
            s_findings.append("LONG_DESC")

        if s_tokens >= 10_000 or len(srv_tools) > 50:
            severity = "CRITICAL"
        elif s_tokens >= 2_000 or len(srv_tools) > 15:
            severity = "HIGH"
        elif s_tokens >= 500:
            severity = "MEDIUM"
        else:
            severity = "OK"

        server_audits.append(
            ServerAudit(
                name=srv_name,
                tool_count=len(srv_tools),
                schema_bytes=s_bytes,
                schema_tokens=s_tokens,
                monthly_cost_usd=cost,
                severity=severity,
                findings=s_findings,
            )
        )

    server_audits.sort(key=lambda s: s.schema_tokens, reverse=True)
    tool_audits.sort(key=lambda t: t.schema_tokens, reverse=True)

    total_bytes = sum(t.schema_bytes for t in tool_audits)
    total_tokens = sum(t.schema_tokens for t in tool_audits)
    context_window_pct = (total_tokens / DEFAULT_CONTEXT_WINDOW) * 100.0 if DEFAULT_CONTEXT_WINDOW else 0.0
    total_cost = _estimate_monthly_cost(total_tokens, turns_per_day, price_per_1m)
    cache_factor = 1.0 - PROMPT_CACHE_DISCOUNT
    cached_total_cost = total_cost * cache_factor
    model_costs = {
        model: _estimate_monthly_cost(total_tokens, turns_per_day, price)
        for model, price in MODEL_PRICES_PER_1M.items()
    }
    cached_model_costs = {model: cost * cache_factor for model, cost in model_costs.items()}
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
        cached_monthly_cost_usd=cached_total_cost,
        cached_model_costs_usd=cached_model_costs,
    )


def compare_reports(before: AuditReport, after: AuditReport) -> CompareReport:
    token_delta = after.total_tokens - before.total_tokens
    reduction_pct = ((before.total_tokens - after.total_tokens) / before.total_tokens * 100.0) if before.total_tokens else 0.0
    byte_delta = after.total_bytes - before.total_bytes
    tool_delta = after.total_tools - before.total_tools
    monthly_savings = before.monthly_cost_usd - after.monthly_cost_usd
    cached_monthly_savings = before.cached_monthly_cost_usd - after.cached_monthly_cost_usd
    model_savings = {
        model: before.model_costs_usd.get(model, 0.0) - after.model_costs_usd.get(model, 0.0)
        for model in MODEL_PRICES_PER_1M
    }
    cached_model_savings = {
        model: before.cached_model_costs_usd.get(model, 0.0) - after.cached_model_costs_usd.get(model, 0.0)
        for model in MODEL_PRICES_PER_1M
    }
    return CompareReport(
        before=before,
        after=after,
        token_delta=token_delta,
        token_reduction_pct=reduction_pct,
        byte_delta=byte_delta,
        tool_delta=tool_delta,
        monthly_savings_usd=monthly_savings,
        model_savings_usd=model_savings,
        cached_monthly_savings_usd=cached_monthly_savings,
        cached_model_savings_usd=cached_model_savings,
    )
