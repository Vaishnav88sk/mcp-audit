from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from rich.console import Console

from mcp_audit import __version__
from mcp_audit.auditor import (
    DEFAULT_PRICE_PER_1M_INPUT,
    DEFAULT_TURNS_PER_DAY,
    AuditReport,
    audit_tools,
    compare_reports,
    fetch_mcp_tools,
    fetch_mcp_tools_stdio,
    load_mcp_config,
    load_openapi_spec,
)
from mcp_audit.exporter import export_reshapr_artifacts
from mcp_audit.html_report import render_compare_html, render_report_html
from mcp_audit.render import (
    render_badge_markdown,
    render_compare_markdown,
    render_compare_rich,
    render_report_markdown,
    render_report_rich,
)


def _build_headers(args: argparse.Namespace) -> dict[str, str]:
    headers: dict[str, str] = {}
    if args.litellm_key:
        val = args.litellm_key
        headers["x-litellm-api-key"] = val if val.lower().startswith("bearer ") else f"Bearer {val}"
    if args.reshapr_key:
        headers["x-reshapr-key"] = args.reshapr_key
    if args.bearer:
        headers["Authorization"] = f"Bearer {args.bearer}"
    for raw in args.header or []:
        if ":" not in raw:
            raise ValueError(f"Invalid header '{raw}'. Expected 'Name: Value'.")
        k, v = raw.split(":", 1)
        headers[k.strip()] = v.strip()
    return headers


def _is_spec_target(target: str) -> bool:
    lower = target.lower()
    if lower.endswith((".yaml", ".yml", ".json")):
        return True
    if not lower.startswith(("http://", "https://")) and Path(target).exists():
        return True
    return False


async def _audit_target(
    target: str,
    headers: dict[str, str],
    turns_per_day: int,
    price_per_1m: float,
    timeout: float,
    mode: str = "auto",
) -> AuditReport:
    if mode == "stdio" or target.startswith("stdio:"):
        cmd = target[6:].strip() if target.startswith("stdio:") else target
        proto, srv_info, raw_tools = await fetch_mcp_tools_stdio(cmd, timeout=timeout)
        endpoint = f"stdio:{cmd}"
    elif mode == "config":
        proto, srv_info, raw_tools = await load_mcp_config(target, timeout=timeout)
        endpoint = target
    elif mode == "spec" or _is_spec_target(target):
        proto, srv_info, raw_tools = await load_openapi_spec(target, timeout=timeout)
        endpoint = target
    else:
        proto, srv_info, raw_tools = await fetch_mcp_tools(target, headers, timeout=timeout)
        endpoint = target
    return audit_tools(
        endpoint=endpoint,
        protocol_version=proto,
        server_info=srv_info,
        raw_tools=raw_tools,
        turns_per_day=turns_per_day,
        price_per_1m=price_per_1m,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="mcp-lean",
        description="Audit MCP servers (HTTP, stdio, mcp.json) or OpenAPI specs for schema token bloat and cost.",
    )
    p.add_argument("url", nargs="?", help="Streamable HTTP MCP endpoint URL (e.g. http://localhost:4000/mcp)")
    p.add_argument("--spec", help="Audit an OpenAPI YAML/JSON file or URL offline (no running MCP server needed)")
    p.add_argument(
        "--stdio",
        metavar="CMD",
        help="Audit a local stdio MCP server command (e.g. 'npx -y @modelcontextprotocol/server-filesystem /tmp')",
    )
    p.add_argument(
        "--config",
        metavar="PATH",
        help="Audit all MCP servers in a Claude Desktop, Cursor, or VS Code mcp.json config file",
    )
    p.add_argument(
        "--compare",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="Compare two MCP endpoints, OpenAPI specs, or stdio:<cmd> targets side by side",
    )
    p.add_argument("--litellm-key", help="LiteLLM API key (sent as x-litellm-api-key: Bearer <key>)")
    p.add_argument("--reshapr-key", help="reShapr API key (sent as x-reshapr-key: <key>)")
    p.add_argument("--bearer", help="Bearer token (sent as Authorization: Bearer <token>)")
    p.add_argument("-H", "--header", action="append", help="Extra HTTP header 'Name: Value' (repeatable)")
    p.add_argument("--top", type=int, default=10, help="Number of largest tools to display (default: 10)")
    p.add_argument(
        "--turns-per-day",
        type=int,
        default=DEFAULT_TURNS_PER_DAY,
        help=f"Estimated LLM turns/day for monthly cost projection (default: {DEFAULT_TURNS_PER_DAY})",
    )
    p.add_argument(
        "--price-per-1m",
        type=float,
        default=DEFAULT_PRICE_PER_1M_INPUT,
        help=f"Custom input token price in USD per 1M tokens (default: {DEFAULT_PRICE_PER_1M_INPUT})",
    )
    p.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="CI gate: exit with status 1 if total schema tokens exceed this budget",
    )
    p.add_argument(
        "--suggest-litellm",
        action="store_true",
        help="Print a LiteLLM allowed_tools config snippet to scope bloated MCP servers",
    )
    p.add_argument(
        "--suggest-reshapr",
        action="store_true",
        help="Print tailored reShapr CLI / CustomTools / OutputFilters YAML to shrink bloated schemas & responses",
    )
    p.add_argument(
        "--export-reshapr",
        metavar="DIR",
        help="Write generated custom-tools.yaml, output-filters.yaml, and apply.sh into DIR",
    )
    p.add_argument("--markdown", action="store_true", help="Output GitHub-flavored Markdown report (great for PR summaries)")
    p.add_argument("--html", metavar="FILE", help="Write a self-contained offline visual HTML report to FILE")
    p.add_argument("--badge", action="store_true", help="Output a shareable Shields.io Markdown health badge")
    p.add_argument("--json", action="store_true", dest="as_json", help="Output machine-readable JSON")
    p.add_argument("--timeout", type=float, default=30.0, help="HTTP request timeout in seconds (default: 30)")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    if not any((args.compare, args.spec, args.stdio, args.config, args.url)):
        print(
            "Error: provide an MCP URL, --spec <file>, --stdio <cmd>, --config <mcp.json>, or --compare <before> <after>.",
            file=sys.stderr,
        )
        sys.exit(2)

    try:
        headers = _build_headers(args)
        if args.compare:
            before_target, after_target = args.compare
            before_rep, after_rep = asyncio.run(
                _run_compare(before_target, after_target, headers, args)
            )
            cmp = compare_reports(before_rep, after_rep)
            if args.as_json:
                print(json.dumps(cmp.to_dict(), indent=2))
            elif args.markdown:
                print(render_compare_markdown(cmp))
            else:
                render_compare_rich(cmp)

            if args.html:
                html_path = Path(args.html)
                html_path.parent.mkdir(parents=True, exist_ok=True)
                html_path.write_text(render_compare_html(cmp), encoding="utf-8")
                if not args.as_json:
                    print(f"\nSaved HTML comparison report to {html_path}")

            if args.max_tokens is not None and after_rep.total_tokens > args.max_tokens:
                if not args.as_json:
                    Console(stderr=True).print(
                        f"[bold red]FAIL:[/bold red] After-audit schema tokens ({after_rep.total_tokens:,}) "
                        f"exceeded --max-tokens budget ({args.max_tokens:,})."
                    )
                sys.exit(1)
            return

        if args.stdio:
            target, mode = args.stdio, "stdio"
        elif args.config:
            target, mode = args.config, "config"
        elif args.spec:
            target, mode = args.spec, "spec"
        else:
            target, mode = args.url, "auto"

        report = asyncio.run(
            _audit_target(
                target=target,
                headers=headers,
                turns_per_day=args.turns_per_day,
                price_per_1m=args.price_per_1m,
                timeout=args.timeout,
                mode=mode,
            )
        )
    except Exception as exc:
        print(f"Error auditing target: {exc}", file=sys.stderr)
        sys.exit(2)

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
    elif args.badge:
        print(render_badge_markdown(report))
    elif args.markdown:
        print(render_report_markdown(report, top_n=args.top))
    else:
        render_report_rich(
            report,
            top_n=args.top,
            suggest_reshapr=args.suggest_reshapr,
            suggest_litellm=args.suggest_litellm,
        )

    if args.html:
        html_path = Path(args.html)
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(render_report_html(report, top_n=args.top), encoding="utf-8")
        if not args.as_json:
            print(f"\nSaved HTML report to {html_path}")

    if args.export_reshapr:
        written = export_reshapr_artifacts(report, args.export_reshapr)
        if not args.as_json:
            if written:
                print(f"\nExported {len(written)} reShapr files to {args.export_reshapr}:")
                for p in written:
                    print(f"  - {p}")
            else:
                print("\nNo bloated catalogs or schemas detected — nothing to export.")

    if args.max_tokens is not None and report.total_tokens > args.max_tokens:
        if not args.as_json:
            Console(stderr=True).print(
                f"[bold red]FAIL:[/bold red] Total schema tokens ({report.total_tokens:,}) "
                f"exceeded --max-tokens budget ({args.max_tokens:,})."
            )
        sys.exit(1)


async def _run_compare(
    before_target: str,
    after_target: str,
    headers: dict[str, str],
    args: argparse.Namespace,
) -> tuple[AuditReport, AuditReport]:
    before_rep = await _audit_target(
        before_target, headers, args.turns_per_day, args.price_per_1m, args.timeout
    )
    after_rep = await _audit_target(
        after_target, headers, args.turns_per_day, args.price_per_1m, args.timeout
    )
    return before_rep, after_rep


if __name__ == "__main__":
    main()
