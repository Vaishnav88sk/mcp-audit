from __future__ import annotations

import json
from pathlib import Path

from mcp_audit.auditor import AuditReport


def build_litellm_suggestions(report: AuditReport) -> str | None:
    """Build a LiteLLM config snippet to restrict bloated catalogs via allowed_tools or tool_search."""
    bloated = [s for s in report.servers if "BLOAT_CATALOG" in s.findings or s.severity in ("CRITICAL", "HIGH")]
    if not bloated:
        return None
    lines = [
        "# Restrict exposed tools per MCP server in litellm_config.yaml",
        "mcp_servers:",
    ]
    for srv in bloated[:2]:
        sample = [t.short_name for t in report.tools if t.server == srv.name][:3]
        lines.append(f"  {srv.name}:")
        lines.append("    allowed_tools:")
        for op in sample:
            lines.append(f"      - {op}")
    return "\n".join(lines) + "\n"


def build_reshapr_artifacts(report: AuditReport) -> dict[str, str]:
    """Build valid starter reShapr remediation files for bloated servers/tools."""
    files: dict[str, str] = {}
    apply_lines: list[str] = [
        "#!/usr/bin/env bash",
        "set -euo pipefail",
        "",
        "# Auto-generated starter reShapr remediation commands",
    ]

    bloated_servers = [s for s in report.servers if "BLOAT_CATALOG" in s.findings]
    for srv in bloated_servers[:2]:
        sample_ops = [t.short_name for t in report.tools if t.server == srv.name][:3]
        ops_json = json.dumps(sample_ops)
        apply_lines.extend(
            [
                "",
                f"# Trim '{srv.name}' ({srv.tool_count} tools -> {srv.schema_tokens:,} tokens/turn)",
                f"reshapr import -u <YOUR_API_SPEC_URL> --sn '{srv.name}' --sv '1.0' \\",
                f"  --be <YOUR_BACKEND_URL> --io '{ops_json}'",
            ]
        )

    bloated_tools = [
        t for t in report.tools
        if any(f in t.findings for f in ("BLOAT_SCHEMA", "HUGE_ENUM", "DEEP_NESTING"))
    ]
    unbounded_tools = [t for t in report.tools if "UNBOUNDED_LIST" in t.findings]

    if bloated_tools:
        top = bloated_tools[0]
        svc_name = (
            report.server_info.get("name", "my-service")
            if top.server == "default"
            else top.server
        )
        svc_ver = str(report.server_info.get("version") or "1.0")
        keep_params = (top.required_params or top.all_params[:3])[:4] or ["query"]

        prop_lines = "\n".join(f"        {p}:\n          type: string" for p in keep_params)
        req_lines = "\n".join(f"        - {p}" for p in keep_params)
        arg_lines = "\n".join(f'      {p}: "${{{p}}}"' for p in keep_params)

        custom_yaml = (
            f"# Shrink '{top.name}' ({top.param_count} params, {top.schema_tokens:,} tokens -> ~80 tokens)\n"
            f"apiVersion: reshapr.io/v1alpha1\n"
            f"kind: CustomTools\n"
            f"service:\n"
            f"  name: {svc_name}\n"
            f'  version: "{svc_ver}"\n'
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
            f"{arg_lines}\n"
        )
        files["custom-tools.yaml"] = custom_yaml

    filter_targets = bloated_tools[:1] + [t for t in unbounded_tools if t not in bloated_tools[:1]][:2]
    if filter_targets:
        anchor = filter_targets[0]
        svc_name = (
            report.server_info.get("name", "my-service")
            if anchor.server == "default"
            else anchor.server
        )
        svc_ver = str(report.server_info.get("version") or "1.0")
        filter_blocks = "\n".join(
            f"  {t.short_name}:\n    compact: true\n    convertToToon: true"
            for t in filter_targets
        )
        filter_yaml = (
            f"# Slim response payloads with compact + TOON format\n"
            f"apiVersion: reshapr.io/v1alpha1\n"
            f"kind: ToolsOutputFilters\n"
            f"service:\n"
            f"  name: {svc_name}\n"
            f'  version: "{svc_ver}"\n'
            f"filters:\n"
            f"{filter_blocks}\n"
        )
        files["output-filters.yaml"] = filter_yaml

    if "custom-tools.yaml" in files or "output-filters.yaml" in files:
        apply_lines.extend(["", "# Attach generated reShapr resources to your Service:"])
        if "custom-tools.yaml" in files:
            apply_lines.append("reshapr attach -f custom-tools.yaml")
        if "output-filters.yaml" in files:
            apply_lines.append("reshapr attach -f output-filters.yaml")

    if bloated_servers or bloated_tools or unbounded_tools:
        files["apply.sh"] = "\n".join(apply_lines) + "\n"

    return files


def export_reshapr_artifacts(report: AuditReport, out_dir: str | Path) -> list[Path]:
    """Write generated reShapr YAML files and apply.sh to out_dir."""
    artifacts = build_reshapr_artifacts(report)
    if not artifacts:
        return []
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for filename, content in artifacts.items():
        path = target / filename
        path.write_text(content, encoding="utf-8")
        if filename.endswith(".sh"):
            path.chmod(0o755)
        written.append(path)
    return written
