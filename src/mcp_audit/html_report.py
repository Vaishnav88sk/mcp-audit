from __future__ import annotations

from html import escape
from importlib.resources import files

from mcp_audit.exporter import build_reshapr_plan
from mcp_audit.models import AuditReport, CompareReport

GRADE_COLOR = {
    "A+": "#22c55e",
    "A": "#4ade80",
    "B": "#38bdf8",
    "C": "#facc15",
    "D": "#fb923c",
    "F": "#f87171",
}

SEVERITY_COLOR = {
    "CRITICAL": "#f87171",
    "HIGH": "#facc15",
    "MEDIUM": "#38bdf8",
    "OK": "#4ade80",
}

BASE_CSS = files("mcp_audit.templates").joinpath("report.css").read_text(encoding="utf-8")


def _bar_color(ratio: float) -> str:
    if ratio >= 0.8:
        return "#4ade80"
    if ratio >= 0.55:
        return "#facc15"
    return "#f87171"


def _flags_html(findings: list[str]) -> str:
    if not findings:
        return "-"
    return "".join(f'<span class="flag">{escape(f)}</span>' for f in findings)


def _score_ring_svg(score: int, grade: str) -> str:
    color = GRADE_COLOR.get(grade, "#38bdf8")
    radius = 48
    circ = 2 * 3.14159265 * radius
    dash = circ * max(0, min(100, score)) / 100.0
    return (
        f'<svg class="ring" viewBox="0 0 120 120" aria-label="Grade {escape(grade)} ({score}/100)">'
        f'<circle cx="60" cy="60" r="{radius}" fill="none" stroke="#1e293b" stroke-width="10"/>'
        f'<circle cx="60" cy="60" r="{radius}" fill="none" stroke="{color}" stroke-width="10" '
        f'stroke-linecap="round" stroke-dasharray="{dash:.1f} {circ:.1f}" '
        f'transform="rotate(-90 60 60)"/>'
        f'<text x="60" y="57" text-anchor="middle" fill="{color}" font-size="30" font-weight="700">{escape(grade)}</text>'
        f'<text x="60" y="77" text-anchor="middle" fill="#9ca3af" font-size="13">{score}/100</text>'
        f"</svg>"
    )


def render_report_html(report: AuditReport, top_n: int = 10) -> str:
    """Render a self-contained offline HTML visual audit report."""
    srv_name = str(report.server_info.get("name", "unknown"))
    srv_ver = str(report.server_info.get("version", ""))

    bd = report.score_breakdown
    pillars = [
        ("Budget", bd.get("budget", 0), 30),
        ("Catalog", bd.get("catalog", 0), 20),
        ("Ergonomics", bd.get("ergonomics", 0), 30),
        ("Safety & Output", bd.get("safety", 0), 20),
    ]
    pillar_html = ""
    for label, val, mx in pillars:
        pct = (val / mx * 100.0) if mx else 0.0
        col = _bar_color(val / mx if mx else 0.0)
        pillar_html += (
            f'<div class="bar-row">'
            f'<div class="bar-head"><span>{label}</span><span><strong>{val}</strong> / {mx}</span></div>'
            f'<div class="bar-track"><div class="bar-fill" style="width:{pct:.1f}%;background:{col}"></div></div>'
            f"</div>"
        )

    model_cards = "".join(
        f'<div class="card"><div class="kpi-label">{escape(m)}</div>'
        f'<div class="kpi-val">${c:,.0f}<span style="font-size:13px;color:var(--muted)">/mo uncached</span></div>'
        f'<div class="kpi-sub">90% cached: <strong>${report.cached_model_costs_usd.get(m, c * 0.10):,.0f}/mo</strong></div></div>'
        for m, c in report.model_costs_usd.items()
    )

    plan = build_reshapr_plan(report)
    if report.grade == "A+" and report.total_tools > 0 and not plan:
        banner = (
            '<div class="banner"><strong>Already lean (A+)!</strong> '
            "Production-ready schema hygiene, safety hints, and token budget.</div>"
        )
    elif plan:
        proj_head = ""
        if report.reshapr_projection:
            p = report.reshapr_projection
            proj_head = (
                f'<div style="margin-bottom:10px"><strong>Projected with reShapr:</strong> '
                f'~<strong>{p.projected_tokens:,}</strong> tokens/turn '
                f'(<strong>-{p.projected_reduction_pct:.0f}%</strong> · Est. Grade <strong>{escape(p.projected_grade)}</strong> · '
                f'Save ~<strong>${p.projected_monthly_savings_usd:,.0f}/mo</strong> uncached API)</div>'
            )
        rec_items = "".join(
            f'<li style="margin-bottom:6px"><strong>{escape(r.finding)}</strong> &rarr; '
            f'<strong>{escape(r.feature)}</strong>: {escape(r.detail)} '
            f'<span style="color:#4ade80">({escape(r.impact)})</span></li>'
            for r in plan
        )
        banner = (
            f'<div class="banner">{proj_head}'
            f'<div style="font-weight:600;margin-bottom:6px">How <a href="https://reshapr.io" style="color:#38bdf8">reShapr</a> Can Improve This Server</div>'
            f'<ul style="margin:0;padding-left:18px">{rec_items}</ul></div>'
        )
    else:
        banner = ""

    srv_rows = "".join(
        f"<tr><td><code>{escape(s.name)}</code></td>"
        f'<td class="num">{s.tool_count:,}</td>'
        f'<td class="num">{s.schema_bytes:,}</td>'
        f'<td class="num">{s.schema_tokens:,}</td>'
        f'<td class="num">${s.monthly_cost_usd:,.2f}</td>'
        f'<td><span class="sev" style="color:{SEVERITY_COLOR.get(s.severity, "#e5e7eb")}">{escape(s.severity)}</span></td>'
        f"<td>{_flags_html(s.findings)}</td></tr>"
        for s in report.servers
    )

    tool_rows = "".join(
        f"<tr><td><code>{escape(t.name)}</code></td>"
        f'<td class="num">{t.param_count}</td>'
        f'<td class="num">{t.max_depth}</td>'
        f'<td class="num">{t.max_enum_size or "-"}</td>'
        f'<td class="num">{t.schema_tokens:,}</td>'
        f"<td>{_flags_html(t.findings)}</td></tr>"
        for t in report.tools[:top_n]
    )

    warnings_pills = "".join(
        f'<span class="flag">{escape(w)}</span>' for w in report.global_findings
    )

    ctx_pct = f"{report.context_window_pct:.1f}%" if report.context_window_pct >= 1.0 else f"{report.context_window_pct:.2f}%"
    ctx_k = report.context_window_tokens // 1000

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>mcp-lean Audit — {escape(srv_name)}</title>
<style>{BASE_CSS}</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    {_score_ring_svg(report.score, report.grade)}
    <div class="meta">
      <h1>mcp-lean — MCP Health Audit</h1>
      <div class="sub">{escape(report.endpoint)}</div>
      <div class="pill-row">
        <span class="pill">Server: {escape(srv_name)} {escape(srv_ver)}</span>
        <span class="pill">Protocol: {escape(report.protocol_version)}</span>
        <span class="pill">{report.total_tools:,} tools</span>
        <span class="pill">{report.total_tokens:,} tokens / turn</span>
        <span class="pill">{ctx_pct} of {ctx_k}k context</span>
        <span class="pill">{report.total_bytes:,} bytes</span>
      </div>
      {f'<div style="margin-top:10px">{warnings_pills}</div>' if warnings_pills else ''}
    </div>
  </div>

  {banner}

  <div class="card" style="margin-bottom:20px">
    <h2>4-Pillar Score Breakdown</h2>
    {pillar_html}
  </div>

  <h2 style="font-size:15px;margin:0 0 10px">Estimated Monthly API Input Cost ({report.turns_per_day:,} turns/day — uncached vs. 90% cached)</h2>
  <div class="grid">{model_cards}</div>

  <div class="card" style="margin-bottom:20px;overflow-x:auto">
    <h2>Per-Server Breakdown</h2>
    <table>
      <thead><tr><th>Server</th><th class="num">Tools</th><th class="num">Bytes</th><th class="num">Tokens/Turn</th><th class="num">Est. $/Mo</th><th>Status</th><th>Findings</th></tr></thead>
      <tbody>{srv_rows}</tbody>
    </table>
  </div>

  <div class="card" style="overflow-x:auto">
    <h2>Top {min(top_n, len(report.tools))} Largest Tool Schemas</h2>
    <table>
      <thead><tr><th>Tool</th><th class="num">Params</th><th class="num">Depth</th><th class="num">Max Enum</th><th class="num">Tokens</th><th>Flags</th></tr></thead>
      <tbody>{tool_rows}</tbody>
    </table>
  </div>

  <div class="footer">Generated by <a href="https://pypi.org/project/mcp-lean/">mcp-lean</a> · Optimize bloated MCP catalogs with <a href="https://github.com/reshaprio/reshapr">reShapr</a></div>
</div>
</body>
</html>
"""


def render_compare_html(cmp: CompareReport) -> str:
    """Render a self-contained offline HTML Before vs. After comparison report."""
    b, a = cmp.before, cmp.after
    pct = f"-{cmp.token_reduction_pct:.1f}%" if cmp.token_reduction_pct >= 0 else f"+{abs(cmp.token_reduction_pct):.1f}%"
    pct_color = "#4ade80" if cmp.token_delta <= 0 else "#f87171"

    model_rows = "".join(
        f"<tr><td>{escape(m)} / Mo</td>"
        f'<td class="num">${b.model_costs_usd[m]:,.2f}</td>'
        f'<td class="num">${a.model_costs_usd[m]:,.2f}</td>'
        f'<td class="num" style="color:{"#4ade80" if s >= 0 else "#f87171"};font-weight:700">'
        f'{"Saved $" + f"{s:,.2f}" if s >= 0 else "+$" + f"{abs(s):,.2f}"}</td></tr>'
        for m, s in cmp.model_savings_usd.items()
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>mcp-lean Before vs. After Comparison</title>
<style>{BASE_CSS}</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    {_score_ring_svg(b.score, b.grade)}
    <div style="font-size:28px;color:var(--muted)">&rarr;</div>
    {_score_ring_svg(a.score, a.grade)}
    <div class="meta">
      <h1>MCP Before vs. After Comparison</h1>
      <div class="sub"><strong>Before:</strong> {escape(b.endpoint)}</div>
      <div class="sub"><strong>After:</strong> {escape(a.endpoint)}</div>
      <div class="pill-row">
        <span class="pill" style="color:{pct_color};font-weight:700">Tokens: {pct}</span>
        <span class="pill">Score: {a.score - b.score:+d} pts</span>
        <span class="pill">Tools: {b.total_tools:,} &rarr; {a.total_tools:,}</span>
      </div>
    </div>
  </div>

  <div class="card" style="overflow-x:auto">
    <h2>Comparison Summary</h2>
    <table>
      <thead><tr><th>Metric</th><th class="num">Before</th><th class="num">After</th><th class="num">Change</th></tr></thead>
      <tbody>
        <tr><td>Health Grade</td><td class="num"><strong>{escape(b.grade)}</strong> ({b.score}/100)</td><td class="num"><strong>{escape(a.grade)}</strong> ({a.score}/100)</td><td class="num">{a.score - b.score:+d} pts</td></tr>
        <tr><td>Tools Exposed</td><td class="num">{b.total_tools:,}</td><td class="num">{a.total_tools:,}</td><td class="num">{cmp.tool_delta:+,}</td></tr>
        <tr><td>Schema Bytes</td><td class="num">{b.total_bytes:,}</td><td class="num">{a.total_bytes:,}</td><td class="num">{cmp.byte_delta:+,}</td></tr>
        <tr><td>Schema Tokens / Turn</td><td class="num">{b.total_tokens:,}</td><td class="num">{a.total_tokens:,}</td><td class="num" style="color:{pct_color};font-weight:700">{pct}</td></tr>
        {model_rows}
      </tbody>
    </table>
  </div>

  <div class="footer">Generated by <a href="https://pypi.org/project/mcp-lean/">mcp-lean</a> · Optimize bloated MCP catalogs with <a href="https://github.com/reshaprio/reshapr">reShapr</a></div>
</div>
</body>
</html>
"""
