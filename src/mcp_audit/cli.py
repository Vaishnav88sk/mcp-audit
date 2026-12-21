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
    load_openapi_spec,
)
from mcp_audit.exporter import export_reshapr_artifacts
from mcp_audit.render import (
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
    force_spec: bool = False,
) -> AuditReport:
    if force_spec or _is_spec_target(target):
        proto, srv_info, raw_tools = await load_openapi_spec(target, timeout=timeout)
    else:
        proto, srv_info, raw_tools = await fetch_mcp_tools(target, headers, timeout=timeout)
    return audit_tools(
        endpoint=target,
        protocol_version=proto,
        server_info=srv_info,
        raw_tools=raw_tools,
        turns_per_day=turns_per_day,
        price_per_1m=price_per_1m,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="mcp-audit",
        description="Audit MCP gateways (LiteLLM, Agentgateway, reShapr) or OpenAPI specs for schema token bloat and cost.",
    )
    p.add_argument("url", nargs="?", help="Streamable HTTP MCP endpoint URL (e.g. http://localhost:4000/mcp)")
    p.add_argument("--spec", help="Audit an OpenAPI YAML/JSON file or URL offline (no running MCP server needed)")
    p.add_argument(
        "--compare",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="Compare two MCP endpoints or OpenAPI specs side by side (Before vs. After)",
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
    p.add_argument("--json", action="store_true", dest="as_json", help="Output machine-readable JSON")
    p.add_argument("--timeout", type=float, default=30.0, help="HTTP request timeout in seconds (default: 30)")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)

    if not args.compare and not args.spec and not args.url:
        print("Error: provide an MCP URL, --spec <file-or-url>, or --compare <before> <after>.", file=sys.stderr)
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

            if args.max_tokens is not None and after_rep.total_tokens > args.max_tokens:
                if not args.as_json:
                    Console(stderr=True).print(
                        f"[bold red]FAIL:[/bold red] After-audit schema tokens ({after_rep.total_tokens:,}) "
                        f"exceeded --max-tokens budget ({args.max_tokens:,})."
                    )
                sys.exit(1)
            return

        target = args.spec or args.url
        report = asyncio.run(
            _audit_target(
                target=target,
                headers=headers,
                turns_per_day=args.turns_per_day,
                price_per_1m=args.price_per_1m,
                timeout=args.timeout,
                force_spec=bool(args.spec),
            )
        )
    except Exception as exc:
        print(f"Error auditing target: {exc}", file=sys.stderr)
        sys.exit(2)

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
    elif args.markdown:
        print(render_report_markdown(report, top_n=args.top))
    else:
        render_report_rich(
            report,
            top_n=args.top,
            suggest_reshapr=args.suggest_reshapr,
            suggest_litellm=args.suggest_litellm,
        )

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
