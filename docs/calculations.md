# How `mcp-lean` Calculates Every CLI Metric

Every number printed by `mcp-lean` is deterministic and calculated directly in [`src/mcp_lean/scoring.py`](../src/mcp_lean/scoring.py), [`src/mcp_lean/lints.py`](../src/mcp_lean/lints.py), and [`src/mcp_lean/config.py`](../src/mcp_lean/config.py). This guide walks through each formula with worked examples.

---

## 1. Schema Bytes & Tokens / Turn

For each tool returned by the MCP server (or converted from an OpenAPI, GraphQL, or gRPC/Protobuf spec), `mcp-lean` builds the exact compact JSON object sent to an LLM:

```python
serialized = json.dumps(
    {"name": name, "description": desc, "inputSchema": schema},
    separators=(",", ":"),
)
```

*(Note: MCP `outputSchema` is validated client-side and is not part of standard OpenAI/Anthropic/Gemini tool declarations, so it is excluded from LLM prompt token billing.)*

- **Schema Bytes:** `len(serialized.encode("utf-8"))`
- **Schema Tokens:** `len(tiktoken.get_encoding("o200k_base").encode(serialized))`
- **Catalog Totals:** Sum of `schema_bytes` and `schema_tokens` across all exposed tools.

> **Why `o200k_base`?** It is the standard modern BPE tokenizer and gives consistent, fast, offline token counts across providers within a few percent.

---

## 2. Per-Tool Table Columns (`Params`, `Depth`, `Max Enum`)

- **Params:** Number of keys in `inputSchema.properties`.
- **Depth:** Maximum recursive nesting depth walking `properties`, `items`, `anyOf`, `oneOf`, and `allOf` (starting at `0` for the root schema object).
- **Max Enum:** Largest `len(enum)` list found anywhere inside `inputSchema` (displayed as `-` if no enum exists).

---

## 3. Server Grouping & Severity Status

Tools are grouped into `Per-Server Schema Breakdown`:
- **Single MCP server / OpenAPI spec:** Grouped under `default`.
- **Multi-server gateway or `mcp.json`:** Split by `__` or `-` when `serverInfo.name` indicates a gateway (`litellm`, `gateway`, `mcp-config`), any tool uses `__`, or ≥2 distinct hyphen prefixes repeat across ≥2 tools each.

Each server receives a **Status**:

| Status | Rule |
|---|---|
| `CRITICAL` | `schema_tokens >= 10,000` **or** `tool_count > 50` |
| `HIGH` | `schema_tokens >= 2,000` **or** `tool_count > 15` |
| `MEDIUM` | `schema_tokens >= 500` |
| `OK` | `< 500` tokens and `<= 15` tools |

---

## 4. Health Grade (`0–100`) & 4-Pillar Score Breakdown

If `total_tools == 0`, the score is immediately `0/100` (`F`) with `EMPTY_CATALOG`.

Otherwise, the score is the sum of 4 pillars (**Budget `30` + Catalog `20` + Ergonomics `30` + Safety `20` = `100`**).

### Pillar 1 — Budget (`0–30`)
Smooth piecewise-linear interpolation between anchor points:

| Total Schema Tokens | Base Budget Score |
|---:|---:|
| `≤ 400` | `30` |
| `2,000` | `22` |
| `8,000` | `12` |
| `25,000` | `4` |
| `≥ 60,000` | `0` |

Values between anchors interpolate linearly: `y0 + (y1 - y0) * ((val - x0) / (x1 - x0))`.

**Per-tool density penalty:** If `avg_tokens = total_tokens / total_tools > 250`, subtract:
```text
min(6.0, (avg_tokens - 250) / 50.0)
```
Clamped to `[0, 30]` and rounded to the nearest integer.

### Pillar 2 — Catalog (`0–20`)
Smooth piecewise-linear interpolation based on total tool count:

| Total Tools | Catalog Score |
|---:|---:|
| `1–8` | `20` |
| `20` | `13` |
| `50` | `4` |
| `≥ 110` | `0` |

**1:1 CRUD wrapper penalty:** If any server triggers `CRUD_WRAPPER` (`≥3` resources each exposing `≥3` CRUD verbs), subtract `3` points (clamped to `[0, 20]`).

### Pillar 3 — Ergonomics (`0–30`)
Starts at `30`, then subtracts capped penalties:

| Finding | Penalty | Cap |
|---|---|---:|
| `BLOAT_SCHEMA` (`≥500` tokens or `>10` params) | `-4` per tool | `-10` |
| `HUGE_ENUM` (`enum > 15` values) | `-3` per tool | `-6` |
| `DEEP_NESTING` (`depth ≥ 4`) | `-3` per tool | `-6` |
| `ACTION_MULTIPLEXER` (polymorphic `action`/`operation`/`command` enum dispatcher) | `-3` per tool | `-6` |
| `UUID_HEAVY_INPUT` (`≥2` UUID params or `≥3` opaque `*_id` params) | `-2` per tool | `-6` |
| `MISSING_DESC` (empty description) | `-2` per tool | `-6` |
| `LONG_DESC` (`>300` chars) | `-2` per tool | `-6` |
| `MISSING_PARAM_DESC` (any param missing `description`) | `-2` per tool | `-6` |
| `SCHEMA_NOISE` (`$schema` key, `\t\t`, or `\n\n\n`) | `-1` per tool | `-3` |
| `AMBIGUOUS_NAMES` (duplicate short names across servers) | `-6` global | `-6` |
| `OVERLAPPING_DESCRIPTIONS` (duplicate normalized desc `≥15` chars) | `-4` global | `-4` |

### Pillar 4 — Safety & Output (`0–20`)
Starts at `20`, then subtracts capped penalties:

| Finding | Penalty | Cap |
|---|---|---:|
| `UNBOUNDED_LIST` (leading `list`/`search`/`find`/`query`/`get_all` without pagination param) | `-3` per tool | `-8` |
| `UNPROTECTED_DESTRUCTIVE` (irreversible destructive tool without `confirm`/`dry_run` param or `request_*` sibling) | `-2` per tool | `-4` |
| `MISSING_ANNOTATIONS` (no `readOnlyHint`/`destructiveHint`/`idempotentHint`/`openWorldHint`) | `max(2, round((missing / total_tools) * 6))` | `-6` |
| `COERCIVE_DESC` (`ALWAYS`, `NEVER`, `MUST`, `CRITICAL`, `MANDATORY`, or prompt-override phrases) | `-2` per tool | `-6` |

### Final Score, Caps & Letter Grade
```text
score = budget + catalog + ergonomics + safety
if any server has status == "CRITICAL":
    score = min(score, 55)
```

| Score | Grade |
|---:|:---:|
| `95–100` | `A+` |
| `85–94` | `A` |
| `75–84` | `B` |
| `60–74` | `C` |
| `40–59` | `D` |
| `0–39` | `F` |

### Worked Example: Cloudflare Docs MCP (`89/100`, Grade `A`)
- **Inputs:** `2` tools, `247` total tokens, `readOnlyHint: true` present on both tools.
  - `search_cloudflare_documentation` (`193` tokens): `LONG_DESC`, `MISSING_PARAM_DESC`, `SCHEMA_NOISE`, `UNBOUNDED_LIST`
  - `migrate_pages_to_workers_guide` (`54` tokens): `SCHEMA_NOISE`, `COERCIVE_DESC`
- **Budget:** `247 ≤ 400` and `avg = 123.5 ≤ 250` → **`30/30`**
- **Catalog:** `2 ≤ 8` → **`20/20`**
- **Ergonomics:** `30 - 2 (1 LONG_DESC) - 2 (1 MISSING_PARAM_DESC) - 2 (2 SCHEMA_NOISE)` → **`24/30`**
- **Safety:** `20 - 3 (1 UNBOUNDED_LIST) - 2 (1 COERCIVE_DESC) - 0 (annotations present)` → **`15/20`**
- **Total:** `30 + 20 + 24 + 15 = 89/100` → **`A`**

---

## 5. Terminal Visual Score Bars

Each pillar bar has width `10`:
- `filled = round((val / max_val) * 10)` characters of `█`, remainder `░`.
- Color: **green** if `ratio ≥ 0.80`, **yellow** if `ratio ≥ 0.55`, **red** if `< 0.55`.

---

## 6. Context Window % & Estimated Monthly API Cost

### Context Window %
Prompt caching lowers input token **billing**, but repeated tool schemas still consume the exact same share of the model's active context window (and still affect tool-selection accuracy):

```text
context_window_pct = (total_tokens / 200,000) * 100
```

- Uses a `200,000`-token reference context window (`DEFAULT_CONTEXT_WINDOW = 200_000`).
- **Examples:**
  - Cloudflare Docs (`247` tokens): `(247 / 200,000) * 100 = 0.12%` of 200k context.
  - Stripe raw OpenAPI (`395,743` tokens): `(395,743 / 200,000) * 100 = 197.9%` of 200k context (exceeds the entire window before the user sends a message).

### Uncached vs. 90%-Cached Monthly API Cost

```text
uncached_monthly_cost_usd = (tokens * turns_per_day * 30 / 1,000,000) * price_per_1m
cached_monthly_cost_usd   = uncached_monthly_cost_usd * (1 - 0.90)
```

- **Header & HTML multi-model costs:** Show both **uncached** and **90%-cached** monthly costs side by side across all 6 reference models (`GPT-6.3 Astra $8.00`, `Claude Fable 5.2 $8.00`, `Claude Opus 5.5 $4.00`, `Gemini 4 Neon $3.00`, `Grok 4.7 $2.00`, `DeepSeek V4 Pro $0.66`).
- **Per-Server `Est. $/Mo` column:** Uses `--price-per-1m` (default `$4.00 / 1M`, uncached).
- **JSON fields:** Exposed as `context_window_tokens`, `context_window_pct`, `estimated_monthly_cost_usd`, `estimated_cached_monthly_cost_usd`, `model_costs_usd`, and `cached_model_costs_usd`.

**Worked Example:** `247` tokens at `10,000` turns/day on Claude Opus 5.5 (`$4.00/1M`):
```text
Uncached:   (247 * 10,000 * 30 / 1,000,000) * 4.00 = $296.40/mo
90% Cached: $296.40 * 0.10                         = $29.64/mo
Context %:  (247 / 200,000) * 100                  = 0.12% of 200k context
```

---

## 7. Projected reShapr Savings

Shown only when input-schema bloat is meaningful:
1. Skipped if `total_tokens <= 0` or if the server is already lean (`score >= 85` and `total_tokens < 1,000`).
2. For each tool on a server, estimate slimmed schema tokens:
   - If `BLOAT_SCHEMA`, `HUGE_ENUM`, `DEEP_NESTING`, or `ACTION_MULTIPLEXER`: `min(schema_tokens, 95)`
   - Else if `LONG_DESC`: `max(40, schema_tokens - min(60, int(schema_tokens * 0.35)))`
   - Else: unchanged (`schema_tokens`)
3. If a server exposes `> 15` tools, project operation scoping to `8` tools using the server's **average** slimmed token size (`round(avg_slimmed * 8)`). Otherwise keep all tools.
4. Compute `tokens_saved = total_tokens - projected_tokens` and `reduction_pct = tokens_saved / total_tokens * 100`.
5. **Display gate:** Shown only when `tokens_saved >= 200` **and** `reduction_pct >= 20%`.
6. **Projected Grade:** Computed by passing `(projected_tokens, projected_tools)` back through the same 4-pillar scorer.
7. **Projected Monthly Savings:** `current_cost - projected_cost` using `--price-per-1m` (default `$4.00/1M`).

**Worked Example: Context7 (`1,215` tokens across 2 bloated tools):**
- Both tools have `BLOAT_SCHEMA` (`629` and `586` tokens) → slimmed to `95 + 95 = 190` tokens.
- `tokens_saved = 1,025` (`≥ 200`), `reduction_pct = 84.4%` (`≥ 20%`).
- `Est. Monthly Savings (@ $4/1M, 10k turns/day)`: `1,025 * 300,000 / 1M * $4 = $1,230/mo`.

---

## 8. Before vs. After Comparison (`--compare`)

Given `before` and `after` reports:
- `token_delta = after.total_tokens - before.total_tokens`
- `token_reduction_pct = ((before.total_tokens - after.total_tokens) / before.total_tokens) * 100`
- `tool_delta = after.total_tools - before.total_tools`
- `byte_delta = after.total_bytes - before.total_bytes`
- `monthly_savings_usd = before.monthly_cost_usd - after.monthly_cost_usd` (computed per model as well).
