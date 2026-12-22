# Grading, Lints & Cost Model

`mcp-lean` scores any MCP server or API spec (OpenAPI, GraphQL, gRPC/Protobuf) from **0 to 100** (`A+` to `F`) across **4 transparent pillars**.

### Scope: Static Initialization Audit vs. Runtime Lifecycle

MCP context overhead happens on two axes:

1. **Initialization (Catalog) Tax** — the `tools/list` schema footprint sent to the LLM on every turn, plus structural design smells (1:1 CRUD wrappers, action multiplexers, UUID-heavy inputs, missing pagination/confirmation guardrails). **`mcp-lean` audits this axis purely statically and read-only** (zero live tool calls, safe for CI).
2. **Operational (Lifecycle) Tax** — live response payload bloat, multi-turn lookup loops, verbose error dumps, and runtime auth/caching behavior. `mcp-lean` flags static proxies for these risks (`CRUD_WRAPPER`, `UUID_HEAVY_INPUT`, `UNBOUNDED_LIST`) and pairs with **[reShapr](https://reshapr.io)** (`CustomTools`, `ToolsOutputFilters` / TOON, and runtime governance) to solve them at runtime.

As an operational benchmark, lean single-service MCP surfaces typically stay around **5–10 tools** and **under ~10 KB (~2,500 tokens)** (`mcp-lean` awards full Catalog credit at `≤8` tools and marks `≥2,000` tokens as `HIGH`).

---

## 4-Pillar Rubric (100 Points)

| Pillar | Max Points | What It Measures |
|---|---:|---|
| **Budget** | `30` | Total input schema tokens per turn (smooth curve from `≤400` to `60,000+`) plus per-tool token density (`avg > 250` tokens/tool) |
| **Catalog** | `20` | Tool count / sprawl (`1–8` tools = `20/20`, smoothly tapering down to `0` at `110+` tools) plus 1:1 REST/CRUD wrapper detection |
| **Ergonomics** | `30` | Schema complexity, action multiplexers, UUID-heavy inputs, parameter docs, description clarity, `$schema`/whitespace noise, and naming/description ambiguity |
| **Safety & Output** | `20` | Unbounded list/search endpoints (response context-bomb risk), MCP safety annotations (`readOnlyHint`, etc.), unguarded destructive operations, and imperative prompt steering |

### Grade Scale

| Grade | Score |
|---|---|
| `A+` | `95–100` |
| `A` | `85–94` |
| `B` | `75–84` |
| `C` | `60–74` |
| `D` | `40–59` |
| `F` | `0–39` *(or `0` tools / `EMPTY_CATALOG`)* |

*(Any server rated `CRITICAL` — `≥10,000` tokens or `>50` tools — caps the overall score at `55`.)*

---

## Lint Codes

| Lint Code | Pillar | Trigger | Why It Matters |
|---|---|---|---|
| `BLOAT_CATALOG` | Catalog | Server exposes `>20` tools | Tool sprawl degrades LLM selection accuracy and inflates every turn |
| `CRUD_WRAPPER` | Catalog | `≥3` resources each expose `≥3` CRUD verbs (`list`/`get`/`create`/`update`/`delete`) | 1:1 REST wrappers force multi-turn "web browser" loops instead of intent-driven tools |
| `BLOAT_SCHEMA` | Ergonomics | Tool `≥500` tokens or `>10` params | Heavy parameter schemas waste tokens and increase argument errors |
| `ACTION_MULTIPLEXER` | Ergonomics | Polymorphic `action`/`operation`/`command`/`method` enum (`≥4` values with `≥5` params, or `≥6` values) | Hides many sub-actions inside one fat union schema without reducing round-trips |
| `UUID_HEAVY_INPUT` | Ergonomics | Tool requires `≥2` UUID params (`format: "uuid"` / `*_uuid`) or `≥3` opaque `*_id` params | Forces extra lookup turns and increases UUID copy/transcription errors |
| `HUGE_ENUM` | Ergonomics | Enum with `>15` values | Giant enum lists burn prompt tokens on every turn |
| `DEEP_NESTING` | Ergonomics | JSON Schema nesting depth `≥4` | Deeply nested objects are error-prone for LLMs to construct |
| `MISSING_DESC` | Ergonomics | Empty tool description | LLM must guess the tool's purpose from its name alone |
| `LONG_DESC` | Ergonomics | Description `>300` characters | Verbose prose inflates per-turn schema overhead |
| `MISSING_PARAM_DESC` | Ergonomics | Any parameter lacks a `description` | Forces the LLM to guess parameter formats and constraints |
| `SCHEMA_NOISE` | Ergonomics | Redundant `$schema` URI or `\t\t` / blank-line bloat | Wastes input tokens on boilerplate with zero LLM value |
| `AMBIGUOUS_NAMES` | Ergonomics | Duplicate short tool names across servers | Causes cross-server collisions in multi-MCP gateways |
| `OVERLAPPING_DESC` | Ergonomics | Duplicate descriptions across tools | Confuses the model when choosing between similar tools |
| `UNBOUNDED_LIST` | Safety | Leading `list`/`search`/`find`/`query` tool missing pagination params | Risk of dumping massive raw JSON payloads into context |
| `UNPROTECTED_DESTRUCTIVE` | Safety | Irreversible destructive tool (`destructiveHint: true` or `delete_*`/`purge_*`/`drop_*`/`wipe_*`) with no `confirm`/`dry_run` param or paired `request_*` tool | In autonomous/unattended agent runs (no client approval popup), a bad argument can trigger irreversible data loss |
| `MISSING_ANNOTATIONS` | Safety | Missing MCP safety hints (`readOnlyHint`, `destructiveHint`, etc.) | Clients cannot distinguish safe reads from destructive writes |
| `COERCIVE_DESC` | Safety | Imperative steering (`ALWAYS`, `MUST`, `NEVER`, etc.) | Tool-poisoning / prompt-hijacking smell in tool descriptions |
| `EMPTY_CATALOG` | Global | Server exposes `0` tools | Indicates a broken or misconfigured MCP endpoint |

---

## Monthly API Cost Model

Every LLM request sends all exposed MCP tool definitions as input tokens:

```text
Monthly API Cost = (Schema Tokens × Turns/Day × 30 / 1,000,000) × Price per 1M Input Tokens
```

- **Default assumption:** `10,000` turns/day (production agent scale), **uncached** API input rates.
- **Prompt caching:** Providers typically discount cached repeated tool schemas by **~90%** (shown per model in terminal, Markdown, JSON, and `--html` reports).
- **Custom volume / rate:** Adjust anytime with `--turns-per-day <N>` and `--price-per-1m <USD>`.

### Built-In Reference Models (Standard Input Rates)

| Model | Input / 1M Tokens |
|---|---:|
| **GPT-6.3 Astra** | `$8.00` |
| **Claude Fable 5.2** | `$8.00` |
| **Claude Opus 5.5** | `$4.00` |
| **Gemini 4 Neon** | `$3.00` |
| **Grok 4.7** | `$2.00` |
| **DeepSeek V4 Pro** | `$0.66` |

---

## How reShapr Recommendations Work

`mcp-lean` only shows **input token & dollar savings projections** when bloat is genuinely meaningful (`≥200` tokens saved and `≥20%` reduction; skipped on already-lean `<1,000`-token `A`/`A+` servers).

When input schemas are already small but runtime risks exist (`UNBOUNDED_LIST`, `MISSING_ANNOTATIONS`, or `UNPROTECTED_DESTRUCTIVE`), `mcp-lean` instead highlights **[reShapr](https://reshapr.io)** runtime improvements:
- **`ToolsOutputFilters` (TOON):** Compacts and TOON-encodes repeating JSON payloads (`~40–60%` smaller live responses, zero backend rewrite).
- **`CustomTools`:** Replaces bloated or messy schemas with slim, task-focused wrappers.
- **MCP Runtime Governance:** Centralized OAuth/API keys, quotas, rate limits, and clean tool metadata.
