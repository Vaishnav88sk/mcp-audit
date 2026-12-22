"""Unit tests for OpenAPI, GraphQL SDL, gRPC Protobuf, and HTTP/SSE loader helpers."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from mcp_lean.loaders import _parse_json_or_sse, _resolve_ref, load_api_spec, load_mcp_config
from mcp_lean.spec_parsers import parse_graphql_sdl, parse_proto_spec


def test_openapi_circular_ref_and_swagger2(fixture_path):
    proto, info, tools = asyncio.run(load_api_spec(str(fixture_path("openapi_v2_circular.yaml"))))
    assert proto == "openapi-2.0 (offline)"
    assert info["name"] == "Legacy Pet API"
    assert len(tools) == 1
    assert tools[0]["name"] == "get_nodes_id"
    props = tools[0]["inputSchema"]["properties"]
    assert "id" in props
    assert props["filter"]["properties"]["next"] == {"type": "object"}
    assert tools[0]["inputSchema"]["required"] == ["id"]


def test_openapi_invalid_document_raises(tmp_path: Path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("hello: world\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing 'paths'"):
        asyncio.run(load_api_spec(str(bad)))


def test_resolve_ref_handles_escaped_pointer_and_missing_target():
    doc = {"components": {"schemas": {"a/b~c": {"type": "integer"}}}}
    assert _resolve_ref(doc, {"$ref": "#/components/schemas/a~1b~0c"}) == {"type": "integer"}
    missing = {"$ref": "#/components/schemas/DoesNotExist"}
    assert _resolve_ref(doc, missing) == missing


def test_graphql_recursive_input_comments_and_extend_type(fixture_path):
    gql_path = fixture_path("graphql_recursive.gql")
    proto, info, tools = parse_graphql_sdl(gql_path.read_text(encoding="utf-8"), gql_path.name)
    assert proto == "graphql-sdl (offline)"
    assert info["name"] == "graphql_recursive"
    by_name = {t["name"]: t for t in tools}
    assert set(by_name.keys()) == {"searchNodes", "resetTree"}

    filter_prop = by_name["searchNodes"]["inputSchema"]["properties"]["filter"]
    assert filter_prop["properties"]["priority"]["enum"] == ["LOW", "HIGH"]
    assert filter_prop["properties"]["children"] == {"type": "array", "items": {"type": "object"}}
    assert by_name["resetTree"]["inputSchema"]["required"] == ["confirm"]


def test_graphql_without_operations_raises():
    with pytest.raises(ValueError, match="Query or Mutation"):
        parse_graphql_sdl("type User { id: ID! }", "empty.graphql")


def test_proto_multi_service_nested_messages_maps_and_streaming(fixture_path):
    proto_path = fixture_path("grpc_multi_service.proto")
    proto, info, tools = parse_proto_spec(proto_path.read_text(encoding="utf-8"), proto_path.name)
    assert proto == "grpc-proto3 (offline)"
    assert info == {"name": "acme.billing.v1", "version": "proto3"}

    by_name = {t["name"]: t for t in tools}
    assert set(by_name.keys()) == {"BillingAdmin_CreateInvoice", "BillingStream_WatchEvents"}

    props = by_name["BillingAdmin_CreateInvoice"]["inputSchema"]["properties"]
    assert props["customer_slug"] == {"type": "string", "description": "Customer account slug"}
    assert props["metadata"] == {"type": "object", "description": "Extra key/value metadata"}
    assert props["lines"]["type"] == "array"
    assert props["lines"]["items"]["properties"] == {"sku": {"type": "string"}}
    assert props["parent"] == {"type": "object", "properties": {}}


def test_proto_without_service_raises():
    with pytest.raises(ValueError, match="gRPC service RPC"):
        parse_proto_spec('syntax = "proto3"; message Ping { string msg = 1; }', "no_svc.proto")


def test_load_api_spec_content_detection_without_extension(fixture_path):
    proto, _, tools = asyncio.run(load_api_spec(str(fixture_path("graphql_no_ext"))))
    assert proto == "graphql-sdl (offline)"
    assert [t["name"] for t in tools] == ["ping"]


def test_parse_json_or_sse_supports_both_transports():
    json_resp = httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"ok": True}})
    assert _parse_json_or_sse(json_resp)["result"] == {"ok": True}

    sse_body = (
        "event: message\n"
        'data: {"jsonrpc":"2.0","id":1,"result":{"step":1}}\n\n'
        "event: message\n"
        'data: {"jsonrpc":"2.0","id":1,"result":{"step":2}}\n\n'
    )
    sse_resp = httpx.Response(
        200,
        content=sse_body.encode("utf-8"),
        headers={"content-type": "text/event-stream"},
    )
    assert _parse_json_or_sse(sse_resp)["result"] == {"step": 2}


def test_load_mcp_config_errors_on_empty_or_all_disabled(tmp_path: Path):
    empty_cfg = tmp_path / "empty.json"
    empty_cfg.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="No MCP servers found"):
        asyncio.run(load_mcp_config(str(empty_cfg)))

    disabled_cfg = tmp_path / "disabled.json"
    disabled_cfg.write_text('{"mcpServers": {"a": {"command": "echo", "disabled": true}}}', encoding="utf-8")
    with pytest.raises(ValueError, match="disabled or invalid"):
        asyncio.run(load_mcp_config(str(disabled_cfg)))
