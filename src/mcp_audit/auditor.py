from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import tiktoken
import yaml

from mcp_audit import __version__

DEFAULT_PRICE_PER_1M_INPUT = 4.00
DEFAULT_TURNS_PER_DAY = 10_000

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
    global_findings: list[str]
    servers: list[ServerAudit]
    tools: list[ToolAudit]
    reshapr_projection: ReshaprProjection | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "endpoint": self.endpoint,
            "protocol_version": self.protocol_version,
            "server_info": self.server_info,
            "score": self.score,
            "grade": self.grade,
            "global_findings": self.global_findings,
            "total_tools": self.total_tools,
            "total_bytes": self.total_bytes,
            "total_tokens": self.total_tokens,
            "turns_per_day": self.turns_per_day,
            "price_per_1m_usd": self.price_per_1m,
            "estimated_monthly_cost_usd": round(self.monthly_cost_usd, 2),
            "model_costs_usd": {k: round(v, 2) for k, v in self.model_costs_usd.items()},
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

    def to_dict(self) -> dict[str, Any]:
        return {
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "token_delta": self.token_delta,
            "token_reduction_pct": round(self.token_reduction_pct, 2),
            "byte_delta": self.byte_delta,
            "tool_delta": self.tool_delta,
            "monthly_savings_usd": round(self.monthly_savings_usd, 2),
            "model_savings_usd": {k: round(v, 2) for k, v in self.model_savings_usd.items()},
        }


def _parse_json_or_sse(resp: httpx.Response) -> dict[str, Any]:
    ct = (resp.headers.get("content-type") or "").lower()
    text = resp.text.strip()
    if "text/event-stream" in ct or text.startswith("event:") or text.startswith("data:"):
        last_data = None
        for line in text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    last_data = payload
        if last_data:
            return json.loads(last_data)
    return resp.json()


async def fetch_mcp_tools(
    url: str,
    headers: dict[str, str],
    timeout: float = 30.0,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Fetch tools from any Streamable HTTP MCP server (tries 2026-07-28 first, then 2025-11-25)."""
    base_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **headers,
    }
    async with httpx.AsyncClient(timeout=timeout) as hc:
        meta_26 = {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
        }
        h26 = {**base_headers, "Mcp-Protocol-Version": "2026-07-28", "Mcp-Method": "server/discover"}
        try:
            r_disc = await hc.post(
                url,
                headers=h26,
                json={"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {"_meta": meta_26}},
            )
            if r_disc.status_code == 200:
                disc_data = _parse_json_or_sse(r_disc)
                if "result" in disc_data:
                    result = disc_data["result"]
                    srv_info = (
                        (result.get("_meta") or {}).get("io.modelcontextprotocol/serverInfo")
                        or result.get("serverInfo")
                        or {}
                    )
                    tools = await _list_all_pages_stateless(hc, url, base_headers, meta_26)
                    return "2026-07-28", srv_info, tools
        except Exception:
            pass

        r_init = await hc.post(
            url,
            headers=base_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "mcp-lean", "version": __version__},
                },
            },
        )
        r_init.raise_for_status()
        init_data = _parse_json_or_sse(r_init)
        if "error" in init_data:
            raise RuntimeError(f"MCP initialize failed: {init_data['error']}")
        init_result = init_data.get("result") or {}
        proto = init_result.get("protocolVersion", "2025-11-25")
        srv_info = init_result.get("serverInfo") or {}
        session_id = r_init.headers.get("mcp-session-id")

        sess_headers = {**base_headers}
        if session_id:
            sess_headers["Mcp-Session-Id"] = session_id

        try:
            await hc.post(
                url,
                headers=sess_headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            )
        except Exception:
            pass

        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        req_id = 2
        while True:
            params: dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            r_list = await hc.post(
                url,
                headers=sess_headers,
                json={"jsonrpc": "2.0", "id": req_id, "method": "tools/list", "params": params},
            )
            r_list.raise_for_status()
            list_data = _parse_json_or_sse(r_list)
            if "error" in list_data:
                raise RuntimeError(f"MCP tools/list failed: {list_data['error']}")
            res = list_data.get("result") or {}
            tools.extend(res.get("tools") or [])
            cursor = res.get("nextCursor")
            req_id += 1
            if not cursor:
                break

        if session_id:
            try:
                await hc.delete(url, headers=sess_headers)
            except Exception:
                pass

        return proto, srv_info, tools


async def _list_all_pages_stateless(
    hc: httpx.AsyncClient,
    url: str,
    base_headers: dict[str, str],
    meta_26: dict[str, Any],
) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    cursor: str | None = None
    req_id = 2
    h_list = {**base_headers, "Mcp-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"}
    while True:
        params: dict[str, Any] = {"_meta": meta_26}
        if cursor:
            params["cursor"] = cursor
        r = await hc.post(
            url,
            headers=h_list,
            json={"jsonrpc": "2.0", "id": req_id, "method": "tools/list", "params": params},
        )
        r.raise_for_status()
        data = _parse_json_or_sse(r)
        if "error" in data:
            raise RuntimeError(f"MCP tools/list (2026-07-28) failed: {data['error']}")
        res = data.get("result") or {}
        tools.extend(res.get("tools") or [])
        cursor = res.get("nextCursor")
        req_id += 1
        if not cursor:
            break
    return tools


async def fetch_mcp_tools_stdio(
    command: str | list[str],
    env: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Spawn a local stdio MCP server, run initialize + tools/list, and cleanly terminate it."""
    argv = shlex.split(command) if isinstance(command, str) else list(command)
    if not argv:
        raise ValueError("Empty stdio command.")

    run_env = os.environ.copy()
    if env:
        run_env.update({str(k): str(v) for k, v in env.items()})

    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=run_env,
    )
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None

    async def _send(payload: dict[str, Any]) -> None:
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        proc.stdin.write(raw)
        await proc.stdin.drain()

    async def _recv(expected_id: int) -> dict[str, Any]:
        while True:
            line = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
            if not line:
                stderr_bytes = b""
                try:
                    stderr_bytes = await asyncio.wait_for(proc.stderr.read(4096), timeout=1.0)
                except Exception:
                    pass
                err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
                detail = f": {err_msg}" if err_msg else ""
                raise RuntimeError(f"stdio MCP server exited before responding{detail}")
            text = line.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and data.get("id") == expected_id:
                return data

    try:
        await _send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "mcp-lean", "version": __version__},
                },
            }
        )
        init_data = await _recv(1)
        if "error" in init_data:
            raise RuntimeError(f"stdio MCP initialize failed: {init_data['error']}")
        init_res = init_data.get("result") or {}
        proto = f"{init_res.get('protocolVersion', '2025-11-25')} (stdio)"
        srv_info = init_res.get("serverInfo") or {"name": Path(argv[0]).name}

        await _send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        req_id = 2
        while True:
            params: dict[str, Any] = {}
            if cursor:
                params["cursor"] = cursor
            await _send({"jsonrpc": "2.0", "id": req_id, "method": "tools/list", "params": params})
            list_data = await _recv(req_id)
            if "error" in list_data:
                raise RuntimeError(f"stdio MCP tools/list failed: {list_data['error']}")
            res = list_data.get("result") or {}
            tools.extend(res.get("tools") or [])
            cursor = res.get("nextCursor")
            req_id += 1
            if not cursor:
                break

        return proto, srv_info, tools
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
        if proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                    await proc.wait()
                except Exception:
                    pass


async def load_mcp_config(
    config_path: str,
    timeout: float = 30.0,
) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Audit all MCP servers defined in a Claude Desktop, Cursor, or VS Code mcp.json file."""
    path = Path(config_path).expanduser()
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict):
        raise ValueError(f"'{config_path}' must be a JSON object.")

    servers_map = (
        doc.get("mcpServers")
        or doc.get("servers")
        or ((doc.get("mcp") or {}).get("servers") if isinstance(doc.get("mcp"), dict) else None)
    )
    if not isinstance(servers_map, dict) or not servers_map:
        raise ValueError(
            f"No MCP servers found in '{config_path}' (expected 'mcpServers' or 'servers' object)."
        )

    all_tools: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    succeeded = 0
    total = 0

    for srv_name, cfg in servers_map.items():
        if not isinstance(cfg, dict) or cfg.get("disabled") is True:
            continue
        total += 1
        try:
            if cfg.get("command"):
                args = cfg.get("args") or []
                cmd = [str(cfg["command"]), *(str(a) for a in args)]
                env = cfg.get("env") if isinstance(cfg.get("env"), dict) else None
                _, _, srv_tools = await fetch_mcp_tools_stdio(cmd, env=env, timeout=timeout)
            elif cfg.get("url") or cfg.get("serverUrl"):
                url = str(cfg.get("url") or cfg.get("serverUrl"))
                hdrs = {str(k): str(v) for k, v in (cfg.get("headers") or {}).items()}
                _, _, srv_tools = await fetch_mcp_tools(url, hdrs, timeout=timeout)
            else:
                errors[srv_name] = "missing 'command' or 'url'"
                continue

            for t in srv_tools:
                t_copy = dict(t)
                raw_name = str(t_copy.get("name") or "")
                if not raw_name.startswith((f"{srv_name}__", f"{srv_name}-")):
                    t_copy["name"] = f"{srv_name}__{raw_name}"
                all_tools.append(t_copy)
            succeeded += 1
        except Exception as exc:
            errors[srv_name] = str(exc)

    if total == 0:
        raise ValueError(f"All servers in '{config_path}' are disabled or invalid.")
    if succeeded == 0:
        summary = "; ".join(f"{k}: {v}" for k, v in errors.items())
        raise RuntimeError(f"Failed to audit any server from '{config_path}' ({summary})")

    server_info: dict[str, Any] = {
        "name": f"mcp-config ({path.name})",
        "version": f"{succeeded}/{total} servers",
    }
    if errors:
        server_info["errors"] = errors
    return "mcp-config", server_info, all_tools


def _resolve_ref(doc: dict[str, Any], node: Any, seen: set[str] | None = None) -> Any:
    """Resolve internal JSON Pointer $ref within an OpenAPI document."""
    if seen is None:
        seen = set()
    if isinstance(node, dict):
        if "$ref" in node and isinstance(node["$ref"], str) and node["$ref"].startswith("#/"):
            ref = node["$ref"]
            if ref in seen:
                return {"type": "object"}
            target: Any = doc
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                if isinstance(target, dict) and part in target:
                    target = target[part]
                else:
                    return node
            return _resolve_ref(doc, target, seen | {ref})
        return {k: _resolve_ref(doc, v, seen) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve_ref(doc, item, seen) for item in node]
    return node


def _sanitize_op_name(method: str, path: str, op_id: str | None) -> str:
    if op_id:
        return op_id
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", path).strip("_")
    return f"{method.lower()}_{slug}" if slug else method.lower()


async def load_openapi_spec(source: str, timeout: float = 30.0) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Load a local file or remote URL OpenAPI 3.x / Swagger 2.0 spec and convert operations to MCP tool defs."""
    if source.startswith(("http://", "https://")):
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as hc:
            r = await hc.get(source)
            r.raise_for_status()
            raw_text = r.text
    else:
        raw_text = Path(source).read_text(encoding="utf-8")

    doc = yaml.safe_load(raw_text)
    if not isinstance(doc, dict) or "paths" not in doc:
        raise ValueError(f"'{source}' does not look like a valid OpenAPI/Swagger document (missing 'paths').")

    info = doc.get("info") or {}
    server_info = {
        "name": info.get("title") or Path(source).name,
        "version": str(info.get("version") or "1.0"),
    }
    spec_ver = f"openapi-{doc.get('openapi') or doc.get('swagger') or '3.x'} (offline)"

    tools: list[dict[str, Any]] = []
    for path, path_item in (doc.get("paths") or {}).items():
        if not isinstance(path_item, dict):
            continue
        path_params = path_item.get("parameters") or []
        for method in HTTP_METHODS:
            op = path_item.get(method)
            if not isinstance(op, dict):
                continue
            tool_name = _sanitize_op_name(method, path, op.get("operationId"))
            desc = (op.get("summary") or op.get("description") or "").strip()

            properties: dict[str, Any] = {}
            required: list[str] = []

            for raw_p in [*path_params, *(op.get("parameters") or [])]:
                p = _resolve_ref(doc, raw_p)
                if not isinstance(p, dict) or not p.get("name"):
                    continue
                pname = str(p["name"])
                pschema = _resolve_ref(doc, p.get("schema") or {"type": p.get("type", "string")})
                if isinstance(pschema, dict):
                    pschema = dict(pschema)
                    if p.get("description") and "description" not in pschema:
                        pschema["description"] = p["description"]
                properties[pname] = pschema
                if p.get("required") and pname not in required:
                    required.append(pname)

            # OpenAPI 3 requestBody
            req_body = _resolve_ref(doc, op.get("requestBody"))
            if isinstance(req_body, dict):
                content = req_body.get("content") or {}
                json_media = content.get("application/json") or next(iter(content.values()), None)
                if isinstance(json_media, dict) and "schema" in json_media:
                    body_schema = _resolve_ref(doc, json_media["schema"])
                    if isinstance(body_schema, dict) and isinstance(body_schema.get("properties"), dict):
                        for bk, bv in body_schema["properties"].items():
                            properties[bk] = bv
                        for br in body_schema.get("required") or []:
                            if br not in required:
                                required.append(str(br))
                    elif isinstance(body_schema, dict):
                        properties["body"] = body_schema
                        if req_body.get("required"):
                            required.append("body")

            input_schema: dict[str, Any] = {"type": "object", "properties": properties}
            if required:
                input_schema["required"] = required
            tools.append({"name": tool_name, "description": desc, "inputSchema": input_schema})

    return spec_ver, server_info, tools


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


def _compute_score_and_grade(
    total_tokens: int,
    total_tools: int,
    servers: list[ServerAudit],
    tools: list[ToolAudit],
    global_findings: list[str],
) -> tuple[int, str]:
    score = 100

    # Token budget penalty
    if total_tokens > 50_000:
        score -= 55
    elif total_tokens > 20_000:
        score -= 42
    elif total_tokens > 8_000:
        score -= 30
    elif total_tokens > 3_000:
        score -= 20
    elif total_tokens > 1_000:
        score -= 10
    elif total_tokens > 500:
        score -= 4

    # Tool catalog sprawl penalty
    if total_tools > 100:
        score -= 35
    elif total_tools > 50:
        score -= 28
    elif total_tools > 20:
        score -= 12

    # Per-tool ergonomics penalties (capped)
    bloat_tools = sum(1 for t in tools if "BLOAT_SCHEMA" in t.findings)
    huge_enums = sum(1 for t in tools if "HUGE_ENUM" in t.findings)
    deep_nesting = sum(1 for t in tools if "DEEP_NESTING" in t.findings)
    missing_desc = sum(1 for t in tools if "MISSING_DESC" in t.findings)

    score -= min(15, bloat_tools * 4)
    score -= min(10, huge_enums * 3)
    score -= min(10, deep_nesting * 3)
    score -= min(8, missing_desc * 2)

    if "AMBIGUOUS_NAMES" in global_findings:
        score -= 8
    if "OVERLAPPING_DESCRIPTIONS" in global_findings:
        score -= 5

    unbounded = sum(1 for t in tools if "UNBOUNDED_LIST" in t.findings)
    score -= min(6, unbounded * 2)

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

    return score, grade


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
    by_server: dict[str, list[ToolAudit]],
    turns_per_day: int,
    price_per_1m: float,
    current_cost: float,
    current_model_costs: dict[str, float],
) -> ReshaprProjection | None:
    """Estimate achievable token & cost reduction using reShapr catalog scoping + CustomTools."""
    if total_tokens <= 0:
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

    if projected_tokens >= total_tokens:
        return None
    reduction_pct = (total_tokens - projected_tokens) / total_tokens * 100.0
    if reduction_pct < 15.0:
        return None

    proj_score, proj_grade = _compute_score_and_grade(projected_tokens, projected_tools, [], [], [])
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
    hyphen_prefixes = {t["name"].split("-", 1)[0] for t in raw_tools if "-" in t.get("name", "")}
    has_dunder_prefix = any("__" in t.get("name", "") for t in raw_tools)
    is_gateway = (
        "litellm" in srv_name_hint
        or "gateway" in srv_name_hint
        or "mcp-config" in srv_name_hint
        or has_dunder_prefix
        or (len(raw_tools) > 1 and len(hyphen_prefixes) >= 2)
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
        for ta, nd in zip(tool_audits, norm_descs):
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
    total_cost = _estimate_monthly_cost(total_tokens, turns_per_day, price_per_1m)
    model_costs = {
        model: _estimate_monthly_cost(total_tokens, turns_per_day, price)
        for model, price in MODEL_PRICES_PER_1M.items()
    }
    score, grade = _compute_score_and_grade(
        total_tokens, len(tool_audits), server_audits, tool_audits, global_findings
    )
    projection = _compute_reshapr_projection(
        total_tokens=total_tokens,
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
        global_findings=global_findings,
        servers=server_audits,
        tools=tool_audits,
        reshapr_projection=projection,
    )


def compare_reports(before: AuditReport, after: AuditReport) -> CompareReport:
    token_delta = after.total_tokens - before.total_tokens
    reduction_pct = ((before.total_tokens - after.total_tokens) / before.total_tokens * 100.0) if before.total_tokens else 0.0
    byte_delta = after.total_bytes - before.total_bytes
    tool_delta = after.total_tools - before.total_tools
    monthly_savings = before.monthly_cost_usd - after.monthly_cost_usd
    model_savings = {
        model: before.model_costs_usd.get(model, 0.0) - after.model_costs_usd.get(model, 0.0)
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
    )
