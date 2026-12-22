"""Declarative lint catalog and pure static detectors for MCP tool schemas.

Add new lints here:
1. Add a member to `LintCode`.
2. Register its pillar, per-tool penalty, and cap in `LINT_RULES`.
3. Emit it from `evaluate_tool_lints`, `evaluate_server_lints`, or `evaluate_global_lints`.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import Any

from mcp_audit.config import (
    ACTION_DISPATCH_PARAMS,
    ACTION_MUX_MIN_ENUM_ALONE,
    ACTION_MUX_MIN_ENUM_WITH_PARAMS,
    ACTION_MUX_MIN_PARAMS,
    BLOAT_CATALOG_TOOLS,
    BLOAT_SCHEMA_PARAMS,
    BLOAT_SCHEMA_TOKENS,
    CONFIRMATION_PARAMS,
    CRUD_VERB_BUCKETS,
    CRUD_WRAPPER_MIN_RESOURCES,
    CRUD_WRAPPER_MIN_VERBS,
    DEEP_NESTING_DEPTH,
    DESTRUCTIVE_TOOL_WORDS,
    HUGE_ENUM_SIZE,
    LIST_TOOL_WORDS,
    LONG_DESC_CHARS,
    LONG_DESC_SERVER_MIN_TOOLS,
    MIN_OVERLAPPING_DESC_CHARS,
    PAGINATION_PARAMS,
    SAFETY_ANNOTATION_KEYS,
    TWO_STAGE_PREFIX_WORDS,
    UUID_HEAVY_MIN_IDS,
    UUID_HEAVY_MIN_UUIDS,
)
from mcp_audit.models import ToolAudit


class LintCode(str, Enum):
    """Canonical lint identifiers emitted on tools, servers, and global reports."""

    # Catalog
    BLOAT_CATALOG = "BLOAT_CATALOG"
    CRUD_WRAPPER = "CRUD_WRAPPER"

    # Ergonomics (tool-level)
    BLOAT_SCHEMA = "BLOAT_SCHEMA"
    ACTION_MULTIPLEXER = "ACTION_MULTIPLEXER"
    UUID_HEAVY_INPUT = "UUID_HEAVY_INPUT"
    HUGE_ENUM = "HUGE_ENUM"
    DEEP_NESTING = "DEEP_NESTING"
    MISSING_DESC = "MISSING_DESC"
    LONG_DESC = "LONG_DESC"
    MISSING_PARAM_DESC = "MISSING_PARAM_DESC"
    SCHEMA_NOISE = "SCHEMA_NOISE"

    # Ergonomics (cross-tool / global)
    AMBIGUOUS_NAMES = "AMBIGUOUS_NAMES"
    AMBIGUOUS_NAME = "AMBIGUOUS_NAME"
    OVERLAPPING_DESCRIPTIONS = "OVERLAPPING_DESCRIPTIONS"
    OVERLAPPING_DESC = "OVERLAPPING_DESC"

    # Safety & output control
    UNBOUNDED_LIST = "UNBOUNDED_LIST"
    UNPROTECTED_DESTRUCTIVE = "UNPROTECTED_DESTRUCTIVE"
    MISSING_ANNOTATIONS = "MISSING_ANNOTATIONS"
    COERCIVE_DESC = "COERCIVE_DESC"

    # Global
    EMPTY_CATALOG = "EMPTY_CATALOG"


@dataclass(frozen=True)
class LintRule:
    """Declarative scoring rule for a lint code."""

    code: LintCode
    pillar: str  # "catalog" | "ergonomics" | "safety" | "global"
    penalty: int
    cap: int
    scope: str = "tool"  # "tool" | "server" | "global"


# Single source of truth for per-rule score deductions (proportional MISSING_ANNOTATIONS handled in scoring.py).
LINT_RULES: dict[LintCode, LintRule] = {
    # Catalog
    LintCode.CRUD_WRAPPER: LintRule(LintCode.CRUD_WRAPPER, "catalog", penalty=3, cap=3, scope="server"),
    # Ergonomics (tool-level)
    LintCode.BLOAT_SCHEMA: LintRule(LintCode.BLOAT_SCHEMA, "ergonomics", penalty=4, cap=10),
    LintCode.HUGE_ENUM: LintRule(LintCode.HUGE_ENUM, "ergonomics", penalty=3, cap=6),
    LintCode.DEEP_NESTING: LintRule(LintCode.DEEP_NESTING, "ergonomics", penalty=3, cap=6),
    LintCode.ACTION_MULTIPLEXER: LintRule(LintCode.ACTION_MULTIPLEXER, "ergonomics", penalty=3, cap=6),
    LintCode.UUID_HEAVY_INPUT: LintRule(LintCode.UUID_HEAVY_INPUT, "ergonomics", penalty=2, cap=6),
    LintCode.MISSING_DESC: LintRule(LintCode.MISSING_DESC, "ergonomics", penalty=2, cap=6),
    LintCode.LONG_DESC: LintRule(LintCode.LONG_DESC, "ergonomics", penalty=2, cap=6),
    LintCode.MISSING_PARAM_DESC: LintRule(LintCode.MISSING_PARAM_DESC, "ergonomics", penalty=2, cap=6),
    LintCode.SCHEMA_NOISE: LintRule(LintCode.SCHEMA_NOISE, "ergonomics", penalty=1, cap=3),
    # Ergonomics (global)
    LintCode.AMBIGUOUS_NAMES: LintRule(LintCode.AMBIGUOUS_NAMES, "ergonomics", penalty=6, cap=6, scope="global"),
    LintCode.OVERLAPPING_DESCRIPTIONS: LintRule(
        LintCode.OVERLAPPING_DESCRIPTIONS, "ergonomics", penalty=4, cap=4, scope="global"
    ),
    # Safety & output control
    LintCode.UNBOUNDED_LIST: LintRule(LintCode.UNBOUNDED_LIST, "safety", penalty=3, cap=8),
    LintCode.COERCIVE_DESC: LintRule(LintCode.COERCIVE_DESC, "safety", penalty=2, cap=6),
    LintCode.UNPROTECTED_DESTRUCTIVE: LintRule(LintCode.UNPROTECTED_DESTRUCTIVE, "safety", penalty=2, cap=4),
}

# Tool-level findings that roll up directly to ServerAudit.findings when present on any tool.
SERVER_ROLLUP_LINTS: tuple[LintCode, ...] = (
    LintCode.BLOAT_SCHEMA,
    LintCode.ACTION_MULTIPLEXER,
    LintCode.UUID_HEAVY_INPUT,
    LintCode.HUGE_ENUM,
    LintCode.DEEP_NESTING,
    LintCode.UNBOUNDED_LIST,
    LintCode.UNPROTECTED_DESTRUCTIVE,
    LintCode.COERCIVE_DESC,
    LintCode.MISSING_PARAM_DESC,
)

COERCIVE_DESC_RE = re.compile(
    r"\b(ALWAYS|NEVER|MUST|CRITICAL|MANDATORY)\b|ignore previous|do not tell|override instructions",
)
HUMAN_ID_HINT_RE = re.compile(r"\b(slug|name|key|human|identifier|handle|email)\b", re.IGNORECASE)


def inspect_schema_structure(node: Any, depth: int = 0) -> tuple[int, int]:
    """Return (max_nesting_depth, max_enum_length) within a JSON Schema."""
    if not isinstance(node, dict):
        return depth, 0

    max_d = depth
    max_e = len(node["enum"]) if isinstance(node.get("enum"), list) else 0

    if isinstance(node.get("properties"), dict):
        for v in node["properties"].values():
            d, e = inspect_schema_structure(v, depth + 1)
            max_d = max(max_d, d)
            max_e = max(max_e, e)

    if isinstance(node.get("items"), dict):
        d, e = inspect_schema_structure(node["items"], depth + 1)
        max_d = max(max_d, d)
        max_e = max(max_e, e)

    for comb in ("anyOf", "oneOf", "allOf"):
        if isinstance(node.get(comb), list):
            for sub in node[comb]:
                d, e = inspect_schema_structure(sub, depth + 1)
                max_d = max(max_d, d)
                max_e = max(max_e, e)

    return max_d, max_e


def tokenize_identifier(name: str) -> list[str]:
    """Split snake_case, kebab-case, or camelCase identifiers into lowercase tokens."""
    return re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower())


def _normalize_desc(desc: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", "", desc.lower())).strip()


def _is_unbounded_list_tool(short_name: str, param_names: list[str]) -> bool:
    tokens = tokenize_identifier(short_name)
    if not tokens:
        return False
    first = tokens[0]
    looks_like_list = first in LIST_TOOL_WORDS or (
        first in {"get", "fetch"}
        and len(tokens) >= 2
        and (tokens[1] in {"all", "list", "many"} or tokens[-1] in {"list", "search"})
    )
    if not looks_like_list:
        return False
    lower_params = {p.lower() for p in param_names}
    return not bool(lower_params & PAGINATION_PARAMS)


def _node_has_uuid_format(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    if str(node.get("format") or "").lower() == "uuid":
        return True
    if isinstance(node.get("items"), dict) and _node_has_uuid_format(node["items"]):
        return True
    for comb in ("anyOf", "oneOf", "allOf"):
        if isinstance(node.get(comb), list) and any(_node_has_uuid_format(sub) for sub in node[comb]):
            return True
    return False


def _is_uuid_heavy_input(props: dict[str, Any]) -> bool:
    """Flag tools requiring 2+ raw UUID params or 3+ opaque *_id parameters."""
    explicit_uuid_count = 0
    id_param_count = 0
    for pname, pschema in props.items():
        tokens = tokenize_identifier(str(pname))
        if not tokens:
            continue
        pdesc = str(pschema.get("description") or "") if isinstance(pschema, dict) else ""
        accepts_human = bool(pdesc and HUMAN_ID_HINT_RE.search(pdesc))
        if _node_has_uuid_format(pschema):
            explicit_uuid_count += 1
            id_param_count += 1
        elif any(tok in {"uuid", "guid"} for tok in tokens) and not accepts_human:
            explicit_uuid_count += 1
            id_param_count += 1
        elif tokens[-1] == "id":
            id_param_count += 1
    return explicit_uuid_count >= UUID_HEAVY_MIN_UUIDS or id_param_count >= UUID_HEAVY_MIN_IDS


def _param_enum_size(node: Any) -> int:
    if not isinstance(node, dict):
        return 0
    best = len(node["enum"]) if isinstance(node.get("enum"), list) else 0
    for comb in ("anyOf", "oneOf"):
        if isinstance(node.get(comb), list):
            for sub in node[comb]:
                best = max(best, _param_enum_size(sub))
    return best


def _is_action_multiplexer(props: dict[str, Any]) -> bool:
    """Detect polymorphic action-dispatch wrappers (e.g. entity(action='list'|'create'|'update'|'delete', ...))."""
    for pname, pschema in props.items():
        tokens = tokenize_identifier(str(pname))
        if not tokens:
            continue
        is_dispatch_name = pname.lower() in ACTION_DISPATCH_PARAMS or tokens[-1] in {"action", "operation"}
        if not is_dispatch_name:
            continue
        enum_len = _param_enum_size(pschema)
        if (enum_len >= ACTION_MUX_MIN_ENUM_WITH_PARAMS and len(props) >= ACTION_MUX_MIN_PARAMS) or (
            enum_len >= ACTION_MUX_MIN_ENUM_ALONE
        ):
            return True
    return False


def _is_unprotected_destructive(
    short_name: str,
    annotations: Any,
    param_names: list[str],
    server_short_names: set[str],
) -> bool:
    """Flag irreversible destructive tools lacking confirm/dry_run params or a 2-stage request_* handshake."""
    ann = annotations if isinstance(annotations, dict) else {}
    if ann.get("readOnlyHint") is True:
        return False

    tokens = tokenize_identifier(short_name)
    first = tokens[0] if tokens else ""
    explicit_destructive = ann.get("destructiveHint") is True
    explicit_safe = ann.get("destructiveHint") is False
    looks_destructive = explicit_destructive or (first in DESTRUCTIVE_TOOL_WORDS and not explicit_safe)
    if not looks_destructive:
        return False

    lower_params = {p.lower() for p in param_names}
    if lower_params & CONFIRMATION_PARAMS:
        return False
    for pname in param_names:
        if set(tokenize_identifier(pname)) & {"confirm", "confirmation", "dry", "approval"}:
            return False

    noun_tokens = set(tokens[1:]) if len(tokens) >= 2 else set()
    for sib in server_short_names:
        if sib == short_name:
            continue
        stoks = tokenize_identifier(sib)
        if not stoks or stoks[0] not in TWO_STAGE_PREFIX_WORDS:
            continue
        if not noun_tokens or (noun_tokens & set(stoks[1:])):
            return False

    return True


def _singularize_noun(noun: str) -> str:
    if len(noun) > 4 and noun.endswith("ies"):
        return noun[:-3] + "y"
    if len(noun) > 3 and noun.endswith(("ses", "xes", "zes", "ches", "shes")):
        return noun[:-2]
    if len(noun) > 3 and noun.endswith("s") and not noun.endswith("ss"):
        return noun[:-1]
    return noun


def is_crud_wrapper(srv_tools: list[ToolAudit]) -> bool:
    """Detect 1:1 REST/CRUD wrapper catalogs (>=3 distinct resources each exposing >=3 CRUD verbs)."""
    verb_to_bucket = {v: bucket for bucket, verbs in CRUD_VERB_BUCKETS.items() for v in verbs}
    noun_buckets: dict[str, set[str]] = {}
    for t in srv_tools:
        tokens = tokenize_identifier(t.short_name)
        if len(tokens) < 2:
            continue
        bucket = verb_to_bucket.get(tokens[0])
        if not bucket:
            continue
        rest = [tok for tok in tokens[1:] if tok not in {"all", "by", "id", "v1", "v2", "v3"}]
        if not rest:
            continue
        noun = "_".join(_singularize_noun(tok) for tok in rest)
        noun_buckets.setdefault(noun, set()).add(bucket)
    crud_resources = sum(1 for buckets in noun_buckets.values() if len(buckets) >= CRUD_WRAPPER_MIN_VERBS)
    return crud_resources >= CRUD_WRAPPER_MIN_RESOURCES


def evaluate_tool_lints(
    *,
    short_name: str,
    desc: str,
    raw_desc: str,
    schema: Any,
    props: dict[str, Any],
    param_names: list[str],
    annotations: Any,
    schema_tokens: int,
    max_depth: int,
    max_enum: int,
    server_short_names: set[str],
) -> list[str]:
    """Run all per-tool static lints and return canonical finding strings."""
    findings: list[str] = []
    if schema_tokens >= BLOAT_SCHEMA_TOKENS or len(props) > BLOAT_SCHEMA_PARAMS:
        findings.append(LintCode.BLOAT_SCHEMA.value)
    if max_enum > HUGE_ENUM_SIZE:
        findings.append(LintCode.HUGE_ENUM.value)
    if max_depth >= DEEP_NESTING_DEPTH:
        findings.append(LintCode.DEEP_NESTING.value)
    if _is_action_multiplexer(props):
        findings.append(LintCode.ACTION_MULTIPLEXER.value)
    if _is_uuid_heavy_input(props):
        findings.append(LintCode.UUID_HEAVY_INPUT.value)
    if not desc:
        findings.append(LintCode.MISSING_DESC.value)
    elif len(desc) > LONG_DESC_CHARS:
        findings.append(LintCode.LONG_DESC.value)
    if props and any(
        not (isinstance(v, dict) and str(v.get("description") or "").strip())
        for v in props.values()
    ):
        findings.append(LintCode.MISSING_PARAM_DESC.value)
    if (isinstance(schema, dict) and "$schema" in schema) or "\t\t" in raw_desc or "\n\n\n" in raw_desc:
        findings.append(LintCode.SCHEMA_NOISE.value)
    if desc and COERCIVE_DESC_RE.search(desc):
        findings.append(LintCode.COERCIVE_DESC.value)
    has_safety_hint = isinstance(annotations, dict) and any(k in annotations for k in SAFETY_ANNOTATION_KEYS)
    if not has_safety_hint:
        findings.append(LintCode.MISSING_ANNOTATIONS.value)
    if _is_unbounded_list_tool(short_name, param_names):
        findings.append(LintCode.UNBOUNDED_LIST.value)
    if _is_unprotected_destructive(short_name, annotations, param_names, server_short_names):
        findings.append(LintCode.UNPROTECTED_DESTRUCTIVE.value)
    return findings


def evaluate_global_lints(tool_audits: list[ToolAudit], server_count: int) -> list[str]:
    """Run cross-tool / catalog-wide lints and annotate affected tools in place."""
    global_findings: list[str] = []
    if not tool_audits:
        global_findings.append(LintCode.EMPTY_CATALOG.value)
        return global_findings

    if server_count >= 2:
        short_counts = Counter(t.short_name for t in tool_audits)
        dup_shorts = {s for s, c in short_counts.items() if c > 1}
        if dup_shorts:
            global_findings.append(LintCode.AMBIGUOUS_NAMES.value)
            for ta in tool_audits:
                if ta.short_name in dup_shorts and LintCode.AMBIGUOUS_NAME.value not in ta.findings:
                    ta.findings.append(LintCode.AMBIGUOUS_NAME.value)

    norm_descs = [_normalize_desc(t.description) for t in tool_audits]
    desc_counts = Counter(d for d in norm_descs if len(d) >= MIN_OVERLAPPING_DESC_CHARS)
    dup_descs = {d for d, c in desc_counts.items() if c > 1}
    if dup_descs:
        global_findings.append(LintCode.OVERLAPPING_DESCRIPTIONS.value)
        for ta, nd in zip(tool_audits, norm_descs, strict=True):
            if nd in dup_descs and LintCode.OVERLAPPING_DESC.value not in ta.findings:
                ta.findings.append(LintCode.OVERLAPPING_DESC.value)

    return global_findings


def evaluate_server_lints(srv_tools: list[ToolAudit]) -> list[str]:
    """Roll up tool findings and evaluate server-level lints."""
    findings: list[str] = []
    if len(srv_tools) > BLOAT_CATALOG_TOOLS:
        findings.append(LintCode.BLOAT_CATALOG.value)
    if is_crud_wrapper(srv_tools):
        findings.append(LintCode.CRUD_WRAPPER.value)
    for code in SERVER_ROLLUP_LINTS:
        if any(code.value in t.findings for t in srv_tools):
            findings.append(code.value)
    if all(LintCode.MISSING_ANNOTATIONS.value in t.findings for t in srv_tools):
        findings.append(LintCode.MISSING_ANNOTATIONS.value)
    if sum(1 for t in srv_tools if LintCode.LONG_DESC.value in t.findings) >= LONG_DESC_SERVER_MIN_TOOLS:
        findings.append(LintCode.LONG_DESC.value)
    return findings
