"""Shared pytest fixtures and test factories."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixture_path() -> Callable[[str], Path]:
    """Return the path to a static test fixture under tests/fixtures/."""

    def _get(name: str) -> Path:
        return FIXTURES_DIR / name

    return _get


@pytest.fixture
def make_tool() -> Callable[..., dict[str, Any]]:
    """Factory for clean MCP tool definitions."""

    def _build(
        name: str = "ping",
        description: str = "Health check.",
        properties: dict[str, Any] | None = None,
        required: list[str] | None = None,
        annotations: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        schema: dict[str, Any] = {"type": "object", "properties": properties or {}}
        if required:
            schema["required"] = required
        tool: dict[str, Any] = {
            "name": name,
            "description": description,
            "inputSchema": schema,
        }
        tool["annotations"] = {"readOnlyHint": True} if annotations is None else annotations
        return tool

    return _build


@pytest.fixture
def make_cli_args() -> Callable[..., argparse.Namespace]:
    """Factory for CLI argparse.Namespace instances."""

    def _build(**overrides: Any) -> argparse.Namespace:
        defaults: dict[str, Any] = {
            "litellm_key": None,
            "reshapr_key": None,
            "bearer": None,
            "header": None,
        }
        defaults.update(overrides)
        return argparse.Namespace(**defaults)

    return _build


@pytest.fixture
def write_openapi_spec(tmp_path: Path) -> Callable[..., Path]:
    """Generate a temporary OpenAPI 3.0 YAML spec with N list operations."""

    def _write(
        filename: str,
        title: str,
        operation_count: int = 1,
        paginated: bool = False,
    ) -> Path:
        param = (
            {"name": "limit", "in": "query", "description": "Page size", "schema": {"type": "integer"}}
            if paginated
            else {"name": "tag", "in": "query", "schema": {"type": "string"}}
        )
        paths = {
            f"/items/{i}": {
                "get": {
                    "operationId": f"list_items_{i}",
                    "summary": f"List items group {i}",
                    "parameters": [param],
                }
            }
            for i in range(operation_count)
        }
        doc = {"openapi": "3.0.0", "info": {"title": title, "version": "1.0"}, "paths": paths}
        out = tmp_path / filename
        out.write_text(yaml.safe_dump(doc), encoding="utf-8")
        return out

    return _write
