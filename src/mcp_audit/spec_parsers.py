from __future__ import annotations

import re
from pathlib import Path
from typing import Any

GQL_SCALARS: dict[str, str] = {
    "Int": "integer",
    "Float": "number",
    "Boolean": "boolean",
    "String": "string",
    "ID": "string",
}

PROTO_SCALARS: dict[str, str] = {
    "double": "number",
    "float": "number",
    "int32": "integer",
    "int64": "integer",
    "uint32": "integer",
    "uint64": "integer",
    "sint32": "integer",
    "sint64": "integer",
    "fixed32": "integer",
    "fixed64": "integer",
    "sfixed32": "integer",
    "sfixed64": "integer",
    "bool": "boolean",
    "string": "string",
    "bytes": "string",
}


def _extract_balanced(text: str, start_brace: int, open_ch: str = "{", close_ch: str = "}") -> tuple[str, int]:
    """Return (inner_text, end_index_after_close) for balanced delimiters, ignoring strings."""
    depth = 0
    i = start_brace
    n = len(text)
    in_str = False
    triple = False
    while i < n:
        if text[i : i + 3] == '"""' and not (in_str and not triple):
            triple = not triple
            in_str = triple
            i += 3
            continue
        ch = text[i]
        if ch == '"' and not triple:
            if i == 0 or text[i - 1] != "\\":
                in_str = not in_str
            i += 1
            continue
        if not in_str:
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return text[start_brace + 1 : i], i + 1
        i += 1
    return text[start_brace + 1 :], n


def _strip_gql_comments(text: str) -> str:
    """Strip GraphQL # comments outside of single/triple-quoted strings."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    triple = False
    while i < n:
        if text[i : i + 3] == '"""' and not (in_str and not triple):
            out.append('"""')
            triple = not triple
            in_str = triple
            i += 3
            continue
        ch = text[i]
        if ch == '"' and not triple:
            out.append(ch)
            if i == 0 or text[i - 1] != "\\":
                in_str = not in_str
            i += 1
            continue
        if not in_str and ch == "#":
            while i < n and text[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _gql_type_to_schema(
    type_expr: str,
    enums: dict[str, list[str]],
    inputs: dict[str, dict[str, Any]],
    seen: set[str] | None = None,
) -> tuple[dict[str, Any], bool]:
    """Convert a GraphQL type expression like '[OrderFilter!]!' to (json_schema, is_required)."""
    if seen is None:
        seen = set()
    expr = type_expr.strip()
    required = expr.endswith("!")
    if required:
        expr = expr[:-1].strip()

    if expr.startswith("[") and expr.endswith("]"):
        inner_schema, _ = _gql_type_to_schema(expr[1:-1], enums, inputs, seen)
        return {"type": "array", "items": inner_schema}, required

    if expr in GQL_SCALARS:
        return {"type": GQL_SCALARS[expr]}, required
    if expr in enums:
        return {"type": "string", "enum": enums[expr]}, required
    if expr in inputs:
        if expr in seen:
            return {"type": "object"}, required
        return _build_gql_input_schema(inputs[expr], enums, inputs, seen | {expr}), required
    return {"type": "string"}, required


def _parse_gql_field_block(body: str) -> list[tuple[str, str, str]]:
    """Parse fields inside an input or Query/Mutation block -> [(name, args_str, desc), ...]."""
    results: list[tuple[str, str, str]] = []
    i = 0
    n = len(body)
    pending_desc = ""

    while i < n:
        while i < n and body[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break

        # Description string
        if body[i : i + 3] == '"""':
            end = body.find('"""', i + 3)
            if end == -1:
                break
            pending_desc = body[i + 3 : end].strip()
            i = end + 3
            continue
        if body[i] == '"':
            j = i + 1
            while j < n and (body[j] != '"' or body[j - 1] == "\\"):
                j += 1
            pending_desc = body[i + 1 : j].strip()
            i = j + 1
            continue

        m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)", body[i:])
        if not m:
            i += 1
            continue
        fname = m.group(1)
        i += m.end()

        while i < n and body[i] in " \t\r\n":
            i += 1

        args_str = ""
        if i < n and body[i] == "(":
            args_str, i = _extract_balanced(body, i, "(", ")")
            while i < n and body[i] in " \t\r\n":
                i += 1

        # Skip return type ": ReturnType" and directives "@..."
        if i < n and body[i] == ":":
            i += 1
            while i < n and body[i] in " \t":
                i += 1
            # Consume type expression (possibly [Foo!]!)
            if i < n and body[i] == "[":
                _, i = _extract_balanced(body, i, "[", "]")
                if i < n and body[i] == "!":
                    i += 1
            else:
                tm = re.match(r"[A-Za-z_][A-Za-z0-9_]*!?", body[i:])
                if tm:
                    i += tm.end()
            # Consume optional default value "= ..." or directives "@..."
            while i < n:
                while i < n and body[i] in " \t":
                    i += 1
                if i < n and body[i] == "=":
                    i += 1
                    while i < n and body[i] not in "\n,":
                        if body[i] in "({[":
                            close_map = {"(": ")", "{": "}", "[": "]"}
                            _, i = _extract_balanced(body, i, body[i], close_map[body[i]])
                        else:
                            i += 1
                elif i < n and body[i] == "@":
                    i += 1
                    dm = re.match(r"[A-Za-z_][A-Za-z0-9_]*", body[i:])
                    if dm:
                        i += dm.end()
                    if i < n and body[i] == "(":
                        _, i = _extract_balanced(body, i, "(", ")")
                else:
                    break

        results.append((fname, args_str, pending_desc))
        pending_desc = ""

    return results


def _parse_gql_typed_entries(body: str) -> list[tuple[str, str, str]]:
    """Parse 'desc name: Type = default' entries inside args or input blocks -> [(name, type_expr, desc)]."""
    entries: list[tuple[str, str, str]] = []
    i = 0
    n = len(body)
    pending_desc = ""

    while i < n:
        while i < n and body[i] in " \t\r\n,":
            i += 1
        if i >= n:
            break

        if body[i : i + 3] == '"""':
            end = body.find('"""', i + 3)
            if end == -1:
                break
            pending_desc = body[i + 3 : end].strip()
            i = end + 3
            continue
        if body[i] == '"':
            j = i + 1
            while j < n and (body[j] != '"' or body[j - 1] == "\\"):
                j += 1
            pending_desc = body[i + 1 : j].strip()
            i = j + 1
            continue

        m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*:\s*", body[i:])
        if not m:
            i += 1
            continue
        pname = m.group(1)
        i += m.end()

        t_start = i
        if i < n and body[i] == "[":
            _, i = _extract_balanced(body, i, "[", "]")
            if i < n and body[i] == "!":
                i += 1
        else:
            tm = re.match(r"[A-Za-z_][A-Za-z0-9_]*!?", body[i:])
            if tm:
                i += tm.end()
        type_expr = body[t_start:i].strip()

        # Skip optional default value or directive
        while i < n:
            while i < n and body[i] in " \t":
                i += 1
            if i < n and body[i] == "=":
                i += 1
                while i < n and body[i] not in "\n,)":
                    if body[i] in "({[":
                        close_map = {"(": ")", "{": "}", "[": "]"}
                        _, i = _extract_balanced(body, i, body[i], close_map[body[i]])
                    elif body[i] == '"':
                        j = i + 1
                        while j < n and (body[j] != '"' or body[j - 1] == "\\"):
                            j += 1
                        i = j + 1
                    else:
                        i += 1
            elif i < n and body[i] == "@":
                i += 1
                dm = re.match(r"[A-Za-z_][A-Za-z0-9_]*", body[i:])
                if dm:
                    i += dm.end()
                if i < n and body[i] == "(":
                    _, i = _extract_balanced(body, i, "(", ")")
            else:
                break

        entries.append((pname, type_expr, pending_desc))
        pending_desc = ""

    return entries


def _build_gql_input_schema(
    raw_fields: dict[str, tuple[str, str]],
    enums: dict[str, list[str]],
    inputs: dict[str, dict[str, tuple[str, str]]],
    seen: set[str],
) -> dict[str, Any]:
    props: dict[str, Any] = {}
    req: list[str] = []
    for pname, (type_expr, desc) in raw_fields.items():
        pschema, is_req = _gql_type_to_schema(type_expr, enums, inputs, seen)
        pschema = dict(pschema)
        if desc:
            pschema["description"] = desc
        props[pname] = pschema
        if is_req:
            req.append(pname)
    obj: dict[str, Any] = {"type": "object", "properties": props}
    if req:
        obj["required"] = req
    return obj


def parse_graphql_sdl(raw_text: str, source_name: str) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Parse a GraphQL SDL (.graphql/.gql) document into MCP tool definitions."""
    text = _strip_gql_comments(raw_text)

    enums: dict[str, list[str]] = {}
    for m in re.finditer(r"\benum\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", text):
        ename = m.group(1)
        body, _ = _extract_balanced(text, m.end() - 1)
        # Remove inline descriptions inside enum blocks
        clean_body = re.sub(r'""".*?"""', " ", body, flags=re.DOTALL)
        clean_body = re.sub(r'"(?:\\.|[^"\\])*"', " ", clean_body)
        vals = re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\b", clean_body)
        if vals:
            enums[ename] = vals

    inputs: dict[str, dict[str, tuple[str, str]]] = {}
    for m in re.finditer(r"\binput\s+([A-Za-z_][A-Za-z0-9_]*)\s*(?:@[^{]+)?\{", text):
        iname = m.group(1)
        body, _ = _extract_balanced(text, m.end() - 1)
        field_map: dict[str, tuple[str, str]] = {}
        for pname, type_expr, desc in _parse_gql_typed_entries(body):
            field_map[pname] = (type_expr, desc)
        inputs[iname] = field_map

    tools: list[dict[str, Any]] = []
    for m in re.finditer(r"\b(?:extend\s+)?type\s+(Query|Mutation)\b[^{]*\{", text):
        body, _ = _extract_balanced(text, m.end() - 1)
        for fname, args_str, desc in _parse_gql_field_block(body):
            props: dict[str, Any] = {}
            req: list[str] = []
            if args_str.strip():
                for pname, type_expr, pdesc in _parse_gql_typed_entries(args_str):
                    pschema, is_req = _gql_type_to_schema(type_expr, enums, inputs)
                    pschema = dict(pschema)
                    if pdesc:
                        pschema["description"] = pdesc
                    props[pname] = pschema
                    if is_req:
                        req.append(pname)
            schema: dict[str, Any] = {"type": "object", "properties": props}
            if req:
                schema["required"] = req
            tools.append({"name": fname, "description": desc, "inputSchema": schema})

    if not tools:
        raise ValueError(f"'{source_name}' does not contain any GraphQL Query or Mutation fields.")

    name = Path(source_name).stem or "graphql-api"
    return "graphql-sdl (offline)", {"name": name, "version": "sdl"}, tools


def _leading_proto_comment(text: str, pos: int) -> str:
    """Collect contiguous // comment lines directly preceding byte offset pos."""
    before = text[:pos].rstrip(" \t")
    if not before.endswith("\n"):
        return ""
    lines = before.splitlines()
    collected: list[str] = []
    for line in reversed(lines):
        stripped = line.strip()
        if stripped.startswith("//"):
            collected.append(stripped[2:].strip())
        else:
            break
    return " ".join(reversed(collected)).strip()


def _parse_proto_enums(text: str) -> dict[str, list[str]]:
    enums: dict[str, list[str]] = {}
    for m in re.finditer(r"\benum\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", text):
        ename = m.group(1)
        body, _ = _extract_balanced(text, m.end() - 1)
        vals = [
            vm.group(1)
            for vm in re.finditer(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*-?\d+", body, flags=re.MULTILINE)
            if vm.group(1) != "option"
        ]
        if vals:
            enums[ename] = vals
    return enums


def _parse_proto_messages(text: str) -> dict[str, list[tuple[str, str, bool, str]]]:
    """Parse proto messages -> {MsgName: [(field_name, type_name, is_repeated, desc), ...]}."""
    messages: dict[str, list[tuple[str, str, bool, str]]] = {}
    for m in re.finditer(r"\bmessage\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", text):
        mname = m.group(1)
        body, _ = _extract_balanced(text, m.end() - 1)
        # Strip nested message/enum blocks so we only parse this message's own fields
        cleaned = body
        for nested in re.finditer(r"\b(?:message|enum)\s+[A-Za-z_][A-Za-z0-9_]*\s*\{", body):
            _, end = _extract_balanced(body, nested.end() - 1)
            cleaned = cleaned.replace(body[nested.start() : end], "\n")

        fields: list[tuple[str, str, bool, str]] = []
        # Map fields: map<K, V> name = N;
        for fm in re.finditer(
            r"^\s*map\s*<\s*[A-Za-z0-9_.]+\s*,\s*([A-Za-z0-9_.]+)\s*>\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\d+",
            cleaned,
            flags=re.MULTILINE,
        ):
            desc = _leading_proto_comment(cleaned, fm.start())
            fields.append((fm.group(2), "map", False, desc))

        # Standard / repeated / optional / required fields
        for fm in re.finditer(
            r"^\s*(?:(repeated|optional|required)\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\d+",
            cleaned,
            flags=re.MULTILINE,
        ):
            label, ftype, fname = fm.group(1), fm.group(2), fm.group(3)
            if ftype in ("option", "reserved", "extensions", "import", "package", "syntax", "rpc", "oneof", "message", "enum"):
                continue
            desc = _leading_proto_comment(cleaned, fm.start())
            fields.append((fname, ftype, label == "repeated", desc))

        messages[mname] = fields
    return messages


def _proto_msg_to_schema(
    msg_name: str,
    messages: dict[str, list[tuple[str, str, bool, str]]],
    enums: dict[str, list[str]],
    seen: set[str] | None = None,
) -> dict[str, Any]:
    if seen is None:
        seen = set()
    short = msg_name.split(".")[-1]
    if short in seen or short not in messages:
        return {"type": "object", "properties": {}}

    props: dict[str, Any] = {}
    for fname, ftype, is_repeated, desc in messages[short]:
        tshort = ftype.split(".")[-1]
        if ftype == "map":
            fschema: dict[str, Any] = {"type": "object"}
        elif tshort in PROTO_SCALARS:
            fschema = {"type": PROTO_SCALARS[tshort]}
        elif tshort in enums:
            fschema = {"type": "string", "enum": enums[tshort]}
        elif tshort in messages:
            fschema = _proto_msg_to_schema(tshort, messages, enums, seen | {short})
        else:
            fschema = {"type": "object"}

        if is_repeated:
            fschema = {"type": "array", "items": fschema}
        if desc:
            fschema = {**fschema, "description": desc}
        props[fname] = fschema

    return {"type": "object", "properties": props}


def parse_proto_spec(raw_text: str, source_name: str) -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
    """Parse a gRPC Protobuf (.proto) file into MCP tool definitions."""
    # Remove /* ... */ block comments while keeping // line comments for doc extraction
    text = re.sub(r"/\*.*?\*/", "", raw_text, flags=re.DOTALL)

    syn_m = re.search(r'\bsyntax\s*=\s*"([^"]+)"', text)
    syntax = syn_m.group(1) if syn_m else "proto3"
    pkg_m = re.search(r"\bpackage\s+([A-Za-z0-9_.]+)\s*;", text)
    pkg_name = pkg_m.group(1) if pkg_m else (Path(source_name).stem or "grpc-service")

    enums = _parse_proto_enums(text)
    messages = _parse_proto_messages(text)

    service_matches = list(re.finditer(r"\bservice\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{", text))
    multi_service = len(service_matches) > 1
    tools: list[dict[str, Any]] = []

    for sm in service_matches:
        svc_name = sm.group(1)
        body, _ = _extract_balanced(text, sm.end() - 1)
        for rm in re.finditer(
            r"\brpc\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*(?:stream\s+)?([A-Za-z0-9_.]+)\s*\)\s*returns\s*\(\s*(?:stream\s+)?([A-Za-z0-9_.]+)\s*\)",
            body,
        ):
            rpc_name, req_type = rm.group(1), rm.group(2)
            desc = _leading_proto_comment(body, rm.start())
            tool_name = f"{svc_name}_{rpc_name}" if multi_service else rpc_name
            schema = _proto_msg_to_schema(req_type, messages, enums)
            tools.append({"name": tool_name, "description": desc, "inputSchema": schema})

    if not tools:
        raise ValueError(f"'{source_name}' does not contain any gRPC service RPC definitions.")

    return f"grpc-{syntax} (offline)", {"name": pkg_name, "version": syntax}, tools
