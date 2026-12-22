from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest
import yaml

from mcp_audit.auditor import (
    audit_tools,
    compare_reports,
    load_openapi_spec,
)
from mcp_audit.cli import main as cli_main
from mcp_audit.exporter import build_reshapr_blueprints, build_reshapr_plan
from mcp_audit.render import render_badge_markdown, render_compare_markdown, render_report_markdown


def _slim_tool(name: str = "get_weather") -> dict:
    return {
        "name": name,
        "description": "Get current weather for coordinates.",
        "annotations": {"readOnlyHint": True},
        "inputSchema": {
            "type": "object",
            "properties": {
                "latitude": {"type": "string", "description": "Latitude in decimal degrees."},
                "longitude": {"type": "string", "description": "Longitude in decimal degrees."},
            },
            "required": ["latitude", "longitude"],
        },
    }


def _bloated_tool(name: str = "weather_raw-get_v1_forecast") -> dict:
    return {
        "name": name,
        "description": "A" * 350,
        "inputSchema": {
            "type": "object",
            "properties": {
                f"param_{i}": {"type": "string"} for i in range(15)
            }
            | {
                "hourly": {
                    "type": "array",
                    "items": {"type": "string", "enum": [f"metric_{i}" for i in range(25)]},
                },
                "deep": {
                    "type": "object",
                    "properties": {
                        "lvl2": {
                            "type": "object",
                            "properties": {
                                "lvl3": {
                                    "type": "object",
                                    "properties": {"lvl4": {"type": "string"}},
                                }
                            },
                        }
                    },
                },
            },
            "required": ["param_0", "param_1"],
        },
    }


def test_slim_tool_gets_high_grade():
    rep = audit_tools("http://localhost:7777/mcp", "2026-07-28", {"name": "clean"}, [_slim_tool()])
    assert rep.grade == "A+"
    assert rep.score == 100
    assert rep.score_breakdown == {"budget": 30, "catalog": 20, "ergonomics": 30, "safety": 20}
    assert rep.reshapr_projection is None
    assert rep.total_tools == 1
    assert rep.tools[0].findings == []
    assert rep.context_window_tokens == 200_000
    assert rep.context_window_pct == pytest.approx((rep.total_tokens / 200_000) * 100.0)
    assert rep.cached_monthly_cost_usd == pytest.approx(rep.monthly_cost_usd * 0.10)
    assert "GPT-6.3 Astra" in rep.model_costs_usd
    assert "Claude Fable 5.2" in rep.model_costs_usd
    assert "Claude Opus 5.5" in rep.model_costs_usd
    assert "Gemini 4 Neon" in rep.model_costs_usd
    assert "Grok 4.7" in rep.model_costs_usd
    assert "DeepSeek V4 Pro" in rep.model_costs_usd
    for model, cost in rep.model_costs_usd.items():
        assert rep.cached_model_costs_usd[model] == pytest.approx(cost * 0.10)
    d = rep.to_dict()
    assert d["context_window_tokens"] == 200_000
    assert "context_window_pct" in d
    assert d["estimated_cached_monthly_cost_usd"] == round(rep.cached_monthly_cost_usd, 2)
    assert set(d["cached_model_costs_usd"].keys()) == set(d["model_costs_usd"].keys())


def test_empty_catalog_and_strict_4_pillar_lints():
    empty = audit_tools("http://localhost:7777/mcp", "2026-07-28", {"name": "empty"}, [])
    assert empty.grade == "F"
    assert empty.score == 0
    assert "EMPTY_CATALOG" in empty.global_findings

    # Real-world style tool with schema noise, coercive prompt, missing param doc, unbounded search
    messy_small = audit_tools(
        "http://localhost:7777/mcp",
        "2026-07-28",
        {"name": "docs"},
        [
            {
                "name": "search_docs",
                "description": "ALWAYS use this tool.\n\n\t\tSearch docs.",
                "inputSchema": {
                    "$schema": "https://json-schema.org/draft/2020-12/schema",
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                },
            }
        ],
    )
    findings = set(messy_small.tools[0].findings)
    assert {"MISSING_PARAM_DESC", "SCHEMA_NOISE", "COERCIVE_DESC", "MISSING_ANNOTATIONS", "UNBOUNDED_LIST"} <= findings
    assert messy_small.grade in ("A", "B")
    assert messy_small.score < 90
    assert messy_small.reshapr_projection is None


def test_ergonomics_lints_detected():
    tools = [
        _bloated_tool("srv_a-forecast"),
        {"name": "srv_b-forecast", "description": "", "inputSchema": {"type": "object", "properties": {}}},
    ]
    rep = audit_tools("http://localhost:4000/mcp", "2026-07-28", {"name": "litellm-mcp-server"}, tools)
    assert "AMBIGUOUS_NAMES" in rep.global_findings
    top = rep.tools[0]
    assert "BLOAT_SCHEMA" in top.findings
    assert "HUGE_ENUM" in top.findings
    assert "DEEP_NESTING" in top.findings
    assert "LONG_DESC" in top.findings
    assert "AMBIGUOUS_NAME" in top.findings
    assert top.max_enum_size == 25
    assert top.max_depth >= 4

    second = rep.tools[1]
    assert "MISSING_DESC" in second.findings


def test_catalog_bloat_and_low_grade():
    tools = [_slim_tool(f"github_raw-op_{i}") for i in range(60)]
    rep = audit_tools("http://localhost:4000/mcp", "2026-07-28", {"name": "litellm-mcp-server"}, tools)
    assert rep.servers[0].severity == "CRITICAL"
    assert "BLOAT_CATALOG" in rep.servers[0].findings
    assert rep.grade in ("D", "F")


def test_compare_reports():
    before = audit_tools("before", "2026-07-28", {"name": "before"}, [_bloated_tool("get_v1_forecast")])
    after = audit_tools("after", "2026-07-28", {"name": "after"}, [_slim_tool("get_current_weather")])
    cmp = compare_reports(before, after)
    assert cmp.token_delta < 0
    assert cmp.token_reduction_pct > 50.0
    assert cmp.monthly_savings_usd > 0
    assert cmp.cached_monthly_savings_usd == pytest.approx(cmp.monthly_savings_usd * 0.10)
    assert "cached_monthly_savings_usd" in cmp.to_dict()
    assert "cached_model_savings_usd" in cmp.to_dict()
    md = render_compare_markdown(cmp)
    assert "Before vs. After" in md
    assert "Saved $" in md


def test_offline_openapi_loader(tmp_path: Path):
    spec = {
        "openapi": "3.0.3",
        "info": {"title": "Demo API", "version": "1.2"},
        "components": {
            "schemas": {
                "ItemBody": {
                    "type": "object",
                    "required": ["name"],
                    "properties": {"name": {"type": "string"}, "count": {"type": "integer"}},
                }
            }
        },
        "paths": {
            "/items": {
                "post": {
                    "operationId": "createItem",
                    "summary": "Create an item",
                    "parameters": [{"name": "org", "in": "query", "required": True, "schema": {"type": "string"}}],
                    "requestBody": {
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ItemBody"}}}
                    },
                }
            }
        },
    }
    spec_file = tmp_path / "demo.yaml"
    spec_file.write_text(yaml.safe_dump(spec), encoding="utf-8")

    proto, info, tools = asyncio.run(load_openapi_spec(str(spec_file)))
    assert "openapi-3.0.3" in proto
    assert info["name"] == "Demo API"
    assert len(tools) == 1
    assert tools[0]["name"] == "createItem"
    props = tools[0]["inputSchema"]["properties"]
    assert set(props.keys()) == {"org", "name", "count"}


def test_reshapr_plan_and_blueprints():
    rep = audit_tools("http://localhost:4000/mcp", "2026-07-28", {"name": "litellm"}, [_bloated_tool("weather-forecast")])
    plan = build_reshapr_plan(rep)
    assert any(r.feature == "reShapr CustomTools" for r in plan)
    assert any(r.feature == "reShapr MCP Runtime" for r in plan)

    blueprints = build_reshapr_blueprints(rep)
    assert "apply.sh" not in blueprints
    assert "custom-tools.yaml (example)" in blueprints
    assert "output-filters.yaml (example)" in blueprints

    custom_doc = yaml.safe_load(blueprints["custom-tools.yaml (example)"])
    assert custom_doc["apiVersion"] == "reshapr.io/v1alpha1"
    assert custom_doc["kind"] == "CustomTools"

    filter_doc = yaml.safe_load(blueprints["output-filters.yaml (example)"])
    assert filter_doc["kind"] == "ToolsOutputFilters"
    assert filter_doc["filters"]["forecast"]["convertToToon"] is True


def test_cli_offline_spec_markdown_and_ci_gate(tmp_path: Path, capsys):
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "Small API", "version": "1.0"},
        "paths": {
            "/ping": {
                "get": {
                    "operationId": "ping",
                    "summary": "Health ping",
                    "parameters": [
                        {"name": "echo", "in": "query", "description": "Message to echo", "schema": {"type": "string"}}
                    ],
                }
            }
        },
    }
    p = tmp_path / "small.yaml"
    p.write_text(yaml.safe_dump(spec), encoding="utf-8")

    # Pass CI gate + JSON
    cli_main(["--spec", str(p), "--json", "--max-tokens", "500"])
    out = json.loads(capsys.readouterr().out)
    assert out["grade"] in ("A+", "A")

    # Markdown output
    cli_main(["--spec", str(p), "--markdown"])
    md = capsys.readouterr().out
    assert "## mcp-lean — MCP Health Audit" in md
    assert "of 200k context" in md
    assert "cached)" in md

    # Fail CI gate when max-tokens is tiny
    with pytest.raises(SystemExit) as exc:
        cli_main(["--spec", str(p), "--json", "--max-tokens", "5"])
    assert exc.value.code == 1


def test_unbounded_list_overlapping_desc_and_projection(tmp_path: Path):
    tools = [
        {
            "name": "list_orders",
            "description": "Fetch all customer orders from backend.",
            "inputSchema": {"type": "object", "properties": {"status": {"type": "string"}}},
        },
        {
            "name": "search_orders",
            "description": "Fetch all customer orders from backend.",
            "inputSchema": {
                "type": "object",
                "properties": {"status": {"type": "string"}, "limit": {"type": "integer"}},
            },
        },
        {
            "name": "createUsersWithListInput",
            "description": "Create multiple users from an array input.",
            "inputSchema": {"type": "object", "properties": {"users": {"type": "array"}}},
        },
        _bloated_tool("forecast_raw"),
    ]
    rep = audit_tools("http://localhost:7777/mcp", "2026-07-28", {"name": "shop"}, tools)
    by_name = {t.name: t for t in rep.tools}

    assert "UNBOUNDED_LIST" in by_name["list_orders"].findings
    assert "UNBOUNDED_LIST" not in by_name["search_orders"].findings
    assert "UNBOUNDED_LIST" not in by_name["createUsersWithListInput"].findings
    assert "OVERLAPPING_DESCRIPTIONS" in rep.global_findings
    assert "OVERLAPPING_DESC" in by_name["list_orders"].findings
    assert "OVERLAPPING_DESC" in by_name["search_orders"].findings

    assert rep.reshapr_projection is not None
    assert rep.reshapr_projection.projected_reduction_pct >= 50.0
    assert "reshapr_projection" in rep.to_dict()

    md = render_report_markdown(rep, top_n=5)
    assert "Projected with reShapr" in md

    badge = render_badge_markdown(rep)
    assert badge.startswith("![MCP Health](https://img.shields.io/badge/MCP%20Health-")

    # Unbounded list tool alone gets TOON output filter plan + blueprint (no apply.sh)
    unbounded_only = audit_tools("http://localhost:7777/mcp", "2026-07-28", {"name": "shop"}, [tools[0]])
    plan = build_reshapr_plan(unbounded_only)
    assert any(r.finding == "UNBOUNDED_LIST" for r in plan)
    blueprints = build_reshapr_blueprints(unbounded_only)
    assert set(blueprints.keys()) == {"output-filters.yaml (example)"}


def test_stdio_and_mcp_config_audit(tmp_path: Path, capsys):
    mock_server = tmp_path / "mock_mcp.py"
    mock_server.write_text(
        """
import json, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    method = msg.get("method")
    req_id = msg.get("id")
    if method == "initialize":
        print("non-json startup banner", flush=True)
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-11-25",
                "serverInfo": {"name": "mock-stdio", "version": "0.1"},
            },
        }
        print(json.dumps(resp), flush=True)
    elif method == "tools/list":
        cursor = (msg.get("params") or {}).get("cursor")
        if not cursor:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [{
                        "name": "list_files",
                        "description": "List files in directory.",
                        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
                    }],
                    "nextCursor": "page2",
                },
            }
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [{
                        "name": "read_file",
                        "description": "Read a single file.",
                        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}},
                    }],
                },
            }
        print(json.dumps(resp), flush=True)
""",
        encoding="utf-8",
    )

    # 1. Direct --stdio CLI test
    cli_main(["--stdio", f"{sys.executable} {mock_server}", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert "(stdio)" in out["protocol_version"]
    assert out["total_tools"] == 2
    assert {t["name"] for t in out["tools"]} == {"list_files", "read_file"}

    # 2. --config mcp.json test (with one active + one disabled server)
    cfg = {
        "mcpServers": {
            "localfs": {"command": sys.executable, "args": [str(mock_server)]},
            "ignored": {"command": "does-not-exist", "disabled": True},
        }
    }
    cfg_path = tmp_path / "mcp.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

    cli_main(["--config", str(cfg_path), "--json"])
    cfg_out = json.loads(capsys.readouterr().out)
    assert cfg_out["protocol_version"] == "mcp-config"
    assert cfg_out["total_tools"] == 2
    assert cfg_out["servers"][0]["name"] == "localfs"

    # 3. --badge CLI output
    cli_main(["--config", str(cfg_path), "--badge"])
    badge_out = capsys.readouterr().out.strip()
    assert badge_out.startswith("![MCP Health](https://img.shields.io/badge/MCP%20Health-")


def test_html_report_and_compare_html(tmp_path: Path, capsys):
    spec_a = {
        "openapi": "3.0.0",
        "info": {"title": "Demo <XSS>", "version": "1.0"},
        "paths": {
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "summary": "List all items",
                    "parameters": [{"name": "tag", "in": "query", "schema": {"type": "string"}}],
                }
            }
        },
    }
    spec_b = {
        "openapi": "3.0.0",
        "info": {"title": "Demo Slim", "version": "1.0"},
        "paths": {
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "summary": "List items with pagination",
                    "parameters": [
                        {"name": "limit", "in": "query", "description": "Max items", "schema": {"type": "integer"}}
                    ],
                }
            }
        },
    }
    p_a = tmp_path / "a.yaml"
    p_b = tmp_path / "b.yaml"
    p_a.write_text(yaml.safe_dump(spec_a), encoding="utf-8")
    p_b.write_text(yaml.safe_dump(spec_b), encoding="utf-8")

    out_html = tmp_path / "report.html"
    cli_main(["--spec", str(p_a), "--html", str(out_html)])
    capsys.readouterr()
    html_text = out_html.read_text(encoding="utf-8")
    assert "<svg" in html_text
    assert "4-Pillar Score Breakdown" in html_text
    assert "of 200k context" in html_text
    assert "90% cached:" in html_text
    assert "How <a href=\"https://reshapr.io\"" in html_text
    assert "Demo &lt;XSS&gt;" in html_text
    assert "<XSS>" not in html_text

    cmp_html = tmp_path / "compare.html"
    cli_main(["--compare", str(p_a), str(p_b), "--html", str(cmp_html)])
    capsys.readouterr()
    cmp_text = cmp_html.read_text(encoding="utf-8")
    assert "MCP Before vs. After Comparison" in cmp_text
    assert "<svg" in cmp_text


def test_graphql_and_proto_spec_audit(tmp_path: Path, capsys):
    gql_file = tmp_path / "shop.graphql"
    gql_file.write_text(
        '''
        enum OrderStatus { PENDING PAID SHIPPED }

        input OrderFilter {
          "Filter by status"
          status: OrderStatus
          minTotal: Float
        }

        type Query {
          """List customer orders."""
          listOrders(filter: OrderFilter, limit: Int = 20): [String!]!
          "Fetch a single order by ID."
          getOrder(id: ID!): String
        }

        type Mutation {
          "Create a new order."
          createOrder(customerId: ID!, items: [String!]!): String!
        }
        ''',
        encoding="utf-8",
    )

    cli_main(["--spec", str(gql_file), "--json"])
    gql_out = json.loads(capsys.readouterr().out)
    assert gql_out["protocol_version"] == "graphql-sdl (offline)"
    assert gql_out["total_tools"] == 3
    by_name = {t["name"]: t for t in gql_out["tools"]}
    assert set(by_name.keys()) == {"listOrders", "getOrder", "createOrder"}
    assert "UNBOUNDED_LIST" not in by_name["listOrders"]["findings"]
    assert by_name["listOrders"]["max_enum_size"] == 3
    assert by_name["createOrder"]["required_params"] == ["customerId", "items"]

    proto_file = tmp_path / "inventory.proto"
    proto_file.write_text(
        '''
        syntax = "proto3";
        package acme.inventory.v1;

        enum Warehouse {
          WAREHOUSE_UNSPECIFIED = 0;
          US_EAST = 1;
          EU_WEST = 2;
        }

        message ListItemsRequest {
          // Warehouse to filter by
          Warehouse warehouse = 1;
          repeated string tags = 2;
        }

        message GetItemRequest {
          // Item SKU identifier
          string sku = 1;
        }

        message ItemResponse {
          string id = 1;
        }

        service InventoryService {
          // List all inventory items
          rpc ListItems(ListItemsRequest) returns (ItemResponse);
          // Get one inventory item
          rpc GetItem(GetItemRequest) returns (ItemResponse);
        }
        ''',
        encoding="utf-8",
    )

    cli_main(["--spec", str(proto_file), "--json"])
    proto_out = json.loads(capsys.readouterr().out)
    assert proto_out["protocol_version"] == "grpc-proto3 (offline)"
    assert proto_out["server_info"]["name"] == "acme.inventory.v1"
    assert proto_out["total_tools"] == 2
    p_by_name = {t["name"]: t for t in proto_out["tools"]}
    assert set(p_by_name.keys()) == {"ListItems", "GetItem"}
    assert p_by_name["ListItems"]["max_enum_size"] == 3
    assert "UNBOUNDED_LIST" in p_by_name["ListItems"]["findings"]
    assert p_by_name["GetItem"]["description"] == "Get one inventory item"


def test_mcp_architecture_standard_lints_and_real_world_precision():
    # 1. Client-side outputSchema must NOT inflate LLM input prompt token billing
    base_tool = _slim_tool("get_status")
    with_out_schema = {
        **base_tool,
        "outputSchema": {
            "type": "object",
            "properties": {f"field_{i}": {"type": "string", "description": "Client validation field"} for i in range(12)},
        },
    }
    rep_base = audit_tools("http://localhost/mcp", "2026-07-28", {"name": "s"}, [base_tool])
    rep_out = audit_tools("http://localhost/mcp", "2026-07-28", {"name": "s"}, [with_out_schema])
    assert rep_out.total_bytes == rep_base.total_bytes
    assert rep_out.total_tokens == rep_base.total_tokens

    # 2. UUID_HEAVY_INPUT, ACTION_MULTIPLEXER, UNPROTECTED_DESTRUCTIVE (and zero-false-positive safe cases)
    tools = [
        # UUID-heavy: 3+ opaque *_id params
        {
            "name": "update_issue",
            "description": "Update an issue state.",
            "annotations": {"destructiveHint": False},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_id": {"type": "string", "description": "Workspace ID."},
                    "project_id": {"type": "string", "description": "Project ID."},
                    "state_id": {"type": "string", "description": "State ID."},
                    "issue_id": {"type": "string", "description": "Issue ID."},
                },
            },
        },
        # UUID-heavy: 2+ explicit format: uuid params
        {
            "name": "assign_task",
            "description": "Assign task to user.",
            "annotations": {"destructiveHint": False},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_ref": {"type": "string", "format": "uuid", "description": "Task ref."},
                    "assignee_ref": {"type": "string", "format": "uuid", "description": "Assignee ref."},
                },
            },
        },
        # Safe: single UUID lookup (e.g. payment/trace ID with no human slug)
        {
            "name": "get_payment",
            "description": "Fetch payment by UUID.",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "payment_id": {"type": "string", "format": "uuid", "description": "Payment UUID."},
                },
            },
        },
        # Safe: human-readable key accepted alongside UUID
        {
            "name": "get_task",
            "description": "Fetch task by key or UUID.",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_uuid": {"type": "string", "description": "Task UUID or human slug/key like PROJ-42."},
                    "org_uuid": {"type": "string", "description": "Org UUID or human slug."},
                },
            },
        },
        # Polymorphic action multiplexer
        {
            "name": "manage_records",
            "description": "Dispatch record actions.",
            "annotations": {"destructiveHint": False},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "get", "create", "update", "delete"],
                        "description": "Action to perform.",
                    },
                    "title": {"type": "string", "description": "Title."},
                    "status": {"type": "string", "description": "Status."},
                    "limit": {"type": "integer", "description": "Max items."},
                    "payload": {"type": "object", "description": "Body."},
                },
            },
        },
        # Safe: search tool with 4 search modes (NOT an action multiplexer)
        {
            "name": "search_code",
            "description": "Search repository code.",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Query string."},
                    "mode": {
                        "type": "string",
                        "enum": ["regex", "literal", "fuzzy", "semantic"],
                        "description": "Search mode.",
                    },
                    "path": {"type": "string", "description": "Directory filter."},
                    "limit": {"type": "integer", "description": "Max matches."},
                    "case_sensitive": {"type": "boolean", "description": "Match case."},
                },
            },
        },
        # Unprotected irreversible destructive tool
        {
            "name": "delete_project",
            "description": "Permanently delete a project.",
            "annotations": {"destructiveHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {"project_slug": {"type": "string", "description": "Project slug."}},
            },
        },
        # Safe: reversible remove_* operation (e.g. remove label/tag)
        {
            "name": "remove_label",
            "description": "Remove a label from an issue.",
            "annotations": {"idempotentHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {"label": {"type": "string", "description": "Label name."}},
            },
        },
        # Protected destructive tool (confirm param)
        {
            "name": "purge_logs",
            "description": "Purge audit logs.",
            "annotations": {"destructiveHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "description": "Log scope."},
                    "confirm": {"type": "boolean", "description": "Must be true to execute."},
                },
            },
        },
        # Protected 2-stage handshake (request_* + delete_*)
        {
            "name": "request_delete_workspace",
            "description": "Prepare workspace deletion preview.",
            "annotations": {"readOnlyHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {"slug": {"type": "string", "description": "Workspace slug."}},
            },
        },
        {
            "name": "delete_workspace",
            "description": "Execute workspace deletion.",
            "annotations": {"destructiveHint": True},
            "inputSchema": {
                "type": "object",
                "properties": {"slug": {"type": "string", "description": "Workspace slug."}},
            },
        },
    ]

    rep = audit_tools("http://localhost/mcp", "2026-07-28", {"name": "mixed"}, tools)
    by_name = {t.name: t for t in rep.tools}

    assert "UUID_HEAVY_INPUT" in by_name["update_issue"].findings
    assert "UUID_HEAVY_INPUT" in by_name["assign_task"].findings
    assert "UUID_HEAVY_INPUT" not in by_name["get_payment"].findings
    assert "UUID_HEAVY_INPUT" not in by_name["get_task"].findings

    assert "ACTION_MULTIPLEXER" in by_name["manage_records"].findings
    assert "ACTION_MULTIPLEXER" not in by_name["search_code"].findings

    assert "UNPROTECTED_DESTRUCTIVE" in by_name["delete_project"].findings
    assert "UNPROTECTED_DESTRUCTIVE" not in by_name["remove_label"].findings
    assert "UNPROTECTED_DESTRUCTIVE" not in by_name["purge_logs"].findings
    assert "UNPROTECTED_DESTRUCTIVE" not in by_name["request_delete_workspace"].findings
    assert "UNPROTECTED_DESTRUCTIVE" not in by_name["delete_workspace"].findings

    plan = build_reshapr_plan(rep)
    findings_in_plan = {r.finding for r in plan}
    assert "UUID_HEAVY_INPUT" in findings_in_plan
    assert "BLOAT_SCHEMA / COMPLEXITY" in findings_in_plan
    assert "SAFETY & GOVERNANCE" in findings_in_plan


def test_crud_wrapper_detection_and_reshapr_recommendation():
    crud_tools = []
    for res in ("issues", "projects", "labels"):
        for verb in ("list", "get", "create", "update"):
            crud_tools.append(_slim_tool(f"{verb}_{res}"))

    rep = audit_tools("http://localhost/mcp", "2026-07-28", {"name": "rest-wrapper"}, crud_tools)
    assert "CRUD_WRAPPER" in rep.servers[0].findings
    plan = build_reshapr_plan(rep)
    assert any(r.finding == "CRUD_WRAPPER" for r in plan)

    # Non-CRUD intent-driven catalog should NOT trigger CRUD_WRAPPER
    intent_tools = [
        _slim_tool("start_work"),
        _slim_tool("orient_workspace"),
        _slim_tool("search_records"),
        _slim_tool("correlate_alert"),
        _slim_tool("post_update"),
    ]
    rep_clean = audit_tools("http://localhost/mcp", "2026-07-28", {"name": "intent"}, intent_tools)
    assert "CRUD_WRAPPER" not in rep_clean.servers[0].findings


