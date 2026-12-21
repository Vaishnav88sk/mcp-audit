from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx
import tiktoken

DEFAULT_PRICE_PER_1M_INPUT = 2.50  # GPT-4o input price ($/1M tokens)
DEFAULT_TURNS_PER_DAY = 10_000


@dataclass
class ToolAudit:
    name: str
    server: str
    short_name: str
    description: str
    param_count: int
    required_params: list[str]
    all_params: list[str]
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
    servers: list[ServerAudit]
    tools: list[ToolAudit]

    def to_dict(self) -> dict[str, Any]:
        return {
            "endpoint": self.endpoint,
            "protocol_version": self.protocol_version,
            "server_info": self.server_info,
            "total_tools": self.total_tools,
            "total_bytes": self.total_bytes,
            "total_tokens": self.total_tokens,
            "turns_per_day": self.turns_per_day,
            "price_per_1m_usd": self.price_per_1m,
            "estimated_monthly_cost_usd": round(self.monthly_cost_usd, 2),
            "servers": [s.__dict__ for s in self.servers],
            "tools": [t.__dict__ for t in self.tools],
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
        # 1. Try stateless MCP 2026-07-28 discovery first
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
                    srv_info = (result.get("_meta") or {}).get("io.modelcontextprotocol/serverInfo") or result.get("serverInfo") or {}
                    tools = await _list_all_pages_stateless(hc, url, base_headers, meta_26)
                    return "2026-07-28", srv_info, tools
        except Exception:
            pass

        # 2. Fall back to session-based MCP 2025-11-25 (initialize -> tools/list)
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
                    "clientInfo": {"name": "reshapr-mcp-audit", "version": "0.1.0"},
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

        # Send initialized notification (best-effort)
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


def _split_server_prefix(tool_name: str, is_gateway: bool) -> tuple[str, str]:
    """Split LiteLLM/gateway '<server>-<tool>' or '<server>__<tool>' namespacing when present."""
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


def audit_tools(
    endpoint: str,
    protocol_version: str,
    server_info: dict[str, Any],
    raw_tools: list[dict[str, Any]],
    turns_per_day: int = DEFAULT_TURNS_PER_DAY,
    price_per_1m: float = DEFAULT_PRICE_PER_1M_INPUT,
) -> AuditReport:
    enc = tiktoken.get_encoding("o200k_base")

    # Detect gateway-style prefixed names (e.g. LiteLLM 'server-tool' or 'server__tool')
    srv_name_hint = str(server_info.get("name", "")).lower()
    hyphen_prefixes = {t["name"].split("-", 1)[0] for t in raw_tools if "-" in t.get("name", "")}
    is_gateway = (
        "litellm" in srv_name_hint
        or "gateway" in srv_name_hint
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

        llm_def = {"name": name, "description": desc, "inputSchema": schema}
        serialized = json.dumps(llm_def, separators=(",", ":"))
        s_bytes = len(serialized.encode("utf-8"))
        s_tokens = len(enc.encode(serialized))

        server, short_name = _split_server_prefix(name, is_gateway)
        findings: list[str] = []
        if s_tokens >= 500 or len(props) > 10:
            findings.append("BLOAT_SCHEMA")
        if not desc:
            findings.append("MISSING_DESC")

        ta = ToolAudit(
            name=name,
            server=server,
            short_name=short_name,
            description=desc,
            param_count=len(props),
            required_params=[str(r) for r in req],
            all_params=[str(k) for k in props.keys()],
            schema_bytes=s_bytes,
            schema_tokens=s_tokens,
            findings=findings,
        )
        tool_audits.append(ta)
        by_server.setdefault(server, []).append(ta)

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
        servers=server_audits,
        tools=tool_audits,
    )


def generate_reshapr_suggestions(report: AuditReport) -> list[str]:
    """Generate tailored reShapr remediation snippets for bloated servers and tools."""
    snippets: list[str] = []

    bloated_servers = [s for s in report.servers if "BLOAT_CATALOG" in s.findings]
    for srv in bloated_servers[:2]:
        sample_ops = [t.short_name for t in report.tools if t.server == srv.name][:3]
        ops_json = json.dumps(sample_ops)
        snippets.append(
            f"# 1. Trim '{srv.name}' ({srv.tool_count} tools -> {srv.schema_tokens:,} tokens/turn)\n"
            f"# Import only the operations your agent actually needs with --io:\n"
            f"reshapr import -u <YOUR_API_SPEC_URL> --sn '{srv.name}' --sv '1.0' \\\n"
            f"  --be <YOUR_BACKEND_URL> --io '{ops_json}'"
        )

    bloated_tools = [t for t in report.tools if "BLOAT_SCHEMA" in t.findings]
    if bloated_tools:
        top = bloated_tools[0]
        keep_params = (top.required_params or top.all_params[:3])[:4]
        prop_lines = "\n".join(
            f"        {p}:\n          type: string" for p in keep_params
        )
        req_lines = "\n".join(f"        - {p}" for p in keep_params)
        arg_lines = "\n".join(f'      {p}: "${{{p}}}"' for p in keep_params)

        snippets.append(
            f"# 2. Shrink '{top.name}' schema ({top.param_count} params, {top.schema_tokens:,} tokens -> ~80 tokens)\n"
            f"# Save as custom-tool.yaml and attach with: reshapr attach -f custom-tool.yaml\n"
            f"apiVersion: reshapr.io/v1alpha1\n"
            f"kind: CustomTools\n"
            f"service:\n"
            f"  name: {top.server}\n"
            f'  version: "1.0"\n'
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
            f"{arg_lines}"
        )

        snippets.append(
            f"# 3. Cut response payload tokens with Output Filters + TOON\n"
            f"# Save as output-filter.yaml and attach with: reshapr attach -f output-filter.yaml\n"
            f"apiVersion: reshapr.io/v1alpha1\n"
            f"kind: ToolsOutputFilters\n"
            f"service:\n"
            f"  name: {top.server}\n"
            f'  version: "1.0"\n'
            f"filters:\n"
            f"  {top.short_name}:\n"
            f"    compact: true\n"
            f"    convertToToon: true"
        )

    return snippets
