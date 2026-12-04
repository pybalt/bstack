#!/usr/bin/env python3
"""OpenAPI 3.1 Contract & Breaking-Change Linter (OAS001-OAS009).

Zero external dependencies (Python 3 stdlib only — includes built-in JSON + YAML parser).
Emits structured JSON to stdout (or human-readable text with --format text).
Exit codes:
  0 = zero ERROR findings (and zero WARNING findings when --strict is set)
  1 = one or more blocking findings
  2 = CLI usage, file-not-found, or JSON/YAML parse error (fail-closed)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

TOOL_NAME = "openapi_contract_lint"
TOOL_VERSION = "1.1.0"

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "trace")
VERSIONED_PATH_RE = re.compile(r"^/v\d+(?:(?:alpha|beta)\d*)?(?:/|$)", re.IGNORECASE)
HIGH_RISK_POST_RE = re.compile(
    r"/(?:orders?|payments?|charges?|transfers?|refunds?|payouts?|invoices?|subscriptions?|checkouts?|bookings?|transactions?|billing|withdrawals?|deposits?|purchases?|create)\b",
    re.IGNORECASE,
)
CURSOR_PARAM_NAMES = {"page_token", "pagetoken", "cursor", "after", "starting_after", "next_token"}
OFFSET_PARAM_NAMES = {"offset", "skip"}
BLOCK_SCALAR_RE = re.compile(r"^[|>](?:[+-](?:[1-9]\d*)?|(?:[1-9]\d*)[+-]?)?$")


@dataclass
class Finding:
    rule_id: str
    severity: str  # ERROR | WARNING
    location: str
    message: str
    fix: str


class SpecParseError(Exception):
    pass


# =============================================================================
# Pure-Stdlib YAML Subset Parser (supports OpenAPI 3.1 specs cleanly)
# =============================================================================


def _strip_yaml_comment(line: str) -> str:
    in_single = False
    in_double = False
    i = 0
    while i < len(line):
        ch = line[i]
        if ch == "'" and not in_double:
            if in_single and i + 1 < len(line) and line[i + 1] == "'":
                i += 2
                continue
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "\\" and in_double and i + 1 < len(line):
            i += 2
            continue
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or line[i - 1].isspace():
                return line[:i].rstrip()
        i += 1
    return line.rstrip()


def _flow_balance_state(text: str) -> Tuple[int, int, bool, bool]:
    depth_sq = 0
    depth_cu = 0
    in_single = False
    in_double = False
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'" and not in_double:
            if in_single and i + 1 < n and text[i + 1] == "'":
                i += 2
                continue
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "\\" and in_double and i + 1 < n:
            i += 2
            continue
        elif not in_single and not in_double:
            if ch == "[":
                depth_sq += 1
            elif ch == "]":
                depth_sq -= 1
                if depth_sq < 0:
                    raise SpecParseError(f"Unexpected ']' in YAML flow expression: {text}")
            elif ch == "{":
                depth_cu += 1
            elif ch == "}":
                depth_cu -= 1
                if depth_cu < 0:
                    raise SpecParseError(f"Unexpected '}}' in YAML flow expression: {text}")
        i += 1
    return depth_sq, depth_cu, in_single, in_double


def _quoted_is_closed(text: str) -> bool:
    s = text.strip()
    if len(s) < 2:
        return False
    quote = s[0]
    if quote == "'":
        i = 1
        n = len(s)
        while i < n:
            if s[i] == "'":
                if i + 1 < n and s[i + 1] == "'":
                    i += 2
                    continue
                return i == n - 1
            i += 1
        return False
    if quote == '"':
        i = 1
        n = len(s)
        while i < n:
            if s[i] == "\\" and i + 1 < n:
                i += 2
                continue
            if s[i] == '"':
                return i == n - 1
            i += 1
        return False
    return True


def _split_flow_items(text: str) -> List[str]:
    items: List[str] = []
    depth_sq = 0
    depth_cu = 0
    in_single = False
    in_double = False
    start = 0
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "'" and not in_double:
            if in_single and i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "\\" and in_double and i + 1 < len(text):
            i += 2
            continue
        elif not in_single and not in_double:
            if ch == "[":
                depth_sq += 1
            elif ch == "]":
                depth_sq -= 1
            elif ch == "{":
                depth_cu += 1
            elif ch == "}":
                depth_cu -= 1
            elif ch == "," and depth_sq == 0 and depth_cu == 0:
                items.append(text[start:i].strip())
                start = i + 1
        i += 1
    if in_single or in_double or depth_sq != 0 or depth_cu != 0:
        raise SpecParseError(f"Unbalanced quotes or brackets in YAML flow expression: {text}")
    tail = text[start:].strip()
    if tail:
        items.append(tail)
    return items


def _find_key_colon(text: str, in_flow: bool = False) -> int:
    """Return index of mapping separator ':' outside quotes/flow brackets, or -1."""
    in_single = False
    in_double = False
    depth_sq = 0
    depth_cu = 0
    just_closed_quote = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "'" and not in_double:
            if in_single and i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            in_single = not in_single
            just_closed_quote = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
            just_closed_quote = not in_double
        elif ch == "\\" and in_double and i + 1 < len(text):
            i += 2
            continue
        elif not in_single and not in_double:
            if ch == "[":
                depth_sq += 1
                just_closed_quote = False
            elif ch == "]":
                depth_sq -= 1
                just_closed_quote = False
            elif ch == "{":
                depth_cu += 1
                just_closed_quote = False
            elif ch == "}":
                depth_cu -= 1
                just_closed_quote = False
            elif ch == ":" and depth_sq == 0 and depth_cu == 0:
                if i + 1 == len(text) or text[i + 1].isspace() or (in_flow and just_closed_quote):
                    return i
                just_closed_quote = False
            elif not ch.isspace():
                just_closed_quote = False
        i += 1
    return -1


def _parse_yaml_scalar(token: str) -> Any:
    s = token.strip()
    if s == "":
        return None
    if s.startswith("["):
        if not s.endswith("]"):
            raise SpecParseError(f"Unclosed YAML flow list: {s}")
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(part) for part in _split_flow_items(inner)]
    if s.startswith("{"):
        if not s.endswith("}"):
            raise SpecParseError(f"Unclosed YAML flow mapping: {s}")
        inner = s[1:-1].strip()
        if not inner:
            return {}
        res: Dict[str, Any] = {}
        for part in _split_flow_items(inner):
            cidx = _find_key_colon(part, in_flow=True)
            if cidx == -1:
                raise SpecParseError(f"Invalid flow mapping entry: {part}")
            k = str(_parse_yaml_scalar(part[:cidx]))
            v = _parse_yaml_scalar(part[cidx + 1 :])
            res[k] = v
        return res
    if s.startswith("'") and s.endswith("'") and len(s) >= 2:
        return s[1:-1].replace("''", "'")
    if s.startswith('"') and s.endswith('"') and len(s) >= 2:
        try:
            return json.loads(s)
        except json.JSONDecodeError as exc:
            raise SpecParseError(f"Invalid double-quoted YAML string {s}: {exc}") from exc
    low = s.lower()
    if low in ("null", "~"):
        return None
    if low == "true":
        return True
    if low == "false":
        return False
    if re.match(r"^-?(?:0|[1-9][0-9]*)$", s):
        return int(s)
    if re.match(r"^-?(?:0|[1-9][0-9]*)\.[0-9]+(?:[eE][+-]?[0-9]+)?$", s):
        return float(s)
    return s


def parse_yaml_stdlib(text: str) -> Any:
    raw_lines = text.splitlines()
    # Keep (indent, content, raw_line, lineno, has_tab_indent)
    # Tab errors are checked ONLY outside block scalars so tabs inside | / > scalars remain valid.
    lines: List[Tuple[int, str, str, int, bool]] = []
    for idx, raw in enumerate(raw_lines, start=1):
        stripped_comment = _strip_yaml_comment(raw)
        if not stripped_comment.strip():
            continue
        if stripped_comment.strip() in ("---", "..."):
            continue
        lead = len(stripped_comment) - len(stripped_comment.lstrip(" "))
        has_tab = "\t" in stripped_comment[:lead] or raw.lstrip(" ").startswith("\t")
        lines.append((lead, stripped_comment[lead:], raw, idx, has_tab))

    if not lines:
        raise SpecParseError("Empty YAML document")

    pos = 0

    def assert_no_tab(line_idx: int) -> None:
        _, _, _, lineno, has_tab = lines[line_idx]
        if has_tab:
            raise SpecParseError(f"Tab indentation is forbidden in YAML (line {lineno})")

    def parse_block_scalar(parent_indent: int, style: str, start_lineno: int) -> str:
        nonlocal pos
        collected: List[Tuple[int, str]] = []
        m_ind = re.search(r"([1-9]\d*)", style)
        explicit_indent: Optional[int] = (parent_indent + int(m_ind.group(1))) if m_ind else None
        base_indent: Optional[int] = explicit_indent
        # Read raw lines directly after start_lineno while belonging to block scalar
        r_idx = start_lineno  # 0-based index of next line in raw_lines
        while r_idx < len(raw_lines):
            rl = raw_lines[r_idx]
            if rl.strip() == "":
                collected.append((-1, ""))
                r_idx += 1
                continue
            ind = len(rl) - len(rl.lstrip(" "))
            if explicit_indent is not None:
                if ind < explicit_indent:
                    break
            elif ind <= parent_indent:
                break
            if base_indent is None:
                base_indent = ind
            collected.append((ind, rl[min(ind, base_indent) :]))
            r_idx += 1
        # Advance pos past any preprocessed lines consumed by block scalar (skipping tab checks inside)
        while pos < len(lines) and lines[pos][3] <= r_idx:
            pos += 1
        out_lines = [txt for _, txt in collected]
        if "+" not in style:
            while out_lines and out_lines[-1] == "":
                out_lines.pop()
        sep = "\n" if style.startswith("|") else " "
        return sep.join(out_lines)

    def consume_value_scalar(first_token: str, owner_indent: int, start_lineno: int) -> Any:
        nonlocal pos
        if BLOCK_SCALAR_RE.match(first_token):
            return parse_block_scalar(owner_indent, first_token, start_lineno)
        if first_token.startswith("[") or first_token.startswith("{"):
            buf = first_token
            while True:
                dsq, dcu, ins, ind = _flow_balance_state(buf)
                if dsq == 0 and dcu == 0 and not ins and not ind:
                    break
                if pos >= len(lines):
                    raise SpecParseError(f"Unclosed multi-line YAML flow expression starting at line {start_lineno}")
                assert_no_tab(pos)
                buf = buf + " " + lines[pos][1]
                pos += 1
            return _parse_yaml_scalar(buf)
        if (first_token.startswith('"') or first_token.startswith("'")) and not _quoted_is_closed(first_token):
            buf = first_token
            while not _quoted_is_closed(buf):
                if pos >= len(lines):
                    raise SpecParseError(f"Unclosed multi-line quoted YAML string starting at line {start_lineno}")
                assert_no_tab(pos)
                buf = buf + " " + lines[pos][1]
                pos += 1
            return _parse_yaml_scalar(buf)
        if not first_token.startswith('"') and not first_token.startswith("'"):
            # Wrapped plain scalar: absorb strictly more-indented plain continuation lines
            parts = [first_token]
            while pos < len(lines):
                n_ind, n_content, _, _, _ = lines[pos]
                if n_ind <= owner_indent:
                    break
                if n_content == "-" or n_content.startswith("- ") or _find_key_colon(n_content) != -1:
                    break
                assert_no_tab(pos)
                parts.append(n_content)
                pos += 1
            return _parse_yaml_scalar(" ".join(parts))
        return _parse_yaml_scalar(first_token)

    def parse_node(min_indent: int) -> Any:
        nonlocal pos
        if pos >= len(lines):
            return None
        indent, content, _, lineno, _ = lines[pos]
        if indent < min_indent:
            return None
        assert_no_tab(pos)
        if content == "-" or content.startswith("- "):
            return parse_seq(indent)
        if _find_key_colon(content) != -1:
            return parse_map(indent)
        pos += 1
        return consume_value_scalar(content, indent, lineno)

    def parse_seq(seq_indent: int) -> List[Any]:
        nonlocal pos
        arr: List[Any] = []
        while pos < len(lines):
            indent, content, _, lineno, _ = lines[pos]
            if indent < seq_indent:
                break
            assert_no_tab(pos)
            if indent > seq_indent:
                raise SpecParseError(f"Unexpected indentation in YAML sequence at line {lineno}")
            if not (content == "-" or content.startswith("- ")):
                break
            rest = content[2:].strip() if content.startswith("- ") else ""
            pos += 1
            if not rest:
                if pos < len(lines) and lines[pos][0] > seq_indent:
                    arr.append(parse_node(lines[pos][0]))
                else:
                    arr.append(None)
                continue
            cidx = _find_key_colon(rest)
            if cidx != -1:
                # Inline mapping start inside sequence item: "- key: val"
                item_indent = seq_indent + 2
                item_map: Dict[str, Any] = {}
                k = str(_parse_yaml_scalar(rest[:cidx]))
                v_str = rest[cidx + 1 :].strip()
                if v_str == "":
                    if pos < len(lines) and lines[pos][0] > item_indent:
                        item_map[k] = parse_node(lines[pos][0])
                    elif pos < len(lines) and lines[pos][0] == item_indent and (
                        lines[pos][1] == "-" or lines[pos][1].startswith("- ")
                    ):
                        item_map[k] = parse_seq(item_indent)
                    else:
                        item_map[k] = None
                else:
                    item_map[k] = consume_value_scalar(v_str, item_indent, lineno)
                # Read remaining keys belonging to this inline sequence item
                if pos < len(lines) and lines[pos][0] >= item_indent:
                    sub = parse_map(lines[pos][0])
                    item_map.update(sub)
                arr.append(item_map)
            else:
                arr.append(consume_value_scalar(rest, seq_indent, lineno))
        return arr

    def parse_map(map_indent: int) -> Dict[str, Any]:
        nonlocal pos
        obj: Dict[str, Any] = {}
        while pos < len(lines):
            indent, content, _, lineno, _ = lines[pos]
            if indent < map_indent:
                break
            assert_no_tab(pos)
            if indent > map_indent:
                raise SpecParseError(f"Unexpected indentation in YAML mapping at line {lineno}")
            if content == "-" or content.startswith("- "):
                break
            cidx = _find_key_colon(content)
            if cidx == -1:
                raise SpecParseError(f"Expected 'key: value' mapping entry at line {lineno}: {content}")
            k = str(_parse_yaml_scalar(content[:cidx]))
            v_str = content[cidx + 1 :].strip()
            pos += 1
            if v_str == "":
                if pos < len(lines) and lines[pos][0] > map_indent:
                    obj[k] = parse_node(lines[pos][0])
                elif pos < len(lines) and lines[pos][0] == map_indent and (
                    lines[pos][1] == "-" or lines[pos][1].startswith("- ")
                ):
                    obj[k] = parse_seq(map_indent)
                else:
                    obj[k] = None
            else:
                obj[k] = consume_value_scalar(v_str, map_indent, lineno)
        return obj

    result = parse_node(lines[0][0])
    if pos < len(lines):
        assert_no_tab(pos)
        raise SpecParseError(f"Trailing unparsed YAML content near line {lines[pos][3]}")
    return result


def load_spec(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Spec file not found: {path}")
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json" or text.lstrip().startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise SpecParseError(f"Invalid JSON in {path}: {exc}") from exc
    else:
        data = parse_yaml_stdlib(text)
    if not isinstance(data, dict):
        raise SpecParseError(f"OpenAPI document root must be an object/mapping: {path}")
    return data


# =============================================================================
# JSON Pointer $ref Resolution & Schema Merging
# =============================================================================


def resolve_pointer(doc: Dict[str, Any], ref: str) -> Tuple[bool, Any]:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return False, None
    parts = [p.replace("~1", "/").replace("~0", "~") for p in ref[2:].split("/")]
    cur: Any = doc
    for part in parts:
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return False, None
        else:
            return False, None
    return True, cur


def deref(doc: Dict[str, Any], node: Any, depth: int = 0) -> Any:
    if depth > 16 or not isinstance(node, dict):
        return node
    if "$ref" in node and isinstance(node["$ref"], str) and node["$ref"].startswith("#/"):
        ok, target = resolve_pointer(doc, node["$ref"])
        if ok:
            return deref(doc, target, depth + 1)
    return node


def merge_schema(doc: Dict[str, Any], schema: Any, depth: int = 0) -> Dict[str, Any]:
    if depth > 16 or not isinstance(schema, dict):
        return {}
    s = deref(doc, schema, depth)
    if not isinstance(s, dict):
        return {}
    merged: Dict[str, Any] = dict(s)
    props: Dict[str, Any] = dict(s.get("properties") or {}) if isinstance(s.get("properties"), dict) else {}
    req: Set[str] = set(s.get("required") or []) if isinstance(s.get("required"), list) else set()
    if isinstance(s.get("allOf"), list):
        for sub in s["allOf"]:
            sm = merge_schema(doc, sub, depth + 1)
            if isinstance(sm.get("properties"), dict):
                props.update(sm["properties"])
            if isinstance(sm.get("required"), list):
                req.update(sm["required"])
            if "type" in sm and "type" not in merged:
                merged["type"] = sm["type"]
            if sm.get("additionalProperties") is False:
                merged["additionalProperties"] = False
            if sm.get("unevaluatedProperties") is False:
                merged["unevaluatedProperties"] = False
    if props:
        merged["properties"] = props
    if req:
        merged["required"] = sorted(req)
    return merged


def normalize_types(schema: Dict[str, Any], doc: Optional[Dict[str, Any]] = None, depth: int = 0) -> Set[str]:
    """Extract normalized JSON Schema 2020-12 type set including YAML null and anyOf/oneOf unions."""
    if depth > 12 or not isinstance(schema, dict):
        return set()
    s = deref(doc, schema, depth) if doc is not None else schema
    if not isinstance(s, dict):
        return set()
    types: Set[str] = set()
    if "type" in s:
        t = s["type"]
        if t is None:
            types.add("null")
        elif isinstance(t, str):
            types.add(t)
        elif isinstance(t, list):
            for x in t:
                types.add("null" if x is None else str(x))
    for key in ("anyOf", "oneOf"):
        branches = s.get(key)
        if isinstance(branches, list):
            for b in branches:
                if isinstance(b, dict):
                    bm = merge_schema(doc, b, depth + 1) if doc is not None else b
                    types.update(normalize_types(bm, doc, depth + 1))
    if isinstance(s.get("allOf"), list):
        for b in s["allOf"]:
            if isinstance(b, dict):
                bm = merge_schema(doc, b, depth + 1) if doc is not None else b
                types.update(normalize_types(bm, doc, depth + 1))
    if not types:
        if isinstance(s.get("properties"), dict):
            types.add("object")
        elif "items" in s:
            types.add("array")
    return types


def _is_valid_problem_schema(
    doc: Dict[str, Any],
    raw_schema: Any,
    inherited_props: Optional[Set[str]] = None,
    depth: int = 0,
) -> bool:
    """Validate RFC 9457 ProblemDetails required members (type, title, status), including oneOf/anyOf."""
    if depth > 12 or not isinstance(raw_schema, dict):
        return False
    merged = merge_schema(doc, raw_schema)
    if not merged:
        return False
    props = set(inherited_props or set())
    if isinstance(merged.get("properties"), dict):
        props.update(merged["properties"].keys())
    if {"type", "title", "status"}.issubset(props):
        return True
    for key in ("oneOf", "anyOf"):
        branches = merged.get(key)
        if isinstance(branches, list) and branches:
            return all(_is_valid_problem_schema(doc, b, props, depth + 1) for b in branches)
    return False


# =============================================================================
# Core Linter Rules (OAS001-OAS008) + Baseline Breaking Diff (OAS009)
# =============================================================================


def parse_oas_version(version_str: Any) -> Optional[Tuple[int, int]]:
    if not isinstance(version_str, str):
        return None
    m = re.match(r"^(\d+)\.(\d+)", version_str.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def is_ignored_path(path_key: str, ignore_prefixes: List[str]) -> bool:
    for pref in ignore_prefixes:
        if path_key == pref or path_key.startswith(pref.rstrip("/") + "/"):
            return True
    return False


def lint_spec(
    doc: Dict[str, Any],
    global_ignore: Set[str],
    ignore_paths: List[str],
    baseline: Optional[Dict[str, Any]] = None,
) -> List[Finding]:
    findings: List[Finding] = []

    def emit(rule_id: str, severity: str, location: str, message: str, fix: str) -> None:
        if rule_id in global_ignore:
            return
        findings.append(Finding(rule_id=rule_id, severity=severity, location=location, message=message, fix=fix))

    # --- OAS001: OpenAPI version & core metadata ---
    raw_ver = doc.get("openapi")
    ver_tuple = parse_oas_version(raw_ver)
    is_31 = False
    if ver_tuple is None:
        emit(
            "OAS001",
            "ERROR",
            "$.openapi",
            "Missing or unparseable 'openapi' version field.",
            "Set 'openapi: 3.1.0' at the document root.",
        )
    elif ver_tuple < (3, 0):
        emit(
            "OAS001",
            "ERROR",
            "$.openapi",
            f"Unsupported OpenAPI version '{raw_ver}' (< 3.0).",
            "Upgrade specification to 'openapi: 3.1.0'.",
        )
    elif ver_tuple < (3, 1):
        emit(
            "OAS001",
            "WARNING",
            "$.openapi",
            f"OpenAPI version '{raw_ver}' is below 3.1.0 (lacks native JSON Schema 2020-12 and top-level webhooks).",
            "Upgrade specification to 'openapi: 3.1.0' and migrate 'nullable: true' to type arrays.",
        )
    else:
        is_31 = True

    info = doc.get("info")
    if not isinstance(info, dict) or not info.get("version"):
        emit(
            "OAS001",
            "ERROR",
            "$.info.version",
            "Missing required 'info.version' metadata.",
            "Declare semantic version under 'info.version' (e.g., '1.0.0').",
        )
    paths = doc.get("paths")
    webhooks = doc.get("webhooks")
    if not isinstance(paths, dict) and not isinstance(webhooks, dict):
        emit(
            "OAS001",
            "ERROR",
            "$.paths",
            "Specification must define 'paths' (or 'webhooks').",
            "Add a top-level 'paths' mapping with versioned API routes.",
        )

    # --- Walk entire document for OAS002 (nullable: true|false) & OAS007 (broken local $ref) ---
    def walk_doc(node: Any, loc: str) -> None:
        if isinstance(node, dict):
            if "nullable" in node and isinstance(node["nullable"], bool):
                if node["nullable"] is True:
                    sev = "ERROR" if (is_31 or ver_tuple is None) else "WARNING"
                    emit(
                        "OAS002",
                        sev,
                        f"{loc}.nullable",
                        "Forbidden legacy 'nullable: true' keyword in OpenAPI 3.1 / JSON Schema 2020-12.",
                        "Replace 'nullable: true' with JSON Schema 2020-12 type array, e.g., type: ['string', 'null'].",
                    )
                elif is_31 or ver_tuple is None:
                    emit(
                        "OAS002",
                        "ERROR",
                        f"{loc}.nullable",
                        "Forbidden legacy 'nullable: false' keyword in OpenAPI 3.1 / JSON Schema 2020-12.",
                        "Remove 'nullable: false'; types in JSON Schema 2020-12 are non-null unless 'null' is included.",
                    )
            ref = node.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/"):
                ok, _ = resolve_pointer(doc, ref)
                if not ok:
                    emit(
                        "OAS007",
                        "ERROR",
                        f"{loc}.$ref",
                        f"Broken internal JSON Pointer reference '{ref}'.",
                        "Ensure the target exists under '#/components/...' with exact key casing.",
                    )
            for k, v in node.items():
                if k in ("example", "examples") and not loc.endswith(".properties"):
                    continue
                walk_doc(v, f"{loc}.{k}")
        elif isinstance(node, list):
            for idx, v in enumerate(node):
                walk_doc(v, f"{loc}[{idx}]")

    walk_doc(doc, "$")

    # --- Per-path & per-webhook operation checks (OAS003-OAS008) ---
    seen_op_ids: Dict[str, str] = {}

    def lint_route_group(group: Any, root_name: str, is_webhook: bool) -> None:
        if not isinstance(group, dict):
            return
        for route_key, path_item in group.items():
            if not isinstance(path_item, dict):
                continue
            ignored_p = False if is_webhook else is_ignored_path(route_key, ignore_paths)

            # OAS008: unversioned path check (paths only — webhooks are event names)
            if not is_webhook and not ignored_p and not VERSIONED_PATH_RE.match(route_key):
                emit(
                    "OAS008",
                    "WARNING",
                    f"$.{root_name}['{route_key}']",
                    f"Path '{route_key}' lacks an explicit major version prefix (AIP-185).",
                    "Namespace public endpoints under a major version prefix such as '/v1/...'.",
                )

            path_params = path_item.get("parameters") if isinstance(path_item.get("parameters"), list) else []

            for method in HTTP_METHODS:
                op = path_item.get(method)
                if not isinstance(op, dict):
                    continue
                op_loc = f"$.{root_name}['{route_key}'].{method}"

                # OAS006: operationId presence and uniqueness (global across paths + webhooks)
                op_id = op.get("operationId")
                if not op_id or not isinstance(op_id, str):
                    emit(
                        "OAS006",
                        "WARNING",
                        op_loc,
                        f"Operation {method.upper()} {route_key} is missing 'operationId'.",
                        "Add a stable, unique camelCase 'operationId' for SDK generation and contract tracking.",
                    )
                else:
                    if op_id in seen_op_ids:
                        emit(
                            "OAS006",
                            "ERROR",
                            op_loc,
                            f"Duplicate operationId '{op_id}' (already declared at {seen_op_ids[op_id]}).",
                            "Make every 'operationId' globally unique across the specification.",
                        )
                    seen_op_ids[op_id] = op_loc

                # Collect resolved parameters
                op_params_raw = op.get("parameters") if isinstance(op.get("parameters"), list) else []
                resolved_params: List[Dict[str, Any]] = []
                for p in list(path_params) + list(op_params_raw):
                    rp = deref(doc, p)
                    if isinstance(rp, dict):
                        resolved_params.append(rp)

                # OAS008: ambiguous media types on requestBody and responses
                req_body = deref(doc, op.get("requestBody")) if isinstance(op.get("requestBody"), dict) else None
                if isinstance(req_body, dict) and isinstance(req_body.get("content"), dict):
                    for mt in req_body["content"].keys():
                        if mt in ("*/*", "application/*") or (not ignored_p and mt == "text/plain"):
                            emit(
                                "OAS008",
                                "WARNING",
                                f"{op_loc}.requestBody.content['{mt}']",
                                f"Ambiguous or unstructured request media type '{mt}'.",
                                "Use an explicit versioned/structured media type such as 'application/json'.",
                            )

                responses = op.get("responses") if isinstance(op.get("responses"), dict) else {}
                has_4xx_or_default = False
                has_5xx_or_default = False

                for code_raw, resp_node in responses.items():
                    code = str(code_raw)
                    is_err = code == "default" or code.startswith("4") or code.startswith("5")
                    if code == "default" or code.startswith("4"):
                        has_4xx_or_default = True
                    if code == "default" or code.startswith("5"):
                        has_5xx_or_default = True

                    is_resp_ref = isinstance(resp_node, dict) and "$ref" in resp_node
                    resp = deref(doc, resp_node)
                    if not isinstance(resp, dict):
                        continue
                    content = resp.get("content") if isinstance(resp.get("content"), dict) else {}
                    for mt in content.keys():
                        if mt in ("*/*", "application/*") or (not ignored_p and mt == "text/plain"):
                            emit(
                                "OAS008",
                                "WARNING",
                                f"{op_loc}.responses['{code}'].content['{mt}']",
                                f"Ambiguous or unstructured response media type '{mt}'.",
                                "Use explicit media types ('application/json' for data, 'application/problem+json' for errors).",
                            )

                    if is_err and not ignored_p:
                        prob_media = content.get("application/problem+json")
                        if isinstance(prob_media, dict):
                            raw_schema = prob_media.get("schema")
                            is_schema_ref = isinstance(raw_schema, dict) and "$ref" in raw_schema
                            if not is_resp_ref and not is_schema_ref and isinstance(raw_schema, dict):
                                emit(
                                    "OAS007",
                                    "WARNING",
                                    f"{op_loc}.responses['{code}']",
                                    "Error response defines an inline unreferenced 'application/problem+json' schema.",
                                    "Extract ProblemDetails into '#/components/schemas/ProblemDetails' (or '#/components/responses/...') and reference via '$ref'.",
                                )
                            if not _is_valid_problem_schema(doc, raw_schema):
                                emit(
                                    "OAS003",
                                    "ERROR",
                                    f"{op_loc}.responses['{code}']",
                                    f"Error response '{code}' on {method.upper()} {route_key} returns 'application/problem+json' whose schema lacks required RFC 9457 members (type, title, status).",
                                    "Ensure every error status code's ProblemDetails schema (and every oneOf/anyOf branch) defines type, title, and status.",
                                )
                        else:
                            emit(
                                "OAS003",
                                "ERROR",
                                f"{op_loc}.responses['{code}']",
                                f"Error response '{code}' on {method.upper()} {route_key} does not return RFC 9457 'application/problem+json'.",
                                "Return media type 'application/problem+json' backed by a ProblemDetails schema with type, title, and status.",
                            )

                if not is_webhook and not ignored_p:
                    if not (has_4xx_or_default and has_5xx_or_default):
                        emit(
                            "OAS003",
                            "ERROR",
                            f"{op_loc}.responses",
                            f"Operation {method.upper()} {route_key} lacks complete 4xx/5xx RFC 9457 'application/problem+json' error responses (requiring type, title, status).",
                            "Document 4xx and 5xx (or default) error responses with 'application/problem+json' referencing a reusable ProblemDetails schema.",
                        )

                # OAS004: POST missing Idempotency-Key (webhooks also accept Standard Webhooks 'webhook-id')
                if method == "post" and not ignored_p and not op.get("x-idempotency-exempt"):
                    accepted_headers = {"idempotency-key", "webhook-id"} if is_webhook else {"idempotency-key"}
                    has_idem_header = any(
                        str(p.get("in", "")).lower() == "header"
                        and str(p.get("name", "")).lower() in accepted_headers
                        for p in resolved_params
                    )
                    has_request_id = False
                    if isinstance(req_body, dict) and isinstance(req_body.get("content"), dict):
                        json_ct = req_body["content"].get("application/json")
                        if isinstance(json_ct, dict):
                            body_schema = merge_schema(doc, json_ct.get("schema"))
                            body_props = body_schema.get("properties") if isinstance(body_schema.get("properties"), dict) else {}
                            has_request_id = "request_id" in body_props
                    if not has_idem_header and not has_request_id:
                        is_high_risk = (not is_webhook) and bool(HIGH_RISK_POST_RE.search(route_key))
                        emit(
                            "OAS004",
                            "ERROR" if is_high_risk else "WARNING",
                            op_loc,
                            f"Mutating POST {route_key} is missing an 'Idempotency-Key' header parameter (or AIP-155 'request_id').",
                            "Add a required 'Idempotency-Key' UUIDv4 header parameter (or explicitly set 'x-idempotency-exempt: true' if read-only/search POST).",
                        )

                # OAS005: GET collection pagination check (paths only)
                if not is_webhook and method == "get" and not ignored_p:
                    q_names = {
                        str(p.get("name", "")).lower()
                        for p in resolved_params
                        if str(p.get("in", "")).lower() == "query"
                    }
                    if q_names & OFFSET_PARAM_NAMES:
                        emit(
                            "OAS005",
                            "WARNING",
                            op_loc,
                            f"GET {route_key} uses raw offset/skip pagination ({sorted(q_names & OFFSET_PARAM_NAMES)}).",
                            "Replace offset pagination with AIP-158 opaque keyset cursor parameters ('page_token' + 'page_size').",
                        )
                    elif not re.search(r"/\{[^}]+\}$", route_key):
                        resp_200 = deref(doc, responses.get("200"))
                        if isinstance(resp_200, dict) and isinstance(resp_200.get("content"), dict):
                            j_media = resp_200["content"].get("application/json")
                            if isinstance(j_media, dict):
                                s200 = merge_schema(doc, j_media.get("schema"))
                                is_collection = "array" in normalize_types(s200, doc)
                                if not is_collection and isinstance(s200.get("properties"), dict):
                                    for cname in ("items", "data", "results"):
                                        cprop = s200["properties"].get(cname)
                                        if isinstance(cprop, dict) and "array" in normalize_types(merge_schema(doc, cprop), doc):
                                            is_collection = True
                                            break
                                if is_collection and not (q_names & CURSOR_PARAM_NAMES):
                                    emit(
                                        "OAS005",
                                        "WARNING",
                                        op_loc,
                                        f"Collection endpoint GET {route_key} lacks cursor/keyset pagination parameters.",
                                        "Add AIP-158 'page_token' and 'page_size' query parameters returning 'next_page_token'.",
                                    )

    lint_route_group(paths, "paths", is_webhook=False)
    lint_route_group(webhooks, "webhooks", is_webhook=True)

    # --- OAS009: Breaking-change diff against --baseline ---
    if baseline is not None:
        _check_breaking_diff(baseline, doc, emit)

    return findings


def _get_union_key(schema: Dict[str, Any]) -> Optional[str]:
    if isinstance(schema.get("anyOf"), list) and schema["anyOf"]:
        return "anyOf"
    if isinstance(schema.get("oneOf"), list) and schema["oneOf"]:
        return "oneOf"
    return None


def _is_null_only_schema(doc: Dict[str, Any], schema: Any) -> bool:
    return normalize_types(merge_schema(doc, schema), doc) == {"null"}


def _branch_label(raw_branch: Any, idx: int) -> str:
    if isinstance(raw_branch, dict) and isinstance(raw_branch.get("$ref"), str):
        return raw_branch["$ref"].rsplit("/", 1)[-1]
    return str(idx)


def _compare_schema_request(
    old_doc: Dict[str, Any],
    new_doc: Dict[str, Any],
    old_schema: Any,
    new_schema: Any,
    loc: str,
    emit: Any,
    depth: int = 0,
) -> None:
    if depth > 12:
        return
    os = merge_schema(old_doc, old_schema)
    ns = merge_schema(new_doc, new_schema)
    if not os or not ns:
        return

    # Narrowed type on request (includes YAML null + anyOf/oneOf union types)
    ot = normalize_types(os, old_doc)
    nt = normalize_types(ns, new_doc)
    if ot and nt and not ot.issubset(nt):
        emit(
            "OAS009",
            "ERROR",
            loc,
            f"Breaking request type narrowing/change: {sorted(ot)} -> {sorted(nt)}.",
            "Keep previously accepted types valid within the same major API version.",
        )

    # Diff anyOf/oneOf union variants on request
    old_ukey = _get_union_key(os)
    new_ukey = _get_union_key(ns)
    if old_ukey or new_ukey:
        old_branches = [b for b in os[old_ukey] if not _is_null_only_schema(old_doc, b)] if old_ukey else [old_schema]
        new_branches = [b for b in ns[new_ukey] if not _is_null_only_schema(new_doc, b)] if new_ukey else [new_schema]
        if len(old_branches) == 1 and len(new_branches) == 1:
            obt = normalize_types(merge_schema(old_doc, old_branches[0]), old_doc) - {"null"}
            nbt = normalize_types(merge_schema(new_doc, new_branches[0]), new_doc) - {"null"}
            if not obt or not nbt or bool(obt & nbt):
                _compare_schema_request(old_doc, new_doc, old_branches[0], new_branches[0], loc, emit, depth + 1)
        elif old_branches:
            new_by_ref = {
                b["$ref"]: b
                for b in new_branches
                if isinstance(b, dict) and isinstance(b.get("$ref"), str)
            }
            for idx, ob in enumerate(old_branches):
                lbl = _branch_label(ob, idx)
                if isinstance(ob, dict) and isinstance(ob.get("$ref"), str) and ob["$ref"] in new_by_ref:
                    _compare_schema_request(
                        old_doc,
                        new_doc,
                        ob,
                        new_by_ref[ob["$ref"]],
                        f"{loc}.{old_ukey or 'variant'}[{lbl}]",
                        emit,
                        depth + 1,
                    )
                    continue
                matched = False
                for nb in new_branches:
                    probe_errs: List[Any] = []
                    _compare_schema_request(
                        old_doc,
                        new_doc,
                        ob,
                        nb,
                        loc,
                        lambda *a: probe_errs.append(a),
                        depth + 1,
                    )
                    if not probe_errs:
                        matched = True
                        break
                if not matched:
                    emit(
                        "OAS009",
                        "ERROR",
                        f"{loc}.{old_ukey or 'variant'}[{lbl}]",
                        f"Breaking request union change: previously accepted {old_ukey or 'schema'} variant '{lbl}' is no longer accepted.",
                        "Retain previously accepted union variants within the same major API version.",
                    )

    # Narrowed enum on request (removed allowed value)
    if isinstance(os.get("enum"), list) and isinstance(ns.get("enum"), list):
        removed_enum = [v for v in os["enum"] if v not in ns["enum"]]
        if removed_enum:
            emit(
                "OAS009",
                "ERROR",
                f"{loc}.enum",
                f"Breaking request enum narrowing: removed allowed value(s) {removed_enum}.",
                "Retain existing enum values or bump the API major version.",
            )

    # New required property in request object
    old_req = set(os.get("required") or [])
    new_req = set(ns.get("required") or [])
    added_req = sorted(new_req - old_req)
    if added_req:
        emit(
            "OAS009",
            "ERROR",
            f"{loc}.required",
            f"Breaking request schema change: added new required field(s) {added_req}.",
            "Make new request fields optional with sensible server-side defaults.",
        )

    old_props = os.get("properties") if isinstance(os.get("properties"), dict) else {}
    new_props = ns.get("properties") if isinstance(ns.get("properties"), dict) else {}
    reject_extra = ns.get("additionalProperties") is False or ns.get("unevaluatedProperties") is False
    for pname, oprop in old_props.items():
        if pname not in new_props:
            if reject_extra:
                emit(
                    "OAS009",
                    "ERROR",
                    f"{loc}.{pname}",
                    f"Breaking request schema change: removed property '{pname}' while schema rejects unknown properties (additionalProperties/unevaluatedProperties: false).",
                    "Retain deprecated request properties as optional within the same major API version.",
                )
        else:
            _compare_schema_request(old_doc, new_doc, oprop, new_props[pname], f"{loc}.{pname}", emit, depth + 1)

    if "items" in os and "items" in ns:
        _compare_schema_request(old_doc, new_doc, os["items"], ns["items"], f"{loc}[]", emit, depth + 1)


def _compare_schema_response(
    old_doc: Dict[str, Any],
    new_doc: Dict[str, Any],
    old_schema: Any,
    new_schema: Any,
    loc: str,
    emit: Any,
    depth: int = 0,
) -> None:
    if depth > 12:
        return
    os = merge_schema(old_doc, old_schema)
    ns = merge_schema(new_doc, new_schema)
    if not os or not ns:
        return

    # Incompatible response type change (includes YAML null + anyOf/oneOf union types)
    ot = normalize_types(os, old_doc)
    nt = normalize_types(ns, new_doc)
    if ot and nt and ot != nt:
        emit(
            "OAS009",
            "ERROR",
            loc,
            f"Breaking response type change: {sorted(ot)} -> {sorted(nt)}.",
            "Do not alter response field types in place; add a new additive field instead.",
        )

    # Diff anyOf/oneOf union variants on response
    old_ukey = _get_union_key(os)
    new_ukey = _get_union_key(ns)
    if old_ukey or new_ukey:
        old_branches = [b for b in os[old_ukey] if not _is_null_only_schema(old_doc, b)] if old_ukey else [old_schema]
        new_branches = [b for b in ns[new_ukey] if not _is_null_only_schema(new_doc, b)] if new_ukey else [new_schema]
        if len(old_branches) == 1 and len(new_branches) == 1:
            obt = normalize_types(merge_schema(old_doc, old_branches[0]), old_doc) - {"null"}
            nbt = normalize_types(merge_schema(new_doc, new_branches[0]), new_doc) - {"null"}
            if not obt or not nbt or bool(obt & nbt):
                _compare_schema_response(old_doc, new_doc, old_branches[0], new_branches[0], loc, emit, depth + 1)
        elif new_branches:
            old_by_ref = {
                b["$ref"]: b
                for b in old_branches
                if isinstance(b, dict) and isinstance(b.get("$ref"), str)
            }
            for idx, nb in enumerate(new_branches):
                lbl = _branch_label(nb, idx)
                if isinstance(nb, dict) and isinstance(nb.get("$ref"), str) and nb["$ref"] in old_by_ref:
                    _compare_schema_response(
                        old_doc,
                        new_doc,
                        old_by_ref[nb["$ref"]],
                        nb,
                        f"{loc}.{new_ukey or 'variant'}[{lbl}]",
                        emit,
                        depth + 1,
                    )
                    continue
                matched = False
                for ob in old_branches:
                    probe_errs: List[Any] = []
                    _compare_schema_response(
                        old_doc,
                        new_doc,
                        ob,
                        nb,
                        loc,
                        lambda *a: probe_errs.append(a),
                        depth + 1,
                    )
                    if not probe_errs:
                        matched = True
                        break
                if not matched:
                    emit(
                        "OAS009",
                        "ERROR",
                        f"{loc}.{new_ukey or 'variant'}[{lbl}]",
                        f"Breaking response union change: {new_ukey or 'schema'} variant '{lbl}' is incompatible with baseline variants.",
                        "Keep response union variants backwards-compatible within the same major API version.",
                    )

    # Removed response required fields
    old_req = set(os.get("required") or [])
    new_req = set(ns.get("required") or [])
    removed_req = sorted(old_req - new_req)
    if removed_req:
        emit(
            "OAS009",
            "ERROR",
            f"{loc}.required",
            f"Breaking response change: previously required field(s) {removed_req} are no longer required.",
            "Keep previously guaranteed response fields required within the same major API version.",
        )

    # Removed response properties
    old_props = os.get("properties") if isinstance(os.get("properties"), dict) else {}
    new_props = ns.get("properties") if isinstance(ns.get("properties"), dict) else {}
    for pname, oprop in old_props.items():
        if pname not in new_props:
            emit(
                "OAS009",
                "ERROR",
                f"{loc}.{pname}",
                f"Breaking response change: removed property '{pname}'.",
                "Keep existing response properties populated across the major version (use Expand-Contract).",
            )
        else:
            _compare_schema_response(old_doc, new_doc, oprop, new_props[pname], f"{loc}.{pname}", emit, depth + 1)

    if "items" in os and "items" in ns:
        _compare_schema_response(old_doc, new_doc, os["items"], ns["items"], f"{loc}[]", emit, depth + 1)


def _collect_op_params(doc: Dict[str, Any], path_item: Dict[str, Any], op: Dict[str, Any]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    result: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for raw_list in (path_item.get("parameters"), op.get("parameters")):
        if isinstance(raw_list, list):
            for p in raw_list:
                rp = deref(doc, p)
                if isinstance(rp, dict) and rp.get("name") and rp.get("in"):
                    pin = str(rp["in"]).lower()
                    pname = str(rp["name"])
                    # RFC 9110 §5.1: HTTP header names are case-insensitive
                    key_name = pname.lower() if pin == "header" else pname
                    result[(pin, key_name)] = rp
    return result


def _check_breaking_diff(old_doc: Dict[str, Any], new_doc: Dict[str, Any], emit: Any) -> None:
    old_paths = old_doc.get("paths") if isinstance(old_doc.get("paths"), dict) else {}
    new_paths = new_doc.get("paths") if isinstance(new_doc.get("paths"), dict) else {}

    for pkey, old_item in old_paths.items():
        if not isinstance(old_item, dict):
            continue
        if pkey not in new_paths or not isinstance(new_paths[pkey], dict):
            emit(
                "OAS009",
                "ERROR",
                f"$.paths['{pkey}']",
                f"Breaking change: removed path '{pkey}'.",
                "Deprecate paths instead of removing them within a major API version.",
            )
            continue
        new_item = new_paths[pkey]
        for method in HTTP_METHODS:
            old_op = old_item.get(method)
            if not isinstance(old_op, dict):
                continue
            new_op = new_item.get(method)
            op_loc = f"$.paths['{pkey}'].{method}"
            if not isinstance(new_op, dict):
                emit(
                    "OAS009",
                    "ERROR",
                    op_loc,
                    f"Breaking change: removed operation {method.upper()} {pkey}.",
                    "Keep existing HTTP methods live or introduce a new major API version.",
                )
                continue

            # Compare request parameters
            old_params = _collect_op_params(old_doc, old_item, old_op)
            new_params = _collect_op_params(new_doc, new_item, new_op)
            for pk, np in new_params.items():
                was_req = bool(old_params[pk].get("required")) if pk in old_params else False
                now_req = bool(np.get("required"))
                disp_name = str(np.get("name", pk[1]))
                if now_req and not was_req:
                    emit(
                        "OAS009",
                        "ERROR",
                        f"{op_loc}.parameters[{pk[0]}:{disp_name}]",
                        f"Breaking change: parameter '{disp_name}' ({pk[0]}) became required.",
                        "Keep new or existing parameters optional with backwards-compatible defaults.",
                    )
                if pk in old_params and isinstance(old_params[pk].get("schema"), dict) and isinstance(np.get("schema"), dict):
                    _compare_schema_request(
                        old_doc,
                        new_doc,
                        old_params[pk]["schema"],
                        np["schema"],
                        f"{op_loc}.parameters[{pk[0]}:{disp_name}]",
                        emit,
                    )

            # Compare requestBody
            old_rb = deref(old_doc, old_op.get("requestBody")) if isinstance(old_op.get("requestBody"), dict) else None
            new_rb = deref(new_doc, new_op.get("requestBody")) if isinstance(new_op.get("requestBody"), dict) else None
            if isinstance(new_rb, dict) and new_rb.get("required") is True:
                if not isinstance(old_rb, dict) or not old_rb.get("required"):
                    emit(
                        "OAS009",
                        "ERROR",
                        f"{op_loc}.requestBody",
                        "Breaking change: requestBody changed from optional/absent to required.",
                        "Keep requestBody optional for existing callers.",
                    )
            if isinstance(old_rb, dict):
                old_ct = old_rb.get("content") if isinstance(old_rb.get("content"), dict) else {}
                new_ct = new_rb.get("content") if (isinstance(new_rb, dict) and isinstance(new_rb.get("content"), dict)) else {}
                for mt, om in old_ct.items():
                    if mt not in new_ct:
                        emit(
                            "OAS009",
                            "ERROR",
                            f"{op_loc}.requestBody.content['{mt}']",
                            f"Breaking change: removed requestBody media type '{mt}'.",
                            "Retain previously accepted request media types within the same major version.",
                        )
                    elif isinstance(om, dict) and isinstance(new_ct[mt], dict):
                        _compare_schema_request(
                            old_doc,
                            new_doc,
                            om.get("schema"),
                            new_ct[mt].get("schema"),
                            f"{op_loc}.requestBody['{mt}']",
                            emit,
                        )

            # Compare 2xx responses
            old_resps = old_op.get("responses") if isinstance(old_op.get("responses"), dict) else {}
            new_resps = new_op.get("responses") if isinstance(new_op.get("responses"), dict) else {}
            for code_raw, oresp_raw in old_resps.items():
                code = str(code_raw)
                if not code.startswith("2"):
                    continue
                if code not in new_resps:
                    emit(
                        "OAS009",
                        "ERROR",
                        f"{op_loc}.responses['{code}']",
                        f"Breaking change: removed success status code '{code}'.",
                        "Preserve documented 2xx status codes within the same major version.",
                    )
                    continue
                oresp = deref(old_doc, oresp_raw)
                nresp = deref(new_doc, new_resps[code])
                if isinstance(oresp, dict) and isinstance(nresp, dict):
                    oct_map = oresp.get("content") if isinstance(oresp.get("content"), dict) else {}
                    nct_map = nresp.get("content") if isinstance(nresp.get("content"), dict) else {}
                    for mt, om in oct_map.items():
                        if mt not in nct_map:
                            emit(
                                "OAS009",
                                "ERROR",
                                f"{op_loc}.responses['{code}'].content['{mt}']",
                                f"Breaking change: removed response media type '{mt}'.",
                                "Retain previously supported response media types.",
                            )
                        elif isinstance(om, dict) and isinstance(nct_map[mt], dict):
                            _compare_schema_response(
                                old_doc,
                                new_doc,
                                om.get("schema"),
                                nct_map[mt].get("schema"),
                                f"{op_loc}.responses['{code}']['{mt}']",
                                emit,
                            )

    # Compare top-level OpenAPI 3.1 webhooks
    old_webhooks = old_doc.get("webhooks") if isinstance(old_doc.get("webhooks"), dict) else {}
    new_webhooks = new_doc.get("webhooks") if isinstance(new_doc.get("webhooks"), dict) else {}
    for wkey, old_witem in old_webhooks.items():
        if not isinstance(old_witem, dict):
            continue
        if wkey not in new_webhooks or not isinstance(new_webhooks[wkey], dict):
            emit(
                "OAS009",
                "ERROR",
                f"$.webhooks['{wkey}']",
                f"Breaking change: removed webhook '{wkey}'.",
                "Keep existing webhook events live across the major API version.",
            )
            continue
        new_witem = new_webhooks[wkey]
        for method in HTTP_METHODS:
            old_op = old_witem.get(method)
            if not isinstance(old_op, dict):
                continue
            new_op = new_witem.get(method)
            op_loc = f"$.webhooks['{wkey}'].{method}"
            if not isinstance(new_op, dict):
                emit(
                    "OAS009",
                    "ERROR",
                    op_loc,
                    f"Breaking change: removed webhook operation {method.upper()} {wkey}.",
                    "Keep existing webhook methods live across the major API version.",
                )
                continue
            old_rb = deref(old_doc, old_op.get("requestBody")) if isinstance(old_op.get("requestBody"), dict) else None
            new_rb = deref(new_doc, new_op.get("requestBody")) if isinstance(new_op.get("requestBody"), dict) else None
            if isinstance(old_rb, dict):
                old_ct = old_rb.get("content") if isinstance(old_rb.get("content"), dict) else {}
                new_ct = new_rb.get("content") if (isinstance(new_rb, dict) and isinstance(new_rb.get("content"), dict)) else {}
                for mt, om in old_ct.items():
                    if mt not in new_ct:
                        emit(
                            "OAS009",
                            "ERROR",
                            f"{op_loc}.requestBody.content['{mt}']",
                            f"Breaking change: removed webhook payload media type '{mt}'.",
                            "Retain previously emitted webhook media types.",
                        )
                    elif isinstance(om, dict) and isinstance(new_ct[mt], dict):
                        # Outbound webhook payload is server->consumer, so response-compatibility rules apply
                        _compare_schema_response(
                            old_doc,
                            new_doc,
                            om.get("schema"),
                            new_ct[mt].get("schema"),
                            f"{op_loc}.requestBody['{mt}']",
                            emit,
                        )


def format_output(payload: dict, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(payload, indent=2)
    lines = [
        f"{payload['tool']} v{payload['version']} — status={payload['status']} "
        f"(errors={payload['summary']['errors']}, warnings={payload['summary']['warnings']})"
    ]
    for f in payload["findings"]:
        lines.append(f"  [{f['severity']}] {f['rule_id']} {f['location']} — {f['message']}")
        lines.append(f"      Fix: {f['fix']}")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OpenAPI 3.1 contract & breaking-change linter (OAS001-OAS009).")
    parser.add_argument("spec", help="Path to OpenAPI specification (.yaml, .yml, or .json)")
    parser.add_argument("--baseline", default=None, help="Optional baseline OpenAPI spec for OAS009 breaking-change diff")
    parser.add_argument("--format", choices=["json", "text"], default="json", help="Output format")
    parser.add_argument("--strict", action="store_true", help="Treat WARNING findings as exit code 1")
    parser.add_argument("--ignore", default="", help="Comma-separated rule IDs to ignore (e.g., OAS005,OAS008)")
    parser.add_argument("--ignore-paths", default="/health,/healthz,/ready,/readyz,/metrics", help="Comma-separated path prefixes exempt from API rules")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code != 0 else 0

    global_ignore = {r.strip().upper() for r in args.ignore.split(",") if r.strip()}
    ignore_paths = [p.strip() for p in args.ignore_paths.split(",") if p.strip()]

    try:
        spec_doc = load_spec(Path(args.spec))
        base_doc = load_spec(Path(args.baseline)) if args.baseline else None
        all_findings = lint_spec(spec_doc, global_ignore, ignore_paths, baseline=base_doc)
    except (FileNotFoundError, OSError, UnicodeDecodeError, SpecParseError) as exc:
        err_payload = {
            "tool": TOOL_NAME,
            "version": TOOL_VERSION,
            "status": "error",
            "error": str(exc),
        }
        print(json.dumps(err_payload, indent=2))
        return 2

    errors = sum(1 for f in all_findings if f.severity == "ERROR")
    warnings = sum(1 for f in all_findings if f.severity == "WARNING")
    failed = errors > 0 or (args.strict and warnings > 0)

    payload = {
        "tool": TOOL_NAME,
        "version": TOOL_VERSION,
        "status": "fail" if failed else "pass",
        "spec": args.spec,
        "baseline": args.baseline,
        "summary": {"errors": errors, "warnings": warnings},
        "findings": [asdict(f) for f in all_findings],
    }
    print(format_output(payload, args.format))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
