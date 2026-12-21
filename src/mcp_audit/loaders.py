from __future__ import annotations

import asyncio
import json
import os
import re
import shlex
from pathlib import Path
from typing import Any

import httpx
import yaml

from mcp_audit import __version__
from mcp_audit.models import HTTP_METHODS
from mcp_audit.spec_parsers import parse_graphql_sdl, parse_proto_spec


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


async def _read_spec_text(source: str, timeout: float = 30.0) -> str:
    if source.startswith(("http://", "https://")):
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as hc:
            r = await hc.get(source)
            r.raise_for_status()
            return r.text
    return Path(source).read_text(encoding="utf-8")


async def load_api_spec(source: str, timeout: float = 30.0) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Load an OpenAPI (YAML/JSON), GraphQL (.graphql/.gql), or gRPC Protobuf (.proto) spec offline."""
    raw_text = await _read_spec_text(source, timeout=timeout)
    lower = source.lower().split("?", 1)[0]

    if lower.endswith((".graphql", ".gql")):
        return parse_graphql_sdl(raw_text, source)
    if lower.endswith(".proto"):
        return parse_proto_spec(raw_text, source)

    # Content-based fallback for extensionless URLs/files
    if re.search(r"\bservice\s+[A-Za-z_][A-Za-z0-9_]*\s*\{", raw_text) and re.search(r"\brpc\s+[A-Za-z_]", raw_text):
        return parse_proto_spec(raw_text, source)
    if re.search(r"\btype\s+(Query|Mutation)\b[^{]*\{", raw_text):
        return parse_graphql_sdl(raw_text, source)

    return _parse_openapi_doc(raw_text, source)


async def load_openapi_spec(source: str, timeout: float = 30.0) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Load a local file or remote URL OpenAPI 3.x / Swagger 2.0 spec and convert operations to MCP tool defs."""
    raw_text = await _read_spec_text(source, timeout=timeout)
    return _parse_openapi_doc(raw_text, source)


def _parse_openapi_doc(raw_text: str, source: str) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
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
