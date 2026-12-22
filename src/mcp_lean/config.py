"""Central configuration: pricing defaults, scoring thresholds, and lint word lists.

Edit this file to tune thresholds, model prices, or score curves without hunting
through scoring or lint logic.
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Cost & context window defaults
# ---------------------------------------------------------------------------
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

# ---------------------------------------------------------------------------
# 4-pillar scoring curves & grade thresholds
# ---------------------------------------------------------------------------
# Piecewise-linear anchors: (metric_value, score_at_anchor)
BUDGET_TOKEN_ANCHORS: tuple[tuple[int, float], ...] = (
    (400, 30.0),
    (2_000, 22.0),
    (8_000, 12.0),
    (25_000, 4.0),
    (60_000, 0.0),
)
DENSITY_PENALTY_START_TOKENS = 250.0
DENSITY_PENALTY_STEP_TOKENS = 50.0
DENSITY_PENALTY_MAX = 6.0

CATALOG_TOOL_ANCHORS: tuple[tuple[int, float], ...] = (
    (8, 20.0),
    (20, 13.0),
    (50, 4.0),
    (110, 0.0),
)

PILLAR_MAX = {
    "budget": 30,
    "catalog": 20,
    "ergonomics": 30,
    "safety": 20,
}

MISSING_ANNOTATIONS_MAX_PENALTY = 6
MISSING_ANNOTATIONS_MIN_PENALTY = 2
CRITICAL_SCORE_CAP = 55

GRADE_THRESHOLDS: tuple[tuple[int, str], ...] = (
    (95, "A+"),
    (85, "A"),
    (75, "B"),
    (60, "C"),
    (40, "D"),
    (0, "F"),
)

# ---------------------------------------------------------------------------
# Server severity thresholds
# ---------------------------------------------------------------------------
CRITICAL_TOKENS = 10_000
CRITICAL_TOOLS = 50
HIGH_TOKENS = 2_000
HIGH_TOOLS = 15
MEDIUM_TOKENS = 500

# ---------------------------------------------------------------------------
# Lint trigger thresholds
# ---------------------------------------------------------------------------
BLOAT_CATALOG_TOOLS = 20
BLOAT_SCHEMA_TOKENS = 500
BLOAT_SCHEMA_PARAMS = 10
HUGE_ENUM_SIZE = 15
DEEP_NESTING_DEPTH = 4
LONG_DESC_CHARS = 300
LONG_DESC_SERVER_MIN_TOOLS = 3
MIN_OVERLAPPING_DESC_CHARS = 15

ACTION_MUX_MIN_ENUM_WITH_PARAMS = 4
ACTION_MUX_MIN_PARAMS = 5
ACTION_MUX_MIN_ENUM_ALONE = 6

UUID_HEAVY_MIN_UUIDS = 2
UUID_HEAVY_MIN_IDS = 3

CRUD_WRAPPER_MIN_RESOURCES = 3
CRUD_WRAPPER_MIN_VERBS = 3

# ---------------------------------------------------------------------------
# reShapr savings projection defaults
# ---------------------------------------------------------------------------
PROJECTION_SKIP_SCORE = 85
PROJECTION_SKIP_TOKENS = 1_000
PROJECTION_SLIM_TARGET_TOKENS = 95
PROJECTION_LONG_DESC_MIN_TOKENS = 40
PROJECTION_LONG_DESC_MAX_SAVE = 60
PROJECTION_LONG_DESC_SAVE_RATIO = 0.35
PROJECTION_SCOPE_TRIGGER_TOOLS = 15
PROJECTION_SCOPE_TARGET_TOOLS = 8
PROJECTION_MIN_TOKENS_SAVED = 200
PROJECTION_MIN_REDUCTION_PCT = 20.0

# ---------------------------------------------------------------------------
# Vocabulary sets used by static lint detectors
# ---------------------------------------------------------------------------
SAFETY_ANNOTATION_KEYS = (
    "readOnlyHint",
    "destructiveHint",
    "idempotentHint",
    "openWorldHint",
)

LIST_TOOL_WORDS = {"list", "search", "find", "query"}

DESTRUCTIVE_TOOL_WORDS = {
    "delete",
    "destroy",
    "purge",
    "drop",
    "wipe",
    "truncate",
    "erase",
}

CONFIRMATION_PARAMS = {
    "confirm",
    "confirmation",
    "confirmed",
    "confirmation_token",
    "confirm_token",
    "request_id",
    "approval_id",
    "approval_token",
    "dry_run",
    "dryrun",
    "understanding_declaration",
    "content_hash",
    "expected_hash",
    "force_confirm",
}

TWO_STAGE_PREFIX_WORDS = {"request", "preview", "plan", "prepare", "confirm"}

ACTION_DISPATCH_PARAMS = {
    "action",
    "operation",
    "op",
    "command",
    "cmd",
    "method",
}

CRUD_VERB_BUCKETS: dict[str, set[str]] = {
    "list": {"list", "search", "find", "query"},
    "get": {"get", "fetch", "read", "retrieve", "show", "describe"},
    "create": {"create", "add", "new", "insert", "post"},
    "update": {"update", "edit", "patch", "modify", "put", "set"},
    "delete": {"delete", "remove", "destroy", "drop"},
}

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
