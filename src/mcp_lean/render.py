from __future__ import annotations

from urllib.parse import quote

from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from mcp_lean.exporter import (
    build_litellm_suggestions,
    build_reshapr_blueprints,
    build_reshapr_plan,
)
from mcp_lean.lints import LintCode
from mcp_lean.models import AuditReport, CompareReport

SEVERITY_STYLE = {
    "CRITICAL": "bold red",
    "HIGH": "bold yellow",
    "MEDIUM": "cyan",
    "OK": "bold green",
}

GRADE_STYLE = {
    "A+": "bold green",
    "A": "bold green",
    "B": "bold cyan",
    "C": "bold yellow",
    "D": "bold orange1",
    "F": "bold red",
}


def _fmt_ctx_pct(pct: float) -> str:
    return f"{pct:.1f}%" if pct >= 1.0 else f"{pct:.2f}%"


def _pillar_bar(val: int, max_val: int, width: int = 10) -> str:
    ratio = (val / max_val) if max_val else 0.0
    filled = max(0, min(width, int(round(ratio * width))))
    bar = "█" * filled + "░" * (width - filled)
    style = "green" if ratio >= 0.8 else ("yellow" if ratio >= 0.55 else "red")
    return f"[{style}]{bar}[/{style}] {val:>2}/{max_val}"


def render_report_rich(
    report: AuditReport,
    top_n: int,
    suggest_reshapr: bool,
    suggest_litellm: bool = False,
) -> None:
    console = Console()
    g_style = GRADE_STYLE.get(report.grade, "bold")
    srv_name = report.server_info.get("name", "unknown")
    srv_ver = report.server_info.get("version", "")

    model_items = [
        f"{m}: [bold]${c:,.0f}/mo[/bold] [dim](${report.cached_model_costs_usd.get(m, c * 0.10):,.0f} cached)[/dim]"
        for m, c in report.model_costs_usd.items()
    ]
    model_rows = [
        "  " + "  |  ".join(model_items[i : i + 2])
        for i in range(0, len(model_items), 2)
    ]
    model_block = "\n".join(model_rows)
    global_line = (
        f"\n[bold yellow]Global Warnings:[/bold yellow] {', '.join(report.global_findings)}"
        if report.global_findings
        else ""
    )
    proj_line = ""
    if report.reshapr_projection:
        p = report.reshapr_projection
        proj_line = (
            f"\n[bold green]Projected with reShapr:[/bold green] ~{p.projected_tokens:,} tokens/turn "
            f"([bold green]-{p.projected_reduction_pct:.0f}%[/bold green] | "
            f"Est. Grade [bold green]{p.projected_grade}[/bold green] | "
            f"Save ~${p.projected_monthly_savings_usd:,.0f}/mo)"
        )
    elif report.total_tools > 0:
        has_unbounded = any(LintCode.UNBOUNDED_LIST.value in t.findings for t in report.tools)
        has_missing_ann = any(LintCode.MISSING_ANNOTATIONS.value in t.findings for t in report.tools)
        has_unprotected_dest = any(LintCode.UNPROTECTED_DESTRUCTIVE.value in t.findings for t in report.tools)
        if report.grade == "A+" and not any(t.findings for t in report.tools):
            proj_line = (
                "\n[bold green]Already lean (A+)![/bold green] "
                "Production-ready schema hygiene, safety hints, and token budget."
            )
        elif has_unbounded or has_missing_ann or has_unprotected_dest:
            fixes: list[str] = []
            if has_unbounded:
                fixes.append("TOON output filters for unbounded responses")
            if has_missing_ann or has_unprotected_dest:
                fixes.append("governance & safety guardrails")
            hint = "" if suggest_reshapr else " ([bold]--suggest-reshapr[/bold])"
            proj_line = (
                f"\n[bold cyan]reShapr Tip:[/bold cyan] Input schemas are compact, "
                f"but you can strengthen runtime control with {' + '.join(fixes)}{hint}."
            )
        else:
            proj_line = (
                f"\n[bold green]Lean catalog ({report.grade})![/bold green] "
                "Minor schema polish opportunities flagged below."
            )

    bd = report.score_breakdown
    bars_block = (
        f"  Budget     {_pillar_bar(bd.get('budget', 0), 30)}    "
        f"Catalog    {_pillar_bar(bd.get('catalog', 0), 20)}\n"
        f"  Ergonomics {_pillar_bar(bd.get('ergonomics', 0), 30)}    "
        f"Safety     {_pillar_bar(bd.get('safety', 0), 20)}"
    )

    errors_line = ""
    cfg_errors = report.server_info.get("errors")
    if isinstance(cfg_errors, dict) and cfg_errors:
        err_summary = "; ".join(f"{k} ({v})" for k, v in cfg_errors.items())
        errors_line = f"\n[bold red]Skipped Servers:[/bold red] {err_summary}"

    ctx_label = f"{_fmt_ctx_pct(report.context_window_pct)} of {report.context_window_tokens // 1000}k context"

    header_text = (
        f"[bold]Target:[/bold] {report.endpoint}\n"
        f"[bold]Server:[/bold] {srv_name} {srv_ver}  |  [bold]Protocol:[/bold] {report.protocol_version}\n"
        f"[bold]Health Grade:[/bold] [{g_style}]{report.grade} ({report.score}/100)[/{g_style}]\n"
        f"{bars_block}\n"
        f"[bold]Catalog Total:[/bold] {report.total_tools} tools  |  "
        f"{report.total_bytes:,} bytes  |  [bold yellow]{report.total_tokens:,} schema tokens / turn[/bold yellow] "
        f"[dim]({ctx_label})[/dim]\n"
        f"[bold]Est. Monthly API Cost ({report.turns_per_day:,} turns/day — uncached / 90% cached):[/bold]\n{model_block}"
        f"{proj_line}"
        f"{global_line}"
        f"{errors_line}"
    )
    console.print(Panel(header_text, title="mcp-lean — MCP Health Audit", border_style="blue"))

    if report.servers:
        st = Table(title="Per-Server Schema Breakdown", show_lines=False)
        st.add_column("Server", style="bold", no_wrap=True)
        st.add_column("Tools", justify="right", no_wrap=True)
        st.add_column("Bytes", justify="right", no_wrap=True)
        st.add_column("Tokens/Turn", justify="right", no_wrap=True)
        st.add_column("Est. $/Mo", justify="right", no_wrap=True)
        st.add_column("Status", justify="center", no_wrap=True)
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
        tt.add_column("Params", justify="right", no_wrap=True)
        tt.add_column("Depth", justify="right", no_wrap=True)
        tt.add_column("Max Enum", justify="right", no_wrap=True)
        tt.add_column("Tokens", justify="right", no_wrap=True)
        tt.add_column("Flags")

        for t in report.tools[:top_n]:
            flag_str = ", ".join(t.findings) or "-"
            tt.add_row(
                t.name,
                str(t.param_count),
                str(t.max_depth),
                str(t.max_enum_size) if t.max_enum_size else "-",
                f"{t.schema_tokens:,}",
                f"[yellow]{flag_str}[/yellow]" if t.findings else "-",
            )
        console.print(tt)

    if suggest_litellm:
        litellm_snip = build_litellm_suggestions(report)
        if not litellm_snip:
            console.print("[bold green]No bloated LiteLLM servers detected![/bold green]")
        else:
            console.print("\n[bold cyan]Suggested LiteLLM Config Scoping:[/bold cyan]")
            console.print(
                Panel(
                    Syntax(litellm_snip.rstrip(), "yaml", theme="monokai", word_wrap=True),
                    title="litellm_config.yaml",
                    border_style="cyan",
                )
            )

    if suggest_reshapr:
        plan = build_reshapr_plan(report)
        blueprints = build_reshapr_blueprints(report)
        if not plan:
            console.print("[bold green]No issues detected — this catalog is already lean![/bold green]")
        else:
            plan_lines = [
                f"[bold cyan]• {r.finding}[/bold cyan] → [bold]{r.feature}[/bold]\n"
                f"  {r.detail}\n"
                f"  [green]Est. impact:[/green] {r.impact}"
                for r in plan
            ]
            if report.reshapr_projection:
                p = report.reshapr_projection
                plan_lines.append(
                    f"\n[bold green]Overall projection:[/bold green] "
                    f"{report.total_tokens:,} → ~{p.projected_tokens:,} tokens/turn "
                    f"([bold green]-{p.projected_reduction_pct:.0f}%[/bold green] | "
                    f"Est. Grade [bold green]{p.projected_grade}[/bold green] | "
                    f"Save ~${p.projected_monthly_savings_usd:,.0f}/mo uncached API)"
                )
            plan_lines.append("\n[dim]Explore reShapr (open-source MCP runtime & context control): https://reshapr.io[/dim]")
            console.print(
                Panel(
                    "\n".join(plan_lines),
                    title="How reShapr Can Improve This Server",
                    border_style="cyan",
                )
            )
            for fname, content in blueprints.items():
                console.print(
                    Panel(
                        Syntax(content.rstrip(), "yaml", theme="monokai", word_wrap=True),
                        title=fname,
                        border_style="dim cyan",
                    )
                )
    elif not suggest_litellm and report.score < 90:
        console.print(
            "[dim]Tip: run with [bold]--suggest-reshapr[/bold] to see a tailored improvement plan "
            "and estimated savings with reShapr (https://reshapr.io).[/dim]"
        )


def render_compare_rich(cmp: CompareReport) -> None:
    console = Console()
    b, a = cmp.before, cmp.after
    gb_style = GRADE_STYLE.get(b.grade, "bold")
    ga_style = GRADE_STYLE.get(a.grade, "bold")

    t = Table(title="Before vs. After MCP Schema Comparison", show_lines=False)
    t.add_column("Metric", style="bold", no_wrap=True)
    t.add_column("Before", justify="right", no_wrap=True)
    t.add_column("After", justify="right", no_wrap=True)
    t.add_column("Change", justify="right", no_wrap=True)

    t.add_row(
        "Health Grade",
        f"[{gb_style}]{b.grade} ({b.score}/100)[/{gb_style}]",
        f"[{ga_style}]{a.grade} ({a.score}/100)[/{ga_style}]",
        f"{a.score - b.score:+d} pts",
    )
    t.add_row("Tools Exposed", f"{b.total_tools:,}", f"{a.total_tools:,}", f"{cmp.tool_delta:+,}")
    t.add_row("Schema Bytes", f"{b.total_bytes:,}", f"{a.total_bytes:,}", f"{cmp.byte_delta:+,}")
    pct_str = f"-{cmp.token_reduction_pct:.1f}%" if cmp.token_reduction_pct >= 0 else f"+{abs(cmp.token_reduction_pct):.1f}%"
    t.add_row(
        "Schema Tokens / Turn",
        f"{b.total_tokens:,}",
        f"{a.total_tokens:,}",
        f"[bold green]{pct_str}[/bold green]" if cmp.token_delta <= 0 else f"[bold red]{pct_str}[/bold red]",
    )
    for model, saved in cmp.model_savings_usd.items():
        t.add_row(
            f"Est. {model} / Mo",
            f"${b.model_costs_usd[model]:,.2f}",
            f"${a.model_costs_usd[model]:,.2f}",
            f"[bold green]Saved ${saved:,.2f}[/bold green]" if saved >= 0 else f"[bold red]+${abs(saved):,.2f}[/bold red]",
        )

    console.print(Panel(f"[bold]Before:[/bold] {b.endpoint}\n[bold]After:[/bold]  {a.endpoint}", title="MCP Compare", border_style="green"))
    console.print(t)


def render_report_markdown(report: AuditReport, top_n: int) -> str:
    bd = report.score_breakdown
    ctx_pct = _fmt_ctx_pct(report.context_window_pct)
    ctx_k = report.context_window_tokens // 1000
    cost_parts = [
        f"{m}: **${c:,.2f}/mo** (${report.cached_model_costs_usd.get(m, c * 0.10):,.2f} cached)"
        for m, c in report.model_costs_usd.items()
    ]
    lines: list[str] = [
        f"## mcp-lean — MCP Health Audit — Grade **{report.grade}** ({report.score}/100)",
        "",
        f"- **Target:** `{report.endpoint}`",
        f"- **Score Breakdown:** Budget `{bd.get('budget', 0)}/30` | Catalog `{bd.get('catalog', 0)}/20` | Ergonomics `{bd.get('ergonomics', 0)}/30` | Safety `{bd.get('safety', 0)}/20`",
        f"- **Protocol:** `{report.protocol_version}` | **Tools:** `{report.total_tools}` | **Schema Tokens / Turn:** `{report.total_tokens:,}` ({report.total_bytes:,} bytes, **`{ctx_pct}` of {ctx_k}k context**)",
        f"- **Est. Monthly API Cost ({report.turns_per_day:,} turns/day — uncached / 90% cached):** "
        + " | ".join(cost_parts),
    ]
    if report.global_findings:
        lines.append(f"- **Warnings:** `{', '.join(report.global_findings)}`")
    if report.reshapr_projection:
        p = report.reshapr_projection
        lines.append(
            f"- **Projected with reShapr:** `~{p.projected_tokens:,}` tokens/turn "
            f"(**-{p.projected_reduction_pct:.0f}%**, Est. Grade **{p.projected_grade}**, "
            f"save **~${p.projected_monthly_savings_usd:,.2f}/mo**) — run `mcp-lean --suggest-reshapr`"
        )
    elif report.grade == "A+" and report.total_tools > 0 and not any(t.findings for t in report.tools):
        lines.append("- **Status:** Already lean (**A+**) — production-ready schema hygiene and safety controls.")
    elif report.total_tools > 0 and (
        any(LintCode.UNBOUNDED_LIST.value in t.findings for t in report.tools)
        or any(LintCode.MISSING_ANNOTATIONS.value in t.findings for t in report.tools)
        or any(LintCode.UNPROTECTED_DESTRUCTIVE.value in t.findings for t in report.tools)
    ):
        lines.append(
            "- **reShapr Tip:** Input schemas are compact, but unbounded responses or missing safety controls remain — "
            "run `mcp-lean --suggest-reshapr` to see how [reShapr](https://reshapr.io) adds TOON output filters & guardrails."
        )
    cfg_errors = report.server_info.get("errors")
    if isinstance(cfg_errors, dict) and cfg_errors:
        lines.append("- **Skipped Servers:** " + "; ".join(f"`{k}` ({v})" for k, v in cfg_errors.items()))

    lines.extend(
        [
            "",
            "### Per-Server Breakdown",
            "",
            "| Server | Tools | Bytes | Tokens / Turn | Est. $/Mo | Status | Findings |",
            "|---|---:|---:|---:|---:|:---:|---|",
        ]
    )
    for s in report.servers:
        lines.append(
            f"| `{s.name}` | {s.tool_count:,} | {s.schema_bytes:,} | {s.schema_tokens:,} | "
            f"${s.monthly_cost_usd:,.2f} | **{s.severity}** | {', '.join(s.findings) or '-'} |"
        )

    if report.tools:
        lines.extend(
            [
                "",
                f"### Top {min(top_n, len(report.tools))} Largest Tool Schemas",
                "",
                "| Tool | Params | Depth | Max Enum | Tokens | Flags |",
                "|---|---:|---:|---:|---:|---|",
            ]
        )
        for t in report.tools[:top_n]:
            lines.append(
                f"| `{t.name}` | {t.param_count} | {t.max_depth} | "
                f"{t.max_enum_size or '-'} | {t.schema_tokens:,} | {', '.join(t.findings) or '-'} |"
            )

    return "\n".join(lines)


def render_compare_markdown(cmp: CompareReport) -> str:
    b, a = cmp.before, cmp.after
    pct = f"-{cmp.token_reduction_pct:.1f}%" if cmp.token_reduction_pct >= 0 else f"+{abs(cmp.token_reduction_pct):.1f}%"
    lines = [
        "## MCP Before vs. After Comparison",
        "",
        f"- **Before:** `{b.endpoint}`",
        f"- **After:** `{a.endpoint}`",
        "",
        "| Metric | Before | After | Change |",
        "|---|---:|---:|---:|",
        f"| Health Grade | **{b.grade}** ({b.score}/100) | **{a.grade}** ({a.score}/100) | {a.score - b.score:+d} pts |",
        f"| Tools Exposed | {b.total_tools:,} | {a.total_tools:,} | {cmp.tool_delta:+,} |",
        f"| Schema Bytes | {b.total_bytes:,} | {a.total_bytes:,} | {cmp.byte_delta:+,} |",
        f"| Schema Tokens / Turn | {b.total_tokens:,} | {a.total_tokens:,} | **{pct}** |",
    ]
    for model, saved in cmp.model_savings_usd.items():
        change = f"**Saved ${saved:,.2f}**" if saved >= 0 else f"+${abs(saved):,.2f}"
        lines.append(
            f"| Est. {model} / Mo | ${b.model_costs_usd[model]:,.2f} | ${a.model_costs_usd[model]:,.2f} | {change} |"
        )
    return "\n".join(lines)


BADGE_COLOR = {
    "A+": "brightgreen",
    "A": "green",
    "B": "yellowgreen",
    "C": "yellow",
    "D": "orange",
    "F": "red",
}


def render_badge_markdown(report: AuditReport) -> str:
    """Render a shareable Shields.io Markdown badge for READMEs and PRs."""
    color = BADGE_COLOR.get(report.grade, "lightgrey")
    tok_label = f"{report.total_tokens / 1000:.1f}k" if report.total_tokens >= 1000 else str(report.total_tokens)
    message = quote(f"{report.grade} ({tok_label} tokens)", safe="")
    url = f"https://img.shields.io/badge/MCP%20Health-{message}-{color}"
    return f"![MCP Health]({url})"
