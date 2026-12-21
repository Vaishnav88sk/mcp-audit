from __future__ import annotations

import argparse
import asyncio
import json
import sys

from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from reshapr_mcp_audit import __version__
from reshapr_mcp_audit.auditor import (
    DEFAULT_PRICE_PER_1M_INPUT,
    DEFAULT_TURNS_PER_DAY,
    AuditReport,
    audit_tools,
    fetch_mcp_tools,
    generate_reshapr_suggestions,
)

SEVERITY_STYLE = {
    "CRITICAL": "bold red",
    "HIGH": "bold yellow",
    "MEDIUM": "cyan",
    "OK": "bold green",
}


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


def _render_report(report: AuditReport, top_n: int, suggest_reshapr: bool) -> None:
    console = Console()

    srv_name = report.server_info.get("name", "unknown")
    srv_ver = report.server_info.get("version", "")
    header_text = (
        f"[bold]Endpoint:[/bold] {report.endpoint}\n"
        f"[bold]Server:[/bold] {srv_name} {srv_ver}  |  [bold]MCP Protocol:[/bold] {report.protocol_version}\n"
        f"[bold]Catalog Total:[/bold] {report.total_tools} tools  |  "
        f"{report.total_bytes:,} bytes  |  [bold yellow]{report.total_tokens:,} schema tokens / turn[/bold yellow]\n"
        f"[bold]Est. Monthly Schema Cost:[/bold] [bold red]${report.monthly_cost_usd:,.2f} / mo[/bold red] "
        f"[dim]({report.turns_per_day:,} turns/day @ ${report.price_per_1m:.2f} / 1M input tokens)[/dim]"
    )
    console.print(Panel(header_text, title="reShapr MCP Token Audit", border_style="blue"))

    if report.servers:
        st = Table(title="Per-Server Schema Breakdown", show_lines=False)
        st.add_column("Server", style="bold")
        st.add_column("Tools", justify="right")
        st.add_column("Schema Bytes", justify="right")
        st.add_column("Tokens / Turn", justify="right")
        st.add_column("Est. Cost / Mo", justify="right")
        st.add_column("Status", justify="center")
        st.add_column("Findings")

        for s in report.servers:
            sev_style = SEVERITY_STYLE.get(s.severity, "")
            st.add_row(
                s.name,
                f"{s.tool_count:,}",
                f"{s.schema_bytes:,}",
                f"{s.schema_tokens:,}",
                f"${s.monthly_cost_usd:,.2f}",
                f"[{sev_style}]{s.severity}[/{sev_style}]",
                ", ".join(s.findings) or "-",
            )
        console.print(st)

    if report.tools:
        tt = Table(title=f"Top {min(top_n, len(report.tools))} Largest Tool Schemas", show_lines=False)
        tt.add_column("Tool", style="bold")
        tt.add_column("Params", justify="right")
        tt.add_column("Bytes", justify="right")
        tt.add_column("Tokens", justify="right")
        tt.add_column("Flags")

        for t in report.tools[:top_n]:
            flag_str = ", ".join(t.findings) or "-"
            tt.add_row(
                t.name,
                str(t.param_count),
                f"{t.schema_bytes:,}",
                f"{t.schema_tokens:,}",
                f"[yellow]{flag_str}[/yellow]" if t.findings else "-",
            )
        console.print(tt)

    if suggest_reshapr:
        snippets = generate_reshapr_suggestions(report)
        if not snippets:
            console.print("[bold green]No bloated catalogs or schemas detected![/bold green]")
        else:
            console.print("\n[bold cyan]Suggested reShapr Context-Control Fixes:[/bold cyan]")
            for snip in snippets:
                lang = "yaml" if "apiVersion:" in snip else "bash"
                console.print(Panel(Syntax(snip, lang, theme="monokai", word_wrap=True), border_style="cyan"))
    elif any(s.severity in ("CRITICAL", "HIGH") for s in report.servers):
        console.print(
            "[dim]Tip: re-run with [bold]--suggest-reshapr[/bold] to generate starter "
            "reShapr CustomTools & OutputFilters YAML to cut schema/response tokens by 90%+.[/dim]"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="reshapr-mcp-audit",
        description="Audit any MCP gateway (LiteLLM, Agentgateway, reShapr, etc.) for schema token bloat and cost.",
    )
    p.add_argument("url", help="Streamable HTTP MCP endpoint URL (e.g. http://localhost:4000/mcp)")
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
        help=f"Input token price in USD per 1M tokens (default: {DEFAULT_PRICE_PER_1M_INPUT})",
    )
    p.add_argument(
        "--max-tokens",
        type=int,
        default=None,
        help="CI gate: exit with status 1 if total schema tokens exceed this budget",
    )
    p.add_argument(
        "--suggest-reshapr",
        action="store_true",
        help="Print tailored reShapr CLI / CustomTools / OutputFilters YAML to fix bloated servers",
    )
    p.add_argument("--json", action="store_true", dest="as_json", help="Output machine-readable JSON")
    p.add_argument("--timeout", type=float, default=30.0, help="HTTP request timeout in seconds (default: 30)")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    try:
        headers = _build_headers(args)
        proto, srv_info, raw_tools = asyncio.run(fetch_mcp_tools(args.url, headers, timeout=args.timeout))
        report = audit_tools(
            endpoint=args.url,
            protocol_version=proto,
            server_info=srv_info,
            raw_tools=raw_tools,
            turns_per_day=args.turns_per_day,
            price_per_1m=args.price_per_1m,
        )
    except Exception as exc:
        print(f"Error auditing {args.url}: {exc}", file=sys.stderr)
        sys.exit(2)

    if args.as_json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        _render_report(report, top_n=args.top, suggest_reshapr=args.suggest_reshapr)

    if args.max_tokens is not None and report.total_tokens > args.max_tokens:
        if not args.as_json:
            Console(stderr=True).print(
                f"[bold red]FAIL:[/bold red] Total schema tokens ({report.total_tokens:,}) "
                f"exceeded --max-tokens budget ({args.max_tokens:,})."
            )
        sys.exit(1)


if __name__ == "__main__":
    main()
