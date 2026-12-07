#!/usr/bin/env python3
"""Deterministic post-QA release preflight gate returning GO / CAUTION / NO-GO.

Zero third-party dependencies (Python 3 stdlib only). Outputs JSON to stdout.

Checks supported:
  - Git cleanliness & exact qa-verify fingerprint parity (--qa-fingerprint)
  - DORA small-batch LOC guard (--base-ref, --loc-warn 400, --loc-block 1000)
  - N-1/N+1 breaking SQL/DDL scan (--sql-dir or changed .sql files in git diff)
  - Feature-flag TTL expiry & Knight Capital tombstone reuse (--flags-file JSON/YAML)
  - Config/policy poison-pill bounds & >20% shrinkage fail-safe (--config-file)
  - Rollback reference validation (--rollback-ref)

Exit codes:
  0 = GO or CAUTION (zero blocking failures)
  1 = NO-GO (one or more blockers detected)
  2 = Invalid CLI arguments, missing files, or runtime error
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LOCKFILE_NAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "uv.lock",
    "poetry.lock",
    "cargo.lock",
    "go.sum",
    "composer.lock",
    "gemfile.lock",
    "pipfile.lock",
}
LOCKFILE_SUFFIXES = (".snap", ".lock")

VALID_FLAG_TYPES = {"release", "experiment", "ops", "permission"}
MAX_RECOMMENDED_TTL_DAYS = {"release": 30, "experiment": 60}

CONTRACT_PRAGMA_RE = re.compile(
    r"--\s*(?:bstack:expand-contract-verified|ship-ops:contract-verified)\b",
    re.IGNORECASE,
)

SQL_IDENT_PAT = r'(?:"(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_$]*)'
BLOCK_SCALAR_RE = re.compile(r"^([|>])([+-]?[1-9]?|[1-9]?[+-]?)$")


def run_git(cwd: Path, args: list[str]) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", "git executable not found in PATH"


def is_git_repo(cwd: Path) -> bool:
    rc, out, _ = run_git(cwd, ["rev-parse", "--is-inside-work-tree"])
    return rc == 0 and out.strip().lower() == "true"


def has_head_commit(cwd: Path) -> bool:
    rc, _, _ = run_git(cwd, ["rev-parse", "--verify", "HEAD^{commit}"])
    return rc == 0


def get_repo_root(cwd: Path) -> Path:
    rc, out, err = run_git(cwd, ["rev-parse", "--show-toplevel"])
    if rc != 0:
        raise RuntimeError(err.strip() or "git rev-parse --show-toplevel failed")
    return Path(out.strip()).resolve()


def unquote_git_path(raw: str) -> str:
    """Decode Git C-quoted paths (including UTF-8 octal byte escapes) without mojibake."""
    s = raw.rstrip("\r\n")
    if not (len(s) >= 2 and s[0] == '"' and s[-1] == '"'):
        return s
    inner = s[1:-1]
    buf = bytearray()
    i = 0
    n = len(inner)
    simple_escapes = {
        "\\": 0x5C,
        '"': 0x22,
        "a": 0x07,
        "b": 0x08,
        "f": 0x0C,
        "n": 0x0A,
        "r": 0x0D,
        "t": 0x09,
        "v": 0x0B,
    }
    while i < n:
        ch = inner[i]
        if ch == "\\" and i + 1 < n:
            nxt = inner[i + 1]
            if nxt in simple_escapes:
                buf.append(simple_escapes[nxt])
                i += 2
                continue
            if i + 3 < n and all(c in "01234567" for c in inner[i + 1 : i + 4]):
                oct_val = int(inner[i + 1 : i + 4], 8)
                if oct_val <= 255:
                    buf.append(oct_val)
                    i += 4
                    continue
        buf.extend(ch.encode("utf-8", errors="surrogateescape"))
        i += 1
    return buf.decode("utf-8", errors="surrogateescape")


def compute_qa_fingerprint(cwd: Path, repo_root: Path) -> dict[str, Any]:
    """Match qa-verify/scripts/fingerprint.py byte-for-byte."""
    rc, head_out, err = run_git(cwd, ["rev-parse", "--short", "HEAD"])
    if rc != 0:
        raise RuntimeError(err.strip() or "git rev-parse HEAD failed")
    head = head_out.strip()

    rc, status, err = run_git(cwd, ["-c", "core.quotepath=false", "status", "--porcelain", "-uall"])
    if rc != 0:
        raise RuntimeError(err.strip() or "git status failed")

    rc, diff, err = run_git(cwd, ["-c", "core.quotepath=false", "diff", "HEAD"])
    if rc != 0:
        raise RuntimeError(err.strip() or "git diff HEAD failed")

    h = hashlib.sha256()
    h.update(head.encode("utf-8"))
    h.update(b"\n---STATUS---\n")
    h.update(status.encode("utf-8"))
    h.update(b"\n---DIFF---\n")
    h.update(diff.encode("utf-8"))

    for line in status.splitlines():
        if line.startswith("?? "):
            rel = unquote_git_path(line[3:])
            p = repo_root / rel
            if not p.is_file():
                p = cwd / rel
            if p.is_file():
                h.update(f"\n---UNTRACKED:{rel}---\n".encode("utf-8", errors="surrogateescape"))
                h.update(p.read_bytes())

    digest = h.hexdigest()[:12]
    dirty = bool(status.strip())
    return {
        "head": head,
        "dirty": dirty,
        "changed_entries": len([ln for ln in status.splitlines() if ln.strip()]),
        "fingerprint": f"{head}:{digest}",
        "diff_hash": digest,
    }


# ---------------------------------------------------------------------------
# Strict stdlib YAML subset parser (supports ---, block scalars |/>, 0-indent
# sequences, nested lists/maps, flow lists/maps, and syntax validation)
# ---------------------------------------------------------------------------


def _strip_yaml_comment(raw: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(raw):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == "'":
                in_single = True
            elif ch == '"':
                in_double = True
            elif ch == "#":
                if idx == 0 or raw[idx - 1].isspace():
                    return raw[:idx].rstrip()
    return raw.rstrip()


def _split_yaml_kv(text: str) -> tuple[str, str] | None:
    """Split 'key: value' at the first unquoted ':' followed by whitespace or EOL."""
    in_single = False
    in_double = False
    escaped = False
    bracket_depth = 0
    brace_depth = 0
    n = len(text)
    for i, ch in enumerate(text):
        if in_double:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
            elif ch == "'":
                in_single = True
            elif ch == "[":
                bracket_depth += 1
            elif ch == "]":
                bracket_depth = max(0, bracket_depth - 1)
            elif ch == "{":
                brace_depth += 1
            elif ch == "}":
                brace_depth = max(0, brace_depth - 1)
            elif ch == ":" and bracket_depth == 0 and brace_depth == 0:
                if i + 1 == n or text[i + 1].isspace():
                    key = text[:i].strip()
                    val = text[i + 1 :].strip()
                    if not key:
                        return None
                    if (key.startswith('"') and key.endswith('"')) or (
                        key.startswith("'") and key.endswith("'")
                    ):
                        key = _parse_quoted_scalar(key, 0, "<key>")
                    return key, val
    return None


def _parse_quoted_scalar(s: str, lineno: int, source: str) -> str:
    quote = s[0]
    if len(s) < 2 or s[-1] != quote:
        raise ValueError(f"YAML syntax error at {source}:{lineno}: unclosed {quote} string")
    inner = s[1:-1]
    if quote == "'":
        # Verify no unescaped single quote inside
        i = 0
        out: list[str] = []
        while i < len(inner):
            if inner[i] == "'":
                if i + 1 < len(inner) and inner[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                raise ValueError(f"YAML syntax error at {source}:{lineno}: unescaped single quote")
            out.append(inner[i])
            i += 1
        return "".join(out)
    # Double-quoted string with backslash escapes
    i = 0
    out_d: list[str] = []
    esc_map = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\", "/": "/"}
    while i < len(inner):
        ch = inner[i]
        if ch == "\\":
            if i + 1 >= len(inner):
                raise ValueError(f"YAML syntax error at {source}:{lineno}: trailing backslash in double-quoted string")
            nxt = inner[i + 1]
            out_d.append(esc_map.get(nxt, nxt))
            i += 2
            continue
        if ch == '"':
            raise ValueError(f"YAML syntax error at {source}:{lineno}: unescaped double quote")
        out_d.append(ch)
        i += 1
    return "".join(out_d)


def _split_flow_items(inner: str, lineno: int, source: str) -> list[str]:
    items: list[str] = []
    cur: list[str] = []
    in_single = False
    in_double = False
    escaped = False
    bracket_depth = 0
    brace_depth = 0
    for ch in inner:
        if in_double:
            cur.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_double = False
        elif in_single:
            cur.append(ch)
            if ch == "'":
                in_single = False
        else:
            if ch == '"':
                in_double = True
                cur.append(ch)
            elif ch == "'":
                in_single = True
                cur.append(ch)
            elif ch == "[":
                bracket_depth += 1
                cur.append(ch)
            elif ch == "]":
                bracket_depth -= 1
                if bracket_depth < 0:
                    raise ValueError(f"YAML syntax error at {source}:{lineno}: unmatched ']'")
                cur.append(ch)
            elif ch == "{":
                brace_depth += 1
                cur.append(ch)
            elif ch == "}":
                brace_depth -= 1
                if brace_depth < 0:
                    raise ValueError(f"YAML syntax error at {source}:{lineno}: unmatched '}}'")
                cur.append(ch)
            elif ch == "," and bracket_depth == 0 and brace_depth == 0:
                items.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
    if in_single or in_double or bracket_depth != 0 or brace_depth != 0:
        raise ValueError(f"YAML syntax error at {source}:{lineno}: unclosed flow collection or quote")
    tail = "".join(cur).strip()
    if tail or items:
        if tail:
            items.append(tail)
    return items


def _parse_yaml_scalar(val: str, lineno: int, source: str) -> Any:
    s = val.strip()
    if s == "" or s.lower() in ("null", "~"):
        return None
    if s[0] in ("'", '"'):
        return _parse_quoted_scalar(s, lineno, source)
    if s.startswith("["):
        if not s.endswith("]"):
            raise ValueError(f"YAML syntax error at {source}:{lineno}: unclosed '[' flow list")
        inner = s[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(part, lineno, source) for part in _split_flow_items(inner, lineno, source)]
    if s.startswith("{"):
        if not s.endswith("}"):
            raise ValueError(f"YAML syntax error at {source}:{lineno}: unclosed '{{' flow mapping")
        inner = s[1:-1].strip()
        if not inner:
            return {}
        out: dict[str, Any] = {}
        for part in _split_flow_items(inner, lineno, source):
            kv = _split_yaml_kv(part)
            if kv is None:
                raise ValueError(f"YAML syntax error at {source}:{lineno}: expected 'key: value' in flow mapping")
            out[kv[0]] = _parse_yaml_scalar(kv[1], lineno, source)
        return out
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if re.fullmatch(r"[+-]?[0-9]+", s):
        return int(s)
    if re.fullmatch(r"[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", s):
        return float(s)
    return s


def _is_seq_line(stripped: str) -> bool:
    return stripped == "-" or stripped.startswith("- ")


def parse_yaml_text(text: str, source: str = "<yaml>") -> Any:
    """Parse a clean subset of YAML (mappings, sequences, block scalars, flow collections) using stdlib only."""
    raw_lines = text.splitlines()
    n = len(raw_lines)
    idx = 0

    def line_indent(raw: str, lineno: int) -> int:
        indent = 0
        for ch in raw:
            if ch == " ":
                indent += 1
            elif ch == "\t":
                raise ValueError(f"YAML syntax error at {source}:{lineno}: tab character not allowed in indentation")
            else:
                break
        return indent

    def peek_next_significant(start: int) -> tuple[int, int, str] | None:
        j = start
        while j < n:
            raw = raw_lines[j]
            cleaned = _strip_yaml_comment(raw)
            stripped = cleaned.strip()
            if not stripped:
                j += 1
                continue
            ind = line_indent(raw, j + 1)
            return j, ind, stripped
        return None

    def parse_block_scalar(header: str, parent_indent: int, start_idx: int, header_lineno: int) -> tuple[str, int]:
        m = BLOCK_SCALAR_RE.match(header)
        if not m:
            raise ValueError(f"YAML syntax error at {source}:{header_lineno}: invalid block scalar header '{header}'")
        style = m.group(1)
        mod = m.group(2)
        chomp = "clip"
        explicit_indent: int | None = None
        for ch in mod:
            if ch == "-":
                chomp = "strip"
            elif ch == "+":
                chomp = "keep"
            elif ch.isdigit():
                explicit_indent = int(ch)

        collected: list[tuple[int, str, bool]] = []  # (indent, raw_line, is_blank)
        base_indent: int | None = (parent_indent + explicit_indent) if explicit_indent is not None else None
        j = start_idx
        while j < n:
            raw = raw_lines[j]
            if not raw.strip():
                collected.append((0, "", True))
                j += 1
                continue
            ind = line_indent(raw, j + 1)
            if base_indent is None:
                if ind <= parent_indent:
                    break
                base_indent = ind
            else:
                if ind < base_indent:
                    break
            collected.append((ind, raw[base_indent:], False))
            j += 1

        # Trim trailing blank lines according to chomping indicator
        trailing_blanks = 0
        while collected and collected[-1][2]:
            collected.pop()
            trailing_blanks += 1

        if not collected:
            return ("\n" * trailing_blanks if chomp == "keep" else ""), j

        if style == "|":
            body = "\n".join("" if is_b else content for _, content, is_b in collected)
        else:
            # Folded scalar '>'
            parts: list[str] = []
            prev_was_folded = False
            for idx_c, (ind, content, is_b) in enumerate(collected):
                if is_b:
                    parts.append("\n")
                    prev_was_folded = False
                    continue
                more_indented = base_indent is not None and ind > base_indent
                if idx_c > 0:
                    if prev_was_folded and not more_indented:
                        parts.append(" ")
                    elif not collected[idx_c - 1][2]:
                        parts.append("\n")
                parts.append(content)
                prev_was_folded = not more_indented
            body = "".join(parts)

        if chomp == "strip":
            return body, j
        if chomp == "keep":
            return body + "\n" + ("\n" * trailing_blanks), j
        return body + "\n", j

    def parse_node(start: int, min_indent: int, allow_zero_seq_at: int | None = None) -> tuple[Any, int]:
        nxt = peek_next_significant(start)
        if nxt is None:
            return None, n
        j, ind, stripped = nxt
        if stripped == "...":
            return None, j
        if allow_zero_seq_at is not None and _is_seq_line(stripped) and ind >= allow_zero_seq_at:
            return parse_sequence(j, ind)
        if ind < min_indent:
            return None, j
        if _is_seq_line(stripped):
            return parse_sequence(j, ind)
        if _split_yaml_kv(stripped) is not None:
            return parse_mapping(j, ind)
        return _parse_yaml_scalar(stripped, j + 1, source), j + 1

    def parse_sequence(start: int, seq_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        j = start
        while True:
            nxt = peek_next_significant(j)
            if nxt is None:
                return items, n
            k, ind, stripped = nxt
            if stripped == "..." or ind < seq_indent:
                return items, k
            if ind > seq_indent:
                raise ValueError(f"YAML syntax error at {source}:{k + 1}: unexpected indentation in sequence")
            if not _is_seq_line(stripped):
                return items, k

            raw_line = raw_lines[k]
            cleaned = _strip_yaml_comment(raw_line)
            dash_pos = cleaned.find("-", seq_indent)
            after_dash = cleaned[dash_pos + 1 :]
            if not after_dash.strip():
                val, j = parse_node(k + 1, seq_indent + 1)
                items.append(val)
                continue

            lead_spaces = len(after_dash) - len(after_dash.lstrip(" "))
            item_col = dash_pos + 1 + lead_spaces
            item_body = after_dash.strip()

            if BLOCK_SCALAR_RE.match(item_body):
                val, j = parse_block_scalar(item_body, seq_indent, k + 1, k + 1)
                items.append(val)
                continue

            if _is_seq_line(item_body):
                # Nested inline sequence "- - a" not needed normally, handle cleanly
                sub_val = _parse_yaml_scalar(item_body[2:].strip(), k + 1, source)
                items.append([sub_val])
                j = k + 1
                continue

            kv = _split_yaml_kv(item_body)
            if kv is not None:
                key, val_str = kv
                obj: dict[str, Any] = {}
                if val_str and BLOCK_SCALAR_RE.match(val_str):
                    obj[key], j = parse_block_scalar(val_str, seq_indent, k + 1, k + 1)
                elif val_str:
                    obj[key] = _parse_yaml_scalar(val_str, k + 1, source)
                    j = k + 1
                else:
                    obj[key], j = parse_node(k + 1, item_col + 1, allow_zero_seq_at=item_col)

                # Consume remaining keys of this inline mapping at item_col
                rest_map, j = parse_mapping_into(obj, j, item_col)
                items.append(rest_map)
                continue

            items.append(_parse_yaml_scalar(item_body, k + 1, source))
            j = k + 1

    def parse_mapping(start: int, map_indent: int) -> tuple[dict[str, Any], int]:
        return parse_mapping_into({}, start, map_indent)

    def parse_mapping_into(target: dict[str, Any], start: int, map_indent: int) -> tuple[dict[str, Any], int]:
        j = start
        while True:
            nxt = peek_next_significant(j)
            if nxt is None:
                return target, n
            k, ind, stripped = nxt
            if stripped == "..." or ind < map_indent:
                return target, k
            if ind > map_indent:
                raise ValueError(f"YAML syntax error at {source}:{k + 1}: unexpected indentation in mapping")
            if _is_seq_line(stripped):
                return target, k

            kv = _split_yaml_kv(stripped)
            if kv is None:
                raise ValueError(f"YAML syntax error at {source}:{k + 1}: expected 'key: value', got '{stripped}'")
            key, val_str = kv
            if val_str and BLOCK_SCALAR_RE.match(val_str):
                target[key], j = parse_block_scalar(val_str, map_indent, k + 1, k + 1)
            elif val_str:
                target[key] = _parse_yaml_scalar(val_str, k + 1, source)
                j = k + 1
            else:
                target[key], j = parse_node(k + 1, map_indent + 1, allow_zero_seq_at=map_indent)

    # Skip leading blanks/comments and optional document start marker '---'
    first = peek_next_significant(idx)
    if first is None:
        return None
    j0, ind0, stripped0 = first
    if stripped0 == "---" and ind0 == 0:
        idx = j0 + 1
        first = peek_next_significant(idx)
        if first is None:
            return None
        j0, ind0, stripped0 = first
    if stripped0 == "..." and ind0 == 0:
        return None

    value, end_idx = parse_node(j0, ind0, allow_zero_seq_at=ind0)
    tail = peek_next_significant(end_idx)
    if tail is not None:
        tk, tind, tstr = tail
        if tstr == "..." and tind == 0:
            after_end = peek_next_significant(tk + 1)
            if after_end is not None:
                raise ValueError(
                    f"YAML syntax error at {source}:{after_end[0] + 1}: unexpected content after document end '...'"
                )
        else:
            raise ValueError(f"YAML syntax error at {source}:{tk + 1}: unexpected token '{tstr}'")
    return value


def parse_flags_manifest(path: Path) -> dict[str, Any]:
    """Parse JSON or subset YAML feature-flags registry using stdlib only."""
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        if isinstance(data, list):
            return {"flags": data, "tombstoned": []}
        if not isinstance(data, dict):
            raise ValueError("JSON flags manifest must be an object or list of flags")
        return data

    data = parse_yaml_text(text, source=str(path))
    if data is None:
        return {"flags": [], "tombstoned": []}
    if isinstance(data, list):
        return {"flags": data, "tombstoned": []}
    if not isinstance(data, dict):
        raise ValueError(f"YAML flags manifest {path} must be a mapping or list of flags")
    return data


# ---------------------------------------------------------------------------
# Proper SQL state-machine lexer & per-statement Expand-Contract scanner
# ---------------------------------------------------------------------------


@dataclass
class SqlStatement:
    start_line: int
    end_line: int
    sanitized: str
    contract_verified: bool


def lex_sql(sql: str, source: str = "<sql>") -> tuple[str, dict[int, list[tuple[int, str]]]]:
    """Blank -- comments, nested /* */ comments, '...' strings, and $tag$...$tag$ dollar-quoted
    bodies while preserving exact character offsets, newlines, and double-quoted identifiers.
    """
    n = len(sql)
    i = 0
    line = 1
    out: list[str] = []
    line_comments: dict[int, list[tuple[int, str]]] = {}

    while i < n:
        ch = sql[i]

        # Single-line comment: -- ... \n
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            start = i
            while i < n and sql[i] != "\n":
                i += 1
            comment_text = sql[start:i]
            line_comments.setdefault(line, []).append((start, comment_text))
            out.append(" " * (i - start))
            continue

        # Nested block comment: /* ... */
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            depth = 1
            start_line = line
            out.append("  ")
            i += 2
            while i < n and depth > 0:
                if sql[i] == "/" and i + 1 < n and sql[i + 1] == "*":
                    depth += 1
                    out.append("  ")
                    i += 2
                elif sql[i] == "*" and i + 1 < n and sql[i + 1] == "/":
                    depth -= 1
                    out.append("  ")
                    i += 2
                elif sql[i] == "\n":
                    out.append("\n")
                    line += 1
                    i += 1
                else:
                    out.append(" ")
                    i += 1
            if depth != 0:
                raise ValueError(f"SQL lex error in {source}: unclosed block comment starting at line {start_line}")
            continue

        # Dollar-quoted string: $tag$ ... $tag$
        if ch == "$":
            m = re.match(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$", sql[i:])
            if m:
                tag = m.group(0)
                start_line = line
                out.append(" " * len(tag))
                i += len(tag)
                end_idx = sql.find(tag, i)
                if end_idx == -1:
                    raise ValueError(
                        f"SQL lex error in {source}: unclosed dollar-quoted string {tag} starting at line {start_line}"
                    )
                for bch in sql[i:end_idx]:
                    if bch == "\n":
                        out.append("\n")
                        line += 1
                    else:
                        out.append(" ")
                out.append(" " * len(tag))
                i = end_idx + len(tag)
                continue

        # Single-quoted string literal: '...' or E'...'
        is_escape_str = (
            ch in ("E", "e")
            and (i == 0 or not (sql[i - 1].isalnum() or sql[i - 1] in ("_", "$")))
            and i + 1 < n
            and sql[i + 1] == "'"
        )
        if ch == "'" or is_escape_str:
            start_line = line
            if is_escape_str:
                out.append(" ")
                i += 1
            out.append("'")
            i += 1
            closed = False
            while i < n:
                c = sql[i]
                if is_escape_str and c == "\\" and i + 1 < n:
                    nxt = sql[i + 1]
                    out.append(" ")
                    if nxt == "\n":
                        out.append("\n")
                        line += 1
                    else:
                        out.append(" ")
                    i += 2
                    continue
                if c == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append("  ")
                        i += 2
                        continue
                    out.append("'")
                    i += 1
                    closed = True
                    break
                if c == "\n":
                    out.append("\n")
                    line += 1
                else:
                    out.append(" ")
                i += 1
            if not closed:
                raise ValueError(
                    f"SQL lex error in {source}: unclosed single-quoted string starting at line {start_line}"
                )
            continue

        # Double-quoted identifier: "..." (preserve verbatim so identifiers remain intact)
        if ch == '"':
            start_line = line
            out.append(ch)
            i += 1
            closed = False
            while i < n:
                c = sql[i]
                out.append(c)
                if c == "\n":
                    line += 1
                if c == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        out.append('"')
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise ValueError(
                    f"SQL lex error in {source}: unclosed double-quoted identifier starting at line {start_line}"
                )
            continue

        if ch == "\n":
            line += 1
        out.append(ch)
        i += 1

    return "".join(out), line_comments


def split_sql_statements(
    raw_sql: str,
    sanitized_sql: str,
    line_comments: dict[int, list[tuple[int, str]]],
) -> list[SqlStatement]:
    """Split sanitized SQL on top-level semicolons and attach Contract pragmas PER-STATEMENT ONLY."""
    raw_lines = raw_sql.splitlines()
    san_lines = sanitized_sql.splitlines()

    # Collect non-empty raw spans (first_tok_idx, last_tok_idx, start_line, end_line, text)
    spans: list[tuple[int, int, int, int, str]] = []
    n = len(sanitized_sql)
    seg_start = 0
    in_dquote = False
    i = 0

    def record_span(s_idx: int, e_idx: int) -> None:
        seg = sanitized_sql[s_idx:e_idx]
        if not seg.strip():
            return
        lead_ws = len(seg) - len(seg.lstrip())
        first_tok = s_idx + lead_ws
        trimmed = seg.rstrip()
        last_tok = s_idx + len(trimmed)
        start_line = sanitized_sql.count("\n", 0, first_tok) + 1
        end_line = sanitized_sql.count("\n", 0, max(first_tok, last_tok - 1)) + 1
        spans.append((first_tok, last_tok, start_line, end_line, seg.strip()))

    while i < n:
        ch = sanitized_sql[i]
        if ch == '"':
            if in_dquote and i + 1 < n and sanitized_sql[i + 1] == '"':
                i += 2
                continue
            in_dquote = not in_dquote
        elif ch == ";" and not in_dquote:
            record_span(seg_start, i)
            seg_start = i + 1
        i += 1
    if seg_start < n:
        record_span(seg_start, n)

    statements: list[SqlStatement] = []
    prev_end_line = 0
    for idx, (first_tok, _last_tok, start_line, end_line, text) in enumerate(spans):
        next_first_tok = spans[idx + 1][0] if idx + 1 < len(spans) else n + 1
        verified = False

        # 1. Contiguous comment-only block immediately preceding start_line (stops at blank line or code line)
        ln = start_line - 1
        while ln > prev_end_line and ln >= 1:
            if san_lines[ln - 1].strip():
                break
            if not raw_lines[ln - 1].strip():
                break
            for _offset, cmt in line_comments.get(ln, []):
                if CONTRACT_PRAGMA_RE.search(cmt):
                    verified = True
                    break
            if verified:
                break
            ln -= 1

        # 2. Inline comment inside [start_line, end_line] belonging to this statement (before next statement)
        if not verified:
            for ln in range(start_line, end_line + 1):
                for offset, cmt in line_comments.get(ln, []):
                    if first_tok <= offset < next_first_tok and CONTRACT_PRAGMA_RE.search(cmt):
                        verified = True
                        break
                if verified:
                    break

        statements.append(
            SqlStatement(
                start_line=start_line,
                end_line=end_line,
                sanitized=text,
                contract_verified=verified,
            )
        )
        prev_end_line = end_line

    return statements


def _split_alter_actions(body: str) -> list[str]:
    """Split comma-separated ALTER TABLE actions at top-level parenthesis depth 0."""
    actions: list[str] = []
    depth = 0
    in_dquote = False
    in_squote = False
    start = 0
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if in_dquote:
            if ch == '"':
                if i + 1 < n and body[i + 1] == '"':
                    i += 2
                    continue
                in_dquote = False
        elif in_squote:
            if ch == "'":
                if i + 1 < n and body[i + 1] == "'":
                    i += 2
                    continue
                in_squote = False
        else:
            if ch == '"':
                in_dquote = True
            elif ch == "'":
                in_squote = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                part = body[start:i].strip()
                if part:
                    actions.append(part)
                start = i + 1
        i += 1
    tail = body[start:].strip()
    if tail:
        actions.append(tail)
    return actions


def scan_sql_file(sql_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Detect N-1/N+1 breaking DDL hazards across pods (per-statement pragma enforcement)."""
    raw = sql_path.read_text(encoding="utf-8", errors="replace")
    sanitized, line_comments = lex_sql(raw, source=str(sql_path))
    statements = split_sql_statements(raw, sanitized, line_comments)

    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for stmt in statements:
        flat = " ".join(stmt.sanitized.split())
        line = stmt.start_line
        verified = stmt.contract_verified

        # Top-level DROP TABLE
        if re.match(r"^DROP\s+TABLE\b", flat, re.IGNORECASE):
            if not verified:
                blockers.append(
                    {
                        "file": str(sql_path),
                        "line": line,
                        "trap_id": "ops/rollback-schema-lockin",
                        "message": (
                            f"Unguarded DROP TABLE at {sql_path.name}:{line}; defer to Contract phase "
                            "and annotate statement with '-- bstack:expand-contract-verified'."
                        ),
                    }
                )
            continue

        # Top-level TRUNCATE
        if re.match(r"^TRUNCATE\b", flat, re.IGNORECASE):
            if not verified:
                blockers.append(
                    {
                        "file": str(sql_path),
                        "line": line,
                        "trap_id": "ops/rollback-schema-lockin",
                        "message": f"Destructive TRUNCATE detected at {sql_path.name}:{line}; blocks zero-downtime release.",
                    }
                )
            continue

        # Top-level RENAME TABLE (MySQL)
        if re.match(r"^RENAME\s+TABLE\b", flat, re.IGNORECASE):
            if not verified:
                blockers.append(
                    {
                        "file": str(sql_path),
                        "line": line,
                        "trap_id": "ops/rollback-schema-lockin",
                        "message": f"In-place RENAME TABLE at {sql_path.name}:{line}; use Expand->Dual-Write->Cutover->Contract.",
                    }
                )
            continue

        # Top-level CREATE [UNIQUE] INDEX without CONCURRENTLY (never waived by contract pragma)
        if re.match(r"^CREATE\s+(?:UNIQUE\s+)?INDEX\b(?!\s+CONCURRENTLY\b)", flat, re.IGNORECASE):
            blockers.append(
                {
                    "file": str(sql_path),
                    "line": line,
                    "trap_id": "ops/unthrottled-backfill-lock",
                    "message": f"Blocking CREATE INDEX without CONCURRENTLY at {sql_path.name}:{line}.",
                }
            )
            continue

        # Top-level DROP [UNIQUE] INDEX without CONCURRENTLY (never waived by contract pragma)
        if re.match(r"^DROP\s+(?:UNIQUE\s+)?INDEX\b(?!\s+CONCURRENTLY\b)", flat, re.IGNORECASE):
            blockers.append(
                {
                    "file": str(sql_path),
                    "line": line,
                    "trap_id": "ops/unthrottled-backfill-lock",
                    "message": f"Blocking DROP INDEX without CONCURRENTLY at {sql_path.name}:{line}.",
                }
            )
            continue

        # ALTER TABLE inspection (action-by-action)
        m_alter = re.match(
            rf"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{SQL_IDENT_PAT}(?:\.{SQL_IDENT_PAT})?\s+(.+)$",
            flat,
            re.IGNORECASE,
        )
        if m_alter:
            actions = _split_alter_actions(m_alter.group(1))
            for act in actions:
                # DROP [COLUMN] col (with or without COLUMN keyword; ignore DROP CONSTRAINT/INDEX/etc.)
                if re.match(
                    rf"^DROP\s+(?:COLUMN\b|(?!CONSTRAINT\b|INDEX\b|KEY\b|PRIMARY\s+KEY\b|FOREIGN\s+KEY\b|CHECK\b|DEFAULT\b|NOT\s+NULL\b|EXPRESSION\b|IDENTITY\b|PARTITION\b)(?:IF\s+EXISTS\s+)?{SQL_IDENT_PAT})",
                    act,
                    re.IGNORECASE,
                ):
                    if not verified:
                        blockers.append(
                            {
                                "file": str(sql_path),
                                "line": line,
                                "trap_id": "ops/rollback-schema-lockin",
                                "message": (
                                    f"Unguarded DROP COLUMN at {sql_path.name}:{line}; breaks N-1 rollback "
                                    "unless statement is annotated with '-- bstack:expand-contract-verified'."
                                ),
                            }
                        )
                    continue

                # RENAME [COLUMN] col TO new_col / RENAME TO new_table (ignore RENAME CONSTRAINT)
                if re.match(
                    rf"^RENAME\s+(?:COLUMN\b|TO\b|(?!CONSTRAINT\b){SQL_IDENT_PAT}\s+TO\b)",
                    act,
                    re.IGNORECASE,
                ):
                    if not verified:
                        blockers.append(
                            {
                                "file": str(sql_path),
                                "line": line,
                                "trap_id": "ops/rollback-schema-lockin",
                                "message": (
                                    f"In-place RENAME at {sql_path.name}:{line}; "
                                    "use Expand->Dual-Write->Cutover->Contract instead."
                                ),
                            }
                        )
                    continue

                # ALTER [COLUMN] col [SET DATA] TYPE ... (does NOT false-positive on column named 'type')
                if re.match(
                    rf"^ALTER\s+(?:COLUMN\s+{SQL_IDENT_PAT}|(?!COLUMN\b){SQL_IDENT_PAT})\s+(?:SET\s+DATA\s+)?TYPE\b",
                    act,
                    re.IGNORECASE,
                ):
                    if not verified:
                        blockers.append(
                            {
                                "file": str(sql_path),
                                "line": line,
                                "trap_id": "ops/rollback-schema-lockin",
                                "message": (
                                    f"In-place ALTER COLUMN TYPE at {sql_path.name}:{line}; "
                                    "risks table rewrite lock & N-1 incompatibility."
                                ),
                            }
                        )
                    continue

                # ADD [COLUMN] col ... NOT NULL without DEFAULT (excludes ADD CONSTRAINT / CHECK / FOREIGN / etc.)
                if re.match(
                    r"^ADD\s+(?:COLUMN\s+)?(?!CONSTRAINT\b|CHECK\b|FOREIGN\b|PRIMARY\b|UNIQUE\b|EXCLUDE\b|NOT\s+NULL\b)",
                    act,
                    re.IGNORECASE,
                ):
                    if re.search(r"\bNOT\s+NULL\b", act, re.IGNORECASE) and not re.search(
                        r"\b(?:DEFAULT|GENERATED\s+ALWAYS\s+AS)\b", act, re.IGNORECASE
                    ):
                        if not verified:
                            blockers.append(
                                {
                                    "file": str(sql_path),
                                    "line": line,
                                    "trap_id": "ops/rollback-schema-lockin",
                                    "message": (
                                        f"ADD COLUMN NOT NULL without DEFAULT at {sql_path.name}:{line}; "
                                        "N-1 pods omit column on INSERT."
                                    ),
                                }
                            )
                    continue

                # ADD [CONSTRAINT name] (FOREIGN KEY | CHECK) without NOT VALID
                if re.match(
                    rf"^ADD\s+(?:CONSTRAINT\s+{SQL_IDENT_PAT}\s+)?(?:FOREIGN\s+KEY|CHECK)\b",
                    act,
                    re.IGNORECASE,
                ) and not re.search(r"\bNOT\s+VALID\b", act, re.IGNORECASE):
                    warnings.append(
                        {
                            "file": str(sql_path),
                            "line": line,
                            "trap_id": "ops/unthrottled-backfill-lock",
                            "message": f"ADD CONSTRAINT without NOT VALID at {sql_path.name}:{line}; consider two-step VALIDATE.",
                        }
                    )
                    continue

    return blockers, warnings


def parse_iso_date(value: str, field: str, flag_name: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"Invalid ISO date for flag '{flag_name}'.{field}: '{value}'") from exc


def check_flags(flags_file: Path, today: datetime.date) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    manifest = parse_flags_manifest(flags_file)
    raw_flags = manifest.get("flags", [])
    raw_tombstones = manifest.get("tombstoned", [])
    if raw_flags is None:
        raw_flags = []
    if raw_tombstones is None:
        raw_tombstones = []
    if not isinstance(raw_flags, list):
        raise ValueError("'flags' must be a list in flags manifest")
    if not isinstance(raw_tombstones, list):
        raise ValueError("'tombstoned' must be a list in flags manifest")

    tombstone_names: set[str] = set()
    for entry in raw_tombstones:
        if isinstance(entry, dict) and entry.get("name"):
            tombstone_names.add(str(entry["name"]).strip().lower())
        elif isinstance(entry, str) and entry.strip():
            tombstone_names.add(entry.strip().lower())

    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    seen_names: set[str] = set()

    for idx, flag in enumerate(raw_flags):
        if not isinstance(flag, dict):
            blockers.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/combinatorial-flag-explosion",
                    "message": f"Flag entry #{idx} is not a mapping.",
                }
            )
            continue

        name = str(flag.get("name") or "").strip()
        ftype = str(flag.get("type") or "").strip().lower()
        owner = str(flag.get("owner") or "").strip()
        expires_at = flag.get("expires_at")
        created_at = flag.get("created_at")
        cleanup_ticket = flag.get("cleanup_ticket")
        has_fallback = (
            "fallback" in flag
            and flag["fallback"] is not None
            and (not isinstance(flag["fallback"], str) or bool(flag["fallback"].strip()))
        )

        if not name:
            blockers.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/combinatorial-flag-explosion",
                    "message": f"Flag entry #{idx} is missing required 'name'.",
                }
            )
            continue

        norm = name.lower()
        if norm in tombstone_names:
            blockers.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/zombie-flag-reuse",
                    "message": f"Flag '{name}' reuses a tombstoned identifier (Knight Capital invariant violation).",
                }
            )
        if norm in seen_names:
            blockers.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/zombie-flag-reuse",
                    "message": f"Duplicate active flag identifier '{name}'.",
                }
            )
        seen_names.add(norm)

        if ftype not in VALID_FLAG_TYPES:
            blockers.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/combinatorial-flag-explosion",
                    "message": f"Flag '{name}' has invalid type '{ftype}'; expected one of {sorted(VALID_FLAG_TYPES)}.",
                }
            )
        if not owner:
            blockers.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/combinatorial-flag-explosion",
                    "message": f"Flag '{name}' is missing required 'owner'.",
                }
            )
        if not has_fallback:
            blockers.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/combinatorial-flag-explosion",
                    "message": f"Flag '{name}' is missing required safe 'fallback' default.",
                }
            )

        has_expires = expires_at is not None and str(expires_at).strip() != ""
        if ftype in ("release", "experiment") and not has_expires:
            blockers.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/combinatorial-flag-explosion",
                    "message": f"Short-lived {ftype} flag '{name}' is missing required 'expires_at'.",
                }
            )

        # Enforce expiry whenever expires_at is set on ANY flag type (including ops / permission)
        if has_expires:
            exp_date = parse_iso_date(str(expires_at), "expires_at", name)
            if exp_date < today:
                blockers.append(
                    {
                        "check": "flag_hygiene",
                        "trap_id": "ops/combinatorial-flag-explosion",
                        "message": f"Flag '{name}' ({ftype}) expired on {exp_date.isoformat()} (today={today.isoformat()}).",
                    }
                )
            elif (exp_date - today).days <= 3:
                warnings.append(
                    {
                        "check": "flag_hygiene",
                        "trap_id": "ops/combinatorial-flag-explosion",
                        "message": f"Flag '{name}' ({ftype}) expires within 3 days ({exp_date.isoformat()}).",
                    }
                )
            if created_at and ftype in MAX_RECOMMENDED_TTL_DAYS:
                cr_date = parse_iso_date(str(created_at), "created_at", name)
                ttl_days = (exp_date - cr_date).days
                max_ttl = MAX_RECOMMENDED_TTL_DAYS[ftype]
                if ttl_days > max_ttl:
                    warnings.append(
                        {
                            "check": "flag_hygiene",
                            "trap_id": "ops/combinatorial-flag-explosion",
                            "message": f"Flag '{name}' ({ftype}) TTL is {ttl_days}d (exceeds {max_ttl}d guideline).",
                        }
                    )

        if ftype in ("release", "experiment") and not cleanup_ticket:
            warnings.append(
                {
                    "check": "flag_hygiene",
                    "trap_id": "ops/combinatorial-flag-explosion",
                    "message": f"Flag '{name}' ({ftype}) has no 'cleanup_ticket' linked.",
                }
            )

    status = "FAIL" if blockers else ("WARN" if warnings else "PASS")
    check_rec = {
        "id": "flag_hygiene",
        "status": status,
        "details": {
            "flags_file": str(flags_file),
            "today": today.isoformat(),
            "active_flags": len(raw_flags),
            "tombstoned_count": len(tombstone_names),
        },
        "findings": blockers + warnings,
    }
    return check_rec, blockers, warnings


def check_config(
    config_file: Path,
    max_bytes: int,
    prev_bytes: int | None,
    max_shrink_pct: float,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    if not config_file.is_file():
        raise FileNotFoundError(f"Config file not found: {config_file}")
    if max_bytes <= 0:
        raise ValueError(f"--max-config-bytes must be positive, got {max_bytes}")
    if prev_bytes is not None and prev_bytes <= 0:
        raise ValueError(f"--prev-config-bytes must be positive, got {prev_bytes}")
    if not math.isfinite(max_shrink_pct) or max_shrink_pct < 0.0:
        raise ValueError(f"--max-shrink-pct must be a finite number >= 0, got {max_shrink_pct}")

    curr_bytes = config_file.stat().st_size
    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    shrink_pct: float | None = None
    growth_pct: float | None = None
    raw_text = ""

    if curr_bytes == 0:
        blockers.append(
            {
                "check": "config_bounds",
                "trap_id": "ops/poison-pill-unbounded-config",
                "message": f"Config file {config_file.name} is empty (0 bytes); preserve LKG config.",
            }
        )
    else:
        raw_text = config_file.read_text(encoding="utf-8", errors="replace")
        if not raw_text.strip():
            blockers.append(
                {
                    "check": "config_bounds",
                    "trap_id": "ops/poison-pill-unbounded-config",
                    "message": f"Config file {config_file.name} contains only whitespace; preserve LKG config.",
                }
            )

    if curr_bytes > max_bytes:
        blockers.append(
            {
                "check": "config_bounds",
                "trap_id": "ops/poison-pill-unbounded-config",
                "message": (
                    f"Config file {config_file.name} size ({curr_bytes} bytes) exceeds hard ceiling "
                    f"({max_bytes} bytes); halt push and preserve LKG."
                ),
            }
        )
    if prev_bytes is not None:
        shrink_pct = round(((prev_bytes - curr_bytes) / prev_bytes) * 100.0, 2)
        growth_pct = round(((curr_bytes - prev_bytes) / prev_bytes) * 100.0, 2)
        if shrink_pct > max_shrink_pct:
            blockers.append(
                {
                    "check": "config_bounds",
                    "trap_id": "ops/poison-pill-unbounded-config",
                    "message": (
                        f"Config file {config_file.name} shrank by {shrink_pct}% "
                        f"({prev_bytes} -> {curr_bytes} bytes, limit {max_shrink_pct}%); possible truncation."
                    ),
                }
            )
        elif growth_pct >= 100.0 and curr_bytes <= max_bytes:
            warnings.append(
                {
                    "check": "config_bounds",
                    "trap_id": "ops/poison-pill-unbounded-config",
                    "message": (
                        f"Config file {config_file.name} grew by {growth_pct}% "
                        f"({prev_bytes} -> {curr_bytes} bytes); audit for duplicate generation."
                    ),
                }
            )

    suffix = config_file.suffix.lower()
    if suffix == ".json" and raw_text.strip():
        try:
            parsed = json.loads(raw_text)
            if parsed in ({}, [], None, ""):
                blockers.append(
                    {
                        "check": "config_bounds",
                        "trap_id": "ops/poison-pill-unbounded-config",
                        "message": f"JSON config {config_file.name} is an empty/null container; preserve LKG.",
                    }
                )
        except json.JSONDecodeError as exc:
            blockers.append(
                {
                    "check": "config_bounds",
                    "trap_id": "ops/poison-pill-unbounded-config",
                    "message": f"Invalid JSON syntax in {config_file.name}: {exc.msg}",
                }
            )
    elif suffix in (".yaml", ".yml") and raw_text.strip():
        try:
            parsed_yaml = parse_yaml_text(raw_text, source=config_file.name)
            if parsed_yaml in ({}, [], None, ""):
                blockers.append(
                    {
                        "check": "config_bounds",
                        "trap_id": "ops/poison-pill-unbounded-config",
                        "message": f"YAML config {config_file.name} is an empty/null container; preserve LKG.",
                    }
                )
        except ValueError as exc:
            blockers.append(
                {
                    "check": "config_bounds",
                    "trap_id": "ops/poison-pill-unbounded-config",
                    "message": f"Invalid YAML syntax in {config_file.name}: {exc}",
                }
            )

    status = "FAIL" if blockers else ("WARN" if warnings else "PASS")
    check_rec = {
        "id": "config_bounds",
        "status": status,
        "details": {
            "config_file": str(config_file),
            "bytes": curr_bytes,
            "max_config_bytes": max_bytes,
            "prev_config_bytes": prev_bytes,
            "shrink_pct": shrink_pct,
            "growth_pct": growth_pct,
        },
        "findings": blockers + warnings,
    }
    return check_rec, blockers, warnings


def is_ignored_diff_file(rel_path: str) -> bool:
    name = Path(rel_path).name.lower()
    return name in LOCKFILE_NAMES or name.endswith(LOCKFILE_SUFFIXES)


def _count_text_lines(path: Path) -> int:
    data = path.read_bytes()
    if b"\x00" in data:
        return 0
    return len(data.splitlines())


def _collect_untracked_files(repo_root: Path) -> list[str]:
    rc, out, _ = run_git(repo_root, ["-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"])
    if rc != 0:
        return []
    return [unquote_git_path(ln) for ln in out.splitlines() if ln.strip()]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=(__doc__ or "").replace("%", "%%"),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--cwd", type=Path, default=Path.cwd(), help="Target repository or working directory.")
    ap.add_argument("--base-ref", default=None, help="Git base ref for LOC diff and changed SQL detection.")
    ap.add_argument("--qa-fingerprint", default=None, help="Expected qa-verify fingerprint (<head>:<hash> or <hash>).")
    ap.add_argument("--allow-dirty", action="store_true", help="Allow dirty git working tree without blocking.")
    ap.add_argument("--loc-warn", type=int, default=400, help="DORA small-batch WARN LOC threshold (default: 400).")
    ap.add_argument("--loc-block", type=int, default=1000, help="DORA small-batch NO-GO LOC threshold (default: 1000).")
    ap.add_argument("--sql-dir", type=Path, default=None, help="SQL file or directory to lint for breaking DDL.")
    ap.add_argument("--flags-file", type=Path, default=None, help="Feature flags registry (.yaml/.yml/.json).")
    ap.add_argument("--today", default=None, help="Override current date (YYYY-MM-DD) for deterministic TTL checks.")
    ap.add_argument("--config-file", type=Path, default=None, help="Config/policy artifact to validate size & shrinkage.")
    ap.add_argument("--max-config-bytes", type=int, default=524288, help="Max allowed config size in bytes (default: 524288).")
    ap.add_argument("--prev-config-bytes", type=int, default=None, help="Previous LKG config size in bytes for shrinkage check.")
    ap.add_argument("--max-shrink-pct", type=float, default=20.0, help="Max allowed config shrinkage %% (default: 20.0).")
    ap.add_argument("--rollback-ref", default=None, help="Git tag or commit SHA to verify as Last-Known-Good rollback target.")

    try:
        args = ap.parse_args()
        cwd = args.cwd.resolve()
        if not cwd.exists():
            raise FileNotFoundError(f"--cwd does not exist: {cwd}")
        if args.loc_warn < 0 or args.loc_block < 0 or args.loc_warn > args.loc_block:
            raise ValueError("--loc-warn and --loc-block must be >= 0 with --loc-warn <= --loc-block")
        if not math.isfinite(args.max_shrink_pct) or args.max_shrink_pct < 0.0:
            raise ValueError(f"--max-shrink-pct must be a finite number >= 0, got {args.max_shrink_pct}")

        today = datetime.date.fromisoformat(args.today) if args.today else datetime.date.today()

        git_present = is_git_repo(cwd)
        git_required = bool(args.qa_fingerprint or args.base_ref or args.rollback_ref)
        if not git_present and git_required:
            raise RuntimeError(f"--cwd is not a git repository (or git binary unavailable): {cwd}")

        git_has_commits = has_head_commit(cwd) if git_present else False
        if git_present and not git_has_commits and git_required:
            raise RuntimeError(f"Git repository has no commits yet (unborn HEAD): {cwd}")

        checks: list[dict[str, Any]] = []
        blockers: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        diff_sql_files: list[Path] = []

        # 1. Git cleanliness + QA fingerprint parity
        if git_present and git_has_commits:
            repo_root = get_repo_root(cwd)
            fp_info = compute_qa_fingerprint(cwd, repo_root)
            fp_blockers: list[dict[str, Any]] = []
            fp_warnings: list[dict[str, Any]] = []

            if fp_info["dirty"] and not args.allow_dirty:
                fp_blockers.append(
                    {
                        "check": "qa_fingerprint_and_tree",
                        "trap_id": "ops/qa-fingerprint-drift",
                        "message": f"Working tree has {fp_info['changed_entries']} uncommitted change(s); commit or pass --allow-dirty.",
                    }
                )

            fp_match: bool | None = None
            if args.qa_fingerprint:
                fp_match = args.qa_fingerprint in (fp_info["fingerprint"], fp_info["diff_hash"])
                if not fp_match:
                    fp_blockers.append(
                        {
                            "check": "qa_fingerprint_and_tree",
                            "trap_id": "ops/qa-fingerprint-drift",
                            "message": (
                                f"QA fingerprint drift: expected '{args.qa_fingerprint}', "
                                f"computed '{fp_info['fingerprint']}'. Re-run qa-verify."
                            ),
                        }
                    )

            checks.append(
                {
                    "id": "qa_fingerprint_and_tree",
                    "status": "FAIL" if fp_blockers else "PASS",
                    "details": {
                        "head": fp_info["head"],
                        "dirty": fp_info["dirty"],
                        "computed_fingerprint": fp_info["fingerprint"],
                        "expected_fingerprint": args.qa_fingerprint,
                        "fingerprint_match": fp_match,
                    },
                    "findings": fp_blockers + fp_warnings,
                }
            )
            blockers.extend(fp_blockers)
            warnings.extend(fp_warnings)

            # 2. DORA Small-Batch LOC Guard (three-dot branch diff + --no-renames + dirty working tree when --allow-dirty)
            resolved_base = args.base_ref
            if resolved_base is None:
                rc_prev, _, _ = run_git(repo_root, ["rev-parse", "--verify", "HEAD~1^{commit}"])
                if rc_prev == 0:
                    resolved_base = "HEAD~1"

            include_working_tree = bool(fp_info["dirty"] and args.allow_dirty)

            if resolved_base is not None:
                rc_mb, mb_out, err_mb = run_git(repo_root, ["merge-base", resolved_base, "HEAD"])
                if rc_mb != 0:
                    raise RuntimeError(
                        err_mb.strip() or f"Failed git merge-base between '{resolved_base}' and HEAD"
                    )
                merge_base = mb_out.strip()

                if include_working_tree:
                    diff_args = ["-c", "core.quotepath=false", "diff", "--no-renames", "--numstat", merge_base]
                else:
                    diff_args = [
                        "-c",
                        "core.quotepath=false",
                        "diff",
                        "--no-renames",
                        "--numstat",
                        f"{resolved_base}...HEAD",
                    ]

                rc_diff, numstat, err_diff = run_git(repo_root, diff_args)
                if rc_diff != 0:
                    raise RuntimeError(err_diff.strip() or f"Failed git diff against base ref '{resolved_base}'")

                added_total = 0
                deleted_total = 0
                counted_files = 0
                for line in numstat.splitlines():
                    parts = line.split("\t")
                    if len(parts) < 3:
                        continue
                    add_s, del_s, rel = parts[0], parts[1], parts[2].strip()
                    if rel.lower().endswith(".sql"):
                        cand = repo_root / rel
                        if cand.is_file():
                            diff_sql_files.append(cand)
                    if is_ignored_diff_file(rel):
                        continue
                    counted_files += 1
                    if add_s.isdigit():
                        added_total += int(add_s)
                    if del_s.isdigit():
                        deleted_total += int(del_s)

                if include_working_tree:
                    for rel in _collect_untracked_files(repo_root):
                        cand = repo_root / rel
                        if not cand.is_file():
                            continue
                        if rel.lower().endswith(".sql"):
                            diff_sql_files.append(cand)
                        if not is_ignored_diff_file(rel):
                            counted_files += 1
                            added_total += _count_text_lines(cand)

                loc_delta = added_total + deleted_total
                b_blockers: list[dict[str, Any]] = []
                b_warnings: list[dict[str, Any]] = []
                if loc_delta > args.loc_block:
                    b_blockers.append(
                        {
                            "check": "dora_batch_size",
                            "trap_id": "ops/big-bang-ai-batch",
                            "message": (
                                f"Batch size {loc_delta} LOC exceeds hard block threshold ({args.loc_block} LOC); "
                                "slice into smaller flaggable releases."
                            ),
                        }
                    )
                elif loc_delta > args.loc_warn:
                    b_warnings.append(
                        {
                            "check": "dora_batch_size",
                            "trap_id": "ops/big-bang-ai-batch",
                            "message": (
                                f"Batch size {loc_delta} LOC exceeds small-batch guideline ({args.loc_warn} LOC); "
                                "tighten canary soak or split diff."
                            ),
                        }
                    )
                checks.append(
                    {
                        "id": "dora_batch_size",
                        "status": "FAIL" if b_blockers else ("WARN" if b_warnings else "PASS"),
                        "details": {
                            "base_ref": resolved_base,
                            "merge_base": merge_base[:12],
                            "included_working_tree": include_working_tree,
                            "files_changed": counted_files,
                            "added": added_total,
                            "deleted": deleted_total,
                            "loc_delta": loc_delta,
                            "loc_warn": args.loc_warn,
                            "loc_block": args.loc_block,
                        },
                        "findings": b_blockers + b_warnings,
                    }
                )
                blockers.extend(b_blockers)
                warnings.extend(b_warnings)
            else:
                if include_working_tree:
                    rc_wt, wt_numstat, _ = run_git(
                        repo_root, ["-c", "core.quotepath=false", "diff", "--no-renames", "--numstat", "HEAD"]
                    )
                    if rc_wt == 0:
                        for line in wt_numstat.splitlines():
                            parts = line.split("\t")
                            if len(parts) >= 3 and parts[2].strip().lower().endswith(".sql"):
                                cand = repo_root / parts[2].strip()
                                if cand.is_file():
                                    diff_sql_files.append(cand)
                    for rel in _collect_untracked_files(repo_root):
                        if rel.lower().endswith(".sql"):
                            cand = repo_root / rel
                            if cand.is_file():
                                diff_sql_files.append(cand)
                checks.append(
                    {
                        "id": "dora_batch_size",
                        "status": "SKIP",
                        "details": {"reason": "No --base-ref provided and single-commit repository."},
                        "findings": [],
                    }
                )

            # 3. Rollback ref verification
            if args.rollback_ref:
                rc_rb, rb_sha_out, _ = run_git(repo_root, ["rev-parse", "--verify", f"{args.rollback_ref}^{{commit}}"])
                _, head_full_out, _ = run_git(repo_root, ["rev-parse", "HEAD"])
                rb_blockers: list[dict[str, Any]] = []
                rb_warnings: list[dict[str, Any]] = []
                rb_sha = rb_sha_out.strip() if rc_rb == 0 else None
                if rc_rb != 0:
                    rb_blockers.append(
                        {
                            "check": "rollback_ref",
                            "trap_id": "ops/untested-rollback-path",
                            "message": f"Rollback ref '{args.rollback_ref}' does not resolve to a valid git commit.",
                        }
                    )
                elif rb_sha == head_full_out.strip():
                    rb_warnings.append(
                        {
                            "check": "rollback_ref",
                            "trap_id": "ops/untested-rollback-path",
                            "message": f"Rollback ref '{args.rollback_ref}' points to HEAD; point to prior Last-Known-Good commit.",
                        }
                    )
                checks.append(
                    {
                        "id": "rollback_ref",
                        "status": "FAIL" if rb_blockers else ("WARN" if rb_warnings else "PASS"),
                        "details": {"rollback_ref": args.rollback_ref, "resolved_sha": rb_sha},
                        "findings": rb_blockers + rb_warnings,
                    }
                )
                blockers.extend(rb_blockers)
                warnings.extend(rb_warnings)
        elif git_present and not git_has_commits:
            checks.append(
                {
                    "id": "qa_fingerprint_and_tree",
                    "status": "SKIP",
                    "details": {"reason": "Git repository has no commits yet (unborn HEAD)."},
                    "findings": [],
                }
            )
        else:
            checks.append(
                {
                    "id": "qa_fingerprint_and_tree",
                    "status": "SKIP",
                    "details": {"reason": "Directory is not a git repository (or git binary unavailable)."},
                    "findings": [],
                }
            )

        # 4. N-1/N+1 SQL DDL Expand-Contract scan
        sql_targets: list[Path] = []
        if args.sql_dir is not None:
            sql_path = args.sql_dir if args.sql_dir.is_absolute() else (cwd / args.sql_dir)
            if not sql_path.exists():
                raise FileNotFoundError(f"--sql-dir path not found: {sql_path}")
            if sql_path.is_file():
                sql_targets = [sql_path]
            else:
                sql_targets = sorted(sql_path.rglob("*.sql"))
        elif diff_sql_files:
            sql_targets = sorted(set(diff_sql_files))

        if sql_targets or args.sql_dir is not None:
            sql_blockers: list[dict[str, Any]] = []
            sql_warnings: list[dict[str, Any]] = []
            for sp in sql_targets:
                sb, sw = scan_sql_file(sp)
                for item in sb:
                    sql_blockers.append({"check": "migration_expand_contract", **item})
                for item in sw:
                    sql_warnings.append({"check": "migration_expand_contract", **item})
            checks.append(
                {
                    "id": "migration_expand_contract",
                    "status": "FAIL" if sql_blockers else ("WARN" if sql_warnings else "PASS"),
                    "details": {"files_scanned": len(sql_targets)},
                    "findings": sql_blockers + sql_warnings,
                }
            )
            blockers.extend(sql_blockers)
            warnings.extend(sql_warnings)

        # 5. Feature-flag TTL & Tombstone registry check
        if args.flags_file is not None:
            ff_path = args.flags_file if args.flags_file.is_absolute() else (cwd / args.flags_file)
            if not ff_path.is_file():
                raise FileNotFoundError(f"--flags-file not found: {ff_path}")
            f_check, f_blockers, f_warnings = check_flags(ff_path, today)
            checks.append(f_check)
            blockers.extend(f_blockers)
            warnings.extend(f_warnings)

        # 6. Config poison-pill size & shrinkage check
        if args.config_file is not None:
            cfg_path = args.config_file if args.config_file.is_absolute() else (cwd / args.config_file)
            c_check, c_blockers, c_warnings = check_config(
                cfg_path, args.max_config_bytes, args.prev_config_bytes, args.max_shrink_pct
            )
            checks.append(c_check)
            blockers.extend(c_blockers)
            warnings.extend(c_warnings)

        if blockers:
            verdict = "NO-GO"
            exit_code = 1
        elif warnings:
            verdict = "CAUTION"
            exit_code = 0
        else:
            verdict = "GO"
            exit_code = 0

        summary = {
            "passed": sum(1 for c in checks if c["status"] == "PASS"),
            "warned": sum(1 for c in checks if c["status"] == "WARN"),
            "failed": sum(1 for c in checks if c["status"] == "FAIL"),
            "skipped": sum(1 for c in checks if c["status"] == "SKIP"),
        }

        payload = {
            "verdict": verdict,
            "checks": checks,
            "blockers": blockers,
            "warnings": warnings,
            "summary": summary,
        }
        print(json.dumps(payload, indent=2, allow_nan=False))
        return exit_code

    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    except Exception as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}, indent=2, allow_nan=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
