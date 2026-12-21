from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DEFAULT_PRICE_PER_1M_INPUT = 4.00
DEFAULT_TURNS_PER_DAY = 10_000
DEFAULT_CONTEXT_WINDOW = 200_000
PROMPT_CACHE_DISCOUNT = 0.90

MODEL_PRICES_PER_1M: dict[str, float] = {
    "GPT-6.3 Astra": 8.00,
    "Claude Fable 5.2": 8.00,
    "Claude Opus 5.5": 4.00,
    "Gemini 4 Neon": 3.00,
    "Grok 4.7": 2.00,
    "DeepSeek V4 Pro": 0.66,
}

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")

LIST_TOOL_WORDS = {"list", "search", "find", "query"}
PAGINATION_PARAMS = {
    "limit",
    "page",
    "pagesize",
    "page_size",
    "perpage",
    "per_page",
    "offset",
    "cursor",
    "top",
    "maxresults",
    "max_results",
    "count",
    "size",
    "first",
    "last",
    "take",
    "skip",
    "after",
    "before",
    "nexttoken",
    "next_token",
    "pagetoken",
    "page_token",
}


@dataclass
class ReshaprProjection:
    projected_tools: int
    projected_tokens: int
    projected_reduction_pct: float
    projected_score: int
    projected_grade: str
    projected_monthly_savings_usd: float
    model_savings_usd: dict[str, float]

    def to_dict(self) -> dict[str, Any]:
        return {
            "projected_tools": self.projected_tools,
            "projected_tokens": self.projected_tokens,
            "projected_reduction_pct": round(self.projected_reduction_pct, 1),
            "projected_score": self.projected_score,
            "projected_grade": self.projected_grade,
            "projected_monthly_savings_usd": round(self.projected_monthly_savings_usd, 2),
            "model_savings_usd": {k: round(v, 2) for k, v in self.model_savings_usd.items()},
        }


@dataclass
class ToolAudit:
    name: str
    server: str
    short_name: str
    description: str
    param_count: int
    required_params: list[str]
    all_params: list[str]
    max_depth: int
    max_enum_size: int
    schema_bytes: int
    schema_tokens: int
    findings: list[str] = field(default_factory=list)


@dataclass
class ServerAudit:
    name: str
    tool_count: int
    schema_bytes: int
    schema_tokens: int
    monthly_cost_usd: float
    severity: str
    findings: list[str] = field(default_factory=list)


@dataclass
class AuditReport:
    endpoint: str
    protocol_version: str
    server_info: dict[str, Any]
    total_tools: int
    total_bytes: int
    total_tokens: int
    turns_per_day: int
    price_per_1m: float
    monthly_cost_usd: float
    model_costs_usd: dict[str, float]
    score: int
    grade: str
    score_breakdown: dict[str, int]
    global_findings: list[str]
    servers: list[ServerAudit]
    tools: list[ToolAudit]
    reshapr_projection: ReshaprProjection | None = None
    context_window_tokens: int = DEFAULT_CONTEXT_WINDOW
    context_window_pct: float = 0.0
    cached_monthly_cost_usd: float = 0.0
    cached_model_costs_usd: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "endpoint": self.endpoint,
            "protocol_version": self.protocol_version,
            "server_info": self.server_info,
            "score": self.score,
            "grade": self.grade,
            "score_breakdown": self.score_breakdown,
            "global_findings": self.global_findings,
            "total_tools": self.total_tools,
            "total_bytes": self.total_bytes,
            "total_tokens": self.total_tokens,
            "context_window_tokens": self.context_window_tokens,
            "context_window_pct": round(self.context_window_pct, 2),
            "turns_per_day": self.turns_per_day,
            "price_per_1m_usd": self.price_per_1m,
            "estimated_monthly_cost_usd": round(self.monthly_cost_usd, 2),
            "estimated_cached_monthly_cost_usd": round(self.cached_monthly_cost_usd, 2),
            "model_costs_usd": {k: round(v, 2) for k, v in self.model_costs_usd.items()},
            "cached_model_costs_usd": {k: round(v, 2) for k, v in self.cached_model_costs_usd.items()},
            "servers": [s.__dict__ for s in self.servers],
            "tools": [t.__dict__ for t in self.tools],
        }
        if self.reshapr_projection is not None:
            data["reshapr_projection"] = self.reshapr_projection.to_dict()
        return data


@dataclass
class CompareReport:
    before: AuditReport
    after: AuditReport
    token_delta: int
    token_reduction_pct: float
    byte_delta: int
    tool_delta: int
    monthly_savings_usd: float
    model_savings_usd: dict[str, float]
    cached_monthly_savings_usd: float = 0.0
    cached_model_savings_usd: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "token_delta": self.token_delta,
            "token_reduction_pct": round(self.token_reduction_pct, 2),
            "byte_delta": self.byte_delta,
            "tool_delta": self.tool_delta,
            "monthly_savings_usd": round(self.monthly_savings_usd, 2),
            "cached_monthly_savings_usd": round(self.cached_monthly_savings_usd, 2),
            "model_savings_usd": {k: round(v, 2) for k, v in self.model_savings_usd.items()},
            "cached_model_savings_usd": {k: round(v, 2) for k, v in self.cached_model_savings_usd.items()},
        }
