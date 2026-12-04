#!/usr/bin/env python3
"""PostgreSQL 11-18 Zero-Downtime DDL Migration Linter (PG001-PG010).

Zero external dependencies (Python 3 stdlib only).
Emits structured JSON to stdout (or human-readable text with --format text).
Exit codes:
  0 = zero ERROR findings (and zero WARNING findings when --strict is set)
  1 = one or more blocking findings
  2 = CLI usage, file-not-found, or SQL lex/parse error (fail-closed)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

TOOL_NAME = "migration_lock_lint"
TOOL_VERSION = "1.1.0"

VOLATILE_DEFAULT_RE = re.compile(
    r"\b(?:random|gen_random_uuid|uuid_generate_v[14]|uuid_generate_v1mc|clock_timestamp|timeofday|nextval)\s*\(",
    re.IGNORECASE,
)

ZERO_TIMEOUT_RE = re.compile(
    r"^0+(?:\.0+)?\s*(?:us|ms|s|min|h|d)?$",
    re.IGNORECASE,
)

IGNORE_DIRECTIVE_RE = re.compile(
    r"--\s*(?:be-lint|bstack):ignore\s+([A-Z0-9_,\s]+)",
    re.IGNORECASE,
)

EXP_CONTRACT_MARKER = "bstack:expand-contract-verified"
EXP_CONTRACT_MARKERS = (
    "bstack:expand-contract-verified",
    "ship-ops:contract-verified",
)
NN_CHECK_MARKER = "bstack:not-null-check-validated"
TYPE_WIDEN_MARKER = "bstack:type-widening-verified"


@dataclass
class Finding:
    rule_id: str
    severity: str  # ERROR | WARNING
    file: str
    line: int
    message: str
    fix: str


@dataclass
class Statement:
    start_line: int
    end_line: int
    sanitized: str
    raw: str
    markers: Set[str]
    ignored_rules: Set[str]


class SqlLexError(Exception):
    pass


def normalize_ident(name: str) -> str:
    """Normalize optional schema-qualified SQL identifier to lowercase bare name."""
    cleaned = name.strip().strip('"').strip()
    if "." in cleaned:
        cleaned = cleaned.split(".")[-1].strip().strip('"')
    return cleaned.lower()


def _is_ident_char(ch: str) -> bool:
    return ch.isalnum() or ch in ("_", "$")


def lex_and_strip_sql(sql: str) -> Tuple[str, List[Tuple[int, int, int, str]]]:
    """Strip comments, string literals, and $tag$ dollar-quoted bodies while preserving newlines.

    Returns (sanitized_sql, line_comments) where each line_comment is (line, start_idx, end_idx, text).
    """
    n = len(sql)
    i = 0
    line = 1
    out: List[str] = []
    line_comments: List[Tuple[int, int, int, str]] = []

    while i < n:
        ch = sql[i]

        # Single-line comment: -- ... \n
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            start = i
            while i < n and sql[i] != "\n":
                i += 1
            comment_text = sql[start:i]
            line_comments.append((line, start, i, comment_text))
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
                raise SqlLexError(f"Unclosed block comment starting at line {start_line}")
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
                    raise SqlLexError(f"Unclosed dollar-quoted block {tag} starting at line {start_line}")
                body = sql[i:end_idx]
                for bch in body:
                    if bch == "\n":
                        out.append("\n")
                        line += 1
                    else:
                        out.append(" ")
                out.append(" " * len(tag))
                i = end_idx + len(tag)
                continue

        # Single-quoted string literal: '...' (with '' or standalone E'...' backslash escapes)
        is_escape_prefix = (
            ch in ("E", "e")
            and i + 1 < n
            and sql[i + 1] == "'"
            and (i == 0 or not _is_ident_char(sql[i - 1]))
        )
        if ch == "'" or is_escape_prefix:
            is_escape = is_escape_prefix
            start_line = line
            if is_escape:
                out.append(" ")
                i += 1
            out.append("'")
            i += 1
            closed = False
            while i < n:
                c = sql[i]
                if is_escape and c == "\\" and i + 1 < n:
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
                raise SqlLexError(f"Unclosed single-quoted string starting at line {start_line}")
            continue

        # Double-quoted identifier: "..." (preserve text so identifiers remain intact)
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
                raise SqlLexError(f"Unclosed double-quoted identifier starting at line {start_line}")
            continue

        if ch == "\n":
            line += 1
        out.append(ch)
        i += 1

    return "".join(out), line_comments


def _strip_sql_comments_only(sql: str) -> str:
    """Strip -- and nested /* */ comments while preserving string literals and identifiers."""
    n = len(sql)
    i = 0
    out: List[str] = []

    while i < n:
        ch = sql[i]

        # Single-line comment
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            start = i
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" " * (i - start))
            continue

        # Nested block comment
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            depth = 1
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
                    i += 1
                else:
                    out.append(" ")
                    i += 1
            continue

        # Dollar-quoted string (preserve verbatim)
        if ch == "$":
            m = re.match(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$", sql[i:])
            if m:
                tag = m.group(0)
                end_idx = sql.find(tag, i + len(tag))
                if end_idx != -1:
                    out.append(sql[i : end_idx + len(tag)])
                    i = end_idx + len(tag)
                    continue

        # Single-quoted string (preserve verbatim)
        is_escape_prefix = (
            ch in ("E", "e")
            and i + 1 < n
            and sql[i + 1] == "'"
            and (i == 0 or not _is_ident_char(sql[i - 1]))
        )
        if ch == "'" or is_escape_prefix:
            is_escape = is_escape_prefix
            if is_escape:
                out.append(ch)
                i += 1
            out.append("'")
            i += 1
            while i < n:
                c = sql[i]
                if is_escape and c == "\\" and i + 1 < n:
                    out.append(sql[i : i + 2])
                    i += 2
                    continue
                out.append(c)
                if c == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append("'")
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue

        # Double-quoted identifier (preserve verbatim)
        if ch == '"':
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                out.append(c)
                if c == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        out.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def split_statements(
    raw_sql: str,
    sanitized_sql: str,
    line_comments: List[Tuple[int, int, int, str]],
) -> List[Statement]:
    """Split sanitized SQL on semicolons while scoping comments and inline pragmas cleanly."""
    statements: List[Statement] = []
    n = len(sanitized_sql)
    seg_start = 0
    c_idx = 0
    c_len = len(line_comments)

    def _consume_comment(cmt: str, markers: Set[str], ignored: Set[str]) -> None:
        low = cmt.lower()
        if any(mk in low for mk in EXP_CONTRACT_MARKERS):
            markers.add(EXP_CONTRACT_MARKER)
        if NN_CHECK_MARKER in low:
            markers.add(NN_CHECK_MARKER)
        if TYPE_WIDEN_MARKER in low:
            markers.add(TYPE_WIDEN_MARKER)
        for m in IGNORE_DIRECTIVE_RE.finditer(cmt):
            for tok in re.split(r"[\s,]+", m.group(1).strip()):
                if tok:
                    ignored.add(tok.upper())

    def emit_segment(s_idx: int, e_idx: int) -> None:
        nonlocal c_idx
        san_seg = sanitized_sql[s_idx:e_idx]
        if not san_seg.strip():
            # Advance past comments before an empty semicolon so they do not bleed forward
            while c_idx < c_len and line_comments[c_idx][1] < e_idx:
                c_idx += 1
            return
        raw_seg = raw_sql[s_idx:e_idx]
        lead_ws_len = len(san_seg) - len(san_seg.lstrip())
        start_line = sanitized_sql.count("\n", 0, s_idx + lead_ws_len) + 1
        trail_trim = san_seg.rstrip()
        end_line = sanitized_sql.count("\n", 0, s_idx + len(trail_trim)) + 1

        markers: Set[str] = set()
        ignored: Set[str] = set()

        # Consume comments occurring before or within this statement
        while c_idx < c_len and line_comments[c_idx][1] < e_idx:
            _consume_comment(line_comments[c_idx][3], markers, ignored)
            c_idx += 1

        # Consume trailing inline comment(s) on the same line after ';' ONLY if no other SQL token intervenes
        if e_idx < n:
            while c_idx < c_len:
                _, c_start, _, c_text = line_comments[c_idx]
                between = sanitized_sql[e_idx + 1 : c_start]
                if "\n" not in between and between.strip() == "":
                    _consume_comment(c_text, markers, ignored)
                    c_idx += 1
                else:
                    break

        statements.append(
            Statement(
                start_line=start_line,
                end_line=end_line,
                sanitized=san_seg.strip(),
                raw=raw_seg.strip(),
                markers=markers,
                ignored_rules=ignored,
            )
        )

    for idx, ch in enumerate(sanitized_sql):
        if ch == ";":
            emit_segment(seg_start, idx)
            seg_start = idx + 1
    if seg_start < n:
        emit_segment(seg_start, n)

    return statements


def _is_nonzero_timeout(raw_stmt: str) -> bool:
    """Return True if SET [LOCAL|SESSION] lock_timeout assigns a non-zero timeout."""
    cleaned = _strip_sql_comments_only(raw_stmt)
    m = re.search(
        r"\bSET\s+(?:LOCAL\s+|SESSION\s+)?lock_timeout\s*(?:=|TO)\s*('([^']*)'|\"([^\"]*)\"|([^\s;]+))",
        cleaned,
        re.IGNORECASE,
    )
    if not m:
        return False
    val = (m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else (m.group(4) or ""))).strip().lower()
    if not val or val == "default" or ZERO_TIMEOUT_RE.match(val):
        return False
    return True


def _split_alter_actions(body: str) -> List[str]:
    """Split comma-separated ALTER TABLE actions at top-level parenthesis depth 0."""
    actions: List[str] = []
    depth = 0
    in_dquote = False
    start = 0
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == '"':
            if in_dquote and i + 1 < n and body[i + 1] == '"':
                i += 2
                continue
            in_dquote = not in_dquote
        elif not in_dquote:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth = max(0, depth - 1)
            elif ch == "," and depth == 0:
                actions.append(body[start:i].strip())
                start = i + 1
        i += 1
    tail = body[start:].strip()
    if tail:
        actions.append(tail)
    return actions


def lint_sql_file(path: Path, pg_version: int, global_ignore: Set[str]) -> List[Finding]:
    raw_sql = path.read_text(encoding="utf-8")
    sanitized_sql, line_comments = lex_and_strip_sql(raw_sql)
    stmts = split_statements(raw_sql, sanitized_sql, line_comments)

    findings: List[Finding] = []
    file_str = str(path)

    in_txn = False
    session_lock_timeout = False
    txn_lock_timeout = False
    implicit_local_lock_timeout = False

    # Track PG 12-17 non-blocking CHECK (col IS NOT NULL) NOT VALID -> VALIDATE -> SET NOT NULL
    # (table_norm, constraint_norm) -> col_norm
    nn_check_constraints: Dict[Tuple[str, str], str] = {}
    validated_nn_cols: Set[Tuple[str, str]] = set()
    # Track constraints added NOT VALID inside the current open transaction (cannot VALIDATE in same txn)
    tx_not_valid_constraints: Set[Tuple[str, str]] = set()

    def add_finding(rule_id: str, severity: str, line: int, message: str, fix: str, stmt: Statement) -> None:
        if rule_id in global_ignore or rule_id in stmt.ignored_rules:
            return
        findings.append(
            Finding(
                rule_id=rule_id,
                severity=severity,
                file=file_str,
                line=line,
                message=message,
                fix=fix,
            )
        )

    def has_lock_timeout(require_session_if_autocommit: bool = False) -> bool:
        if in_txn:
            return txn_lock_timeout or session_lock_timeout
        if require_session_if_autocommit:
            return session_lock_timeout
        return session_lock_timeout or implicit_local_lock_timeout

    for stmt in stmts:
        s = stmt.sanitized
        raw = stmt.raw

        # Transaction boundary state transitions
        if re.match(r"^(?:BEGIN(?:\s+(?:WORK|TRANSACTION))?|START\s+TRANSACTION)\b", s, re.IGNORECASE):
            in_txn = True
            txn_lock_timeout = False
            implicit_local_lock_timeout = False
            tx_not_valid_constraints.clear()
            continue

        if re.match(r"^(?:COMMIT|END|ROLLBACK|ABORT)(?:\s+(?:WORK|TRANSACTION))?\b", s, re.IGNORECASE):
            in_txn = False
            txn_lock_timeout = False
            implicit_local_lock_timeout = False
            tx_not_valid_constraints.clear()
            continue

        # RESET lock_timeout / RESET ALL
        if re.match(r"^RESET\s+(?:lock_timeout|ALL)\b", s, re.IGNORECASE):
            session_lock_timeout = False
            txn_lock_timeout = False
            implicit_local_lock_timeout = False
            continue

        # SET [LOCAL|SESSION] lock_timeout
        m_set_lt = re.match(r"^SET\s+(LOCAL\s+|SESSION\s+)?lock_timeout\b", s, re.IGNORECASE)
        if m_set_lt:
            is_local = bool(m_set_lt.group(1) and m_set_lt.group(1).strip().upper() == "LOCAL")
            nonzero = _is_nonzero_timeout(raw)
            if is_local:
                if in_txn:
                    txn_lock_timeout = nonzero
                else:
                    implicit_local_lock_timeout = nonzero
            else:
                session_lock_timeout = nonzero
            continue

        # PG009: VACUUM FULL / CLUSTER / LOCK [TABLE]
        if re.match(r"^VACUUM\s+(?:\([^)]*\bFULL\b[^)]*\)|FULL\b)", s, re.IGNORECASE):
            add_finding(
                "PG009",
                "ERROR",
                stmt.start_line,
                "VACUUM FULL acquires ACCESS EXCLUSIVE lock and rewrites the entire table.",
                "Remove VACUUM FULL from online migrations; use pg_repack or online table partitioning.",
                stmt,
            )
            continue

        if re.match(r"^CLUSTER\b", s, re.IGNORECASE):
            add_finding(
                "PG009",
                "ERROR",
                stmt.start_line,
                "CLUSTER acquires ACCESS EXCLUSIVE lock and rewrites the entire table.",
                "Remove CLUSTER from online migrations; use pg_repack instead.",
                stmt,
            )
            continue

        if re.match(r"^LOCK\s+(?:TABLE\s+)?", s, re.IGNORECASE):
            add_finding(
                "PG009",
                "ERROR",
                stmt.start_line,
                "Explicit LOCK TABLE blocks concurrent production reads/writes.",
                "Remove explicit LOCK TABLE or replace with bounded row-level locking outside migrations.",
                stmt,
            )
            continue

        # PG003: CONCURRENTLY inside explicit BEGIN..COMMIT
        if re.search(r"\bCONCURRENTLY\b", s, re.IGNORECASE) and in_txn:
            add_finding(
                "PG003",
                "ERROR",
                stmt.start_line,
                "CONCURRENTLY cannot execute inside an explicit BEGIN..COMMIT transaction block (runtime PostgreSQL failure).",
                "Move CREATE/DROP/REINDEX CONCURRENTLY outside BEGIN..COMMIT (e.g., separate autocommit step).",
                stmt,
            )

        # CREATE [UNIQUE] INDEX -> PG001 + PG002
        if re.match(r"^CREATE\s+(?:UNIQUE\s+)?INDEX\b", s, re.IGNORECASE):
            is_conc = bool(re.search(r"^CREATE\s+(?:UNIQUE\s+)?INDEX\s+CONCURRENTLY\b", s, re.IGNORECASE))
            if not has_lock_timeout(require_session_if_autocommit=is_conc):
                msg = (
                    "SET LOCAL lock_timeout is ignored outside a transaction block and cannot protect CREATE INDEX CONCURRENTLY."
                    if (is_conc and not in_txn and implicit_local_lock_timeout)
                    else "Missing lock_timeout before CREATE INDEX."
                )
                add_finding(
                    "PG001",
                    "ERROR",
                    stmt.start_line,
                    msg,
                    "Set session-level SET lock_timeout = '2s'; before running CREATE INDEX CONCURRENTLY.",
                    stmt,
                )
            if not is_conc:
                add_finding(
                    "PG002",
                    "ERROR",
                    stmt.start_line,
                    "CREATE INDEX without CONCURRENTLY acquires SHARE lock and blocks all writes.",
                    "Use CREATE [UNIQUE] INDEX CONCURRENTLY IF NOT EXISTS outside a transaction block.",
                    stmt,
                )
            continue

        # DROP INDEX -> PG001 + PG002
        if re.match(r"^DROP\s+INDEX\b", s, re.IGNORECASE):
            is_conc = bool(re.search(r"^DROP\s+INDEX\s+CONCURRENTLY\b", s, re.IGNORECASE))
            if not has_lock_timeout(require_session_if_autocommit=is_conc):
                msg = (
                    "SET LOCAL lock_timeout is ignored outside a transaction block and cannot protect DROP INDEX CONCURRENTLY."
                    if (is_conc and not in_txn and implicit_local_lock_timeout)
                    else "Missing lock_timeout before DROP INDEX."
                )
                add_finding(
                    "PG001",
                    "ERROR",
                    stmt.start_line,
                    msg,
                    "Set session-level SET lock_timeout = '2s'; before running DROP INDEX CONCURRENTLY.",
                    stmt,
                )
            if not is_conc:
                add_finding(
                    "PG002",
                    "ERROR",
                    stmt.start_line,
                    "DROP INDEX without CONCURRENTLY acquires ACCESS EXCLUSIVE lock blocking all queries.",
                    "Use DROP INDEX CONCURRENTLY IF EXISTS outside a transaction block.",
                    stmt,
                )
            continue

        # REINDEX -> PG001 + PG002
        if re.match(r"^REINDEX\b", s, re.IGNORECASE):
            is_conc = bool(re.search(r"\bCONCURRENTLY\b", s, re.IGNORECASE))
            if not has_lock_timeout(require_session_if_autocommit=is_conc):
                msg = (
                    "SET LOCAL lock_timeout is ignored outside a transaction block and cannot protect REINDEX CONCURRENTLY."
                    if (is_conc and not in_txn and implicit_local_lock_timeout)
                    else "Missing lock_timeout before REINDEX."
                )
                add_finding(
                    "PG001",
                    "ERROR",
                    stmt.start_line,
                    msg,
                    "Set session-level SET lock_timeout = '2s'; before running REINDEX CONCURRENTLY.",
                    stmt,
                )
            if not is_conc:
                add_finding(
                    "PG002",
                    "ERROR",
                    stmt.start_line,
                    "REINDEX without CONCURRENTLY acquires blocking locks (SHARE / ACCESS EXCLUSIVE) on the table/index.",
                    "Use REINDEX INDEX CONCURRENTLY or REINDEX TABLE CONCURRENTLY outside a transaction block (PG 12+).",
                    stmt,
                )
            continue

        # DROP TABLE -> PG001 + PG008
        if re.match(r"^DROP\s+TABLE\b", s, re.IGNORECASE):
            if not has_lock_timeout():
                add_finding(
                    "PG001",
                    "ERROR",
                    stmt.start_line,
                    "Missing lock_timeout before DROP TABLE.",
                    "Add SET LOCAL lock_timeout = '2s'; before DROP TABLE.",
                    stmt,
                )
            if EXP_CONTRACT_MARKER not in stmt.markers:
                add_finding(
                    "PG008",
                    "ERROR",
                    stmt.start_line,
                    "DROP TABLE without '-- bstack:expand-contract-verified' (or '-- ship-ops:contract-verified') risks crashing live/canary pods.",
                    "Verify all live and canary workloads stopped referencing the table in Release N, then annotate Release N+1 with '-- bstack:expand-contract-verified'.",
                    stmt,
                )
            continue

        # TRUNCATE -> PG001
        if re.match(r"^TRUNCATE\b", s, re.IGNORECASE):
            if not has_lock_timeout():
                add_finding(
                    "PG001",
                    "ERROR",
                    stmt.start_line,
                    "Missing lock_timeout before TRUNCATE (acquires ACCESS EXCLUSIVE).",
                    "Add SET LOCAL lock_timeout = '2s'; before TRUNCATE.",
                    stmt,
                )
            continue

        # ALTER TABLE inspection
        m_alter = re.match(
            r"^ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?([A-Za-z0-9_.\"]+)\s+(.+)$",
            s,
            re.IGNORECASE | re.DOTALL,
        )
        if m_alter:
            table_norm = normalize_ident(m_alter.group(1))
            actions_san = _split_alter_actions(m_alter.group(2))
            stmt_not_valid_constraints: Set[Tuple[str, str]] = set()

            if not has_lock_timeout():
                add_finding(
                    "PG001",
                    "ERROR",
                    stmt.start_line,
                    "Missing SET [LOCAL] lock_timeout before ALTER TABLE (FIFO ACCESS EXCLUSIVE queue hazard).",
                    "Prefix transaction with SET LOCAL lock_timeout = '2s'; SET LOCAL statement_timeout = '30s';",
                    stmt,
                )

            for act in actions_san:
                # VALIDATE CONSTRAINT tracking (PG 12-17 NOT NULL workflow & same-tx PG006 guard)
                m_val = re.match(r"^VALIDATE\s+CONSTRAINT\s+([A-Za-z0-9_\"]+)\b", act, re.IGNORECASE)
                if m_val:
                    cname = normalize_ident(m_val.group(1))
                    if (table_norm, cname) in tx_not_valid_constraints or (table_norm, cname) in stmt_not_valid_constraints:
                        add_finding(
                            "PG006",
                            "ERROR",
                            stmt.start_line,
                            f"VALIDATE CONSTRAINT '{cname}' inside the same transaction as ADD CONSTRAINT ... NOT VALID scans the table while still holding the blocking lock from ADD CONSTRAINT.",
                            "Commit the ADD CONSTRAINT ... NOT VALID transaction first, then execute VALIDATE CONSTRAINT in a separate transaction.",
                            stmt,
                        )
                    elif (table_norm, cname) in nn_check_constraints:
                        col_norm = nn_check_constraints[(table_norm, cname)]
                        validated_nn_cols.add((table_norm, col_norm))
                    continue

                # PG004 + inline PG010: ADD [COLUMN] ...
                m_add_col = re.match(
                    r"^ADD\s+(?:COLUMN\s+|(?!CONSTRAINT\b|FOREIGN\b|CHECK\b|UNIQUE\b|PRIMARY\b|EXCLUDE\b|NOT\s+NULL\b))(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z0-9_\"]+)\s+(.+)$",
                    act,
                    re.IGNORECASE | re.DOTALL,
                )
                if m_add_col:
                    col_def = m_add_col.group(2)
                    has_not_null = bool(re.search(r"\bNOT\s+NULL\b", col_def, re.IGNORECASE))
                    has_default = bool(re.search(r"\bDEFAULT\b", col_def, re.IGNORECASE))
                    has_serial = bool(re.search(r"\b(?:SMALLSERIAL|BIGSERIAL|SERIAL[248]?)\b", col_def, re.IGNORECASE))
                    has_generated_stored = bool(re.search(r"\bGENERATED\b.*\bSTORED\b", col_def, re.IGNORECASE | re.DOTALL))
                    has_generated_virtual = bool(re.search(r"\bGENERATED\b.*\bVIRTUAL\b", col_def, re.IGNORECASE | re.DOTALL))
                    has_generated_identity = bool(re.search(r"\bGENERATED\b.*\bAS\s+IDENTITY\b", col_def, re.IGNORECASE | re.DOTALL))

                    if has_serial:
                        add_finding(
                            "PG004",
                            "ERROR",
                            stmt.start_line,
                            "ADD COLUMN with SERIAL/BIGSERIAL/SMALLSERIAL implies NOT NULL DEFAULT nextval(...) and rewrites the full table under ACCESS EXCLUSIVE.",
                            "Add a nullable BIGINT column, create/backfill the sequence in batches, then attach the default and non-blocking NOT NULL.",
                            stmt,
                        )
                    if has_generated_stored:
                        add_finding(
                            "PG004",
                            "ERROR",
                            stmt.start_line,
                            "ADD COLUMN with GENERATED ... STORED materializes values and rewrites the entire table under ACCESS EXCLUSIVE.",
                            "Add a nullable column and backfill in batches (with trigger/app dual-write), or use PG 18 GENERATED ... VIRTUAL.",
                            stmt,
                        )
                    if has_generated_identity:
                        add_finding(
                            "PG004",
                            "ERROR",
                            stmt.start_line,
                            "ADD COLUMN with GENERATED ... AS IDENTITY implies NOT NULL + sequence backfill and rewrites the full table under ACCESS EXCLUSIVE.",
                            "Add a nullable BIGINT column, backfill in batches, apply non-blocking NOT NULL, then attach identity/default.",
                            stmt,
                        )
                    if (
                        has_not_null
                        and not has_default
                        and not has_serial
                        and not has_generated_stored
                        and not has_generated_virtual
                        and not has_generated_identity
                    ):
                        add_finding(
                            "PG004",
                            "ERROR",
                            stmt.start_line,
                            "ADD COLUMN ... NOT NULL without DEFAULT fails on populated tables or forces blocking validation.",
                            "Add column nullable first (or supply a constant DEFAULT in PG 11+), backfill in batches, then apply non-blocking NOT NULL.",
                            stmt,
                        )
                    if has_default and VOLATILE_DEFAULT_RE.search(col_def):
                        add_finding(
                            "PG004",
                            "ERROR",
                            stmt.start_line,
                            "ADD COLUMN with volatile DEFAULT (random()/gen_random_uuid()/uuid_generate_*/clock_timestamp()/nextval()) rewrites the full table under ACCESS EXCLUSIVE.",
                            "Add the column nullable, backfill values in small batches, then enforce NOT NULL via NOT VALID + VALIDATE.",
                            stmt,
                        )
                    if re.search(r"\bUNIQUE\b", col_def, re.IGNORECASE):
                        add_finding(
                            "PG010",
                            "ERROR",
                            stmt.start_line,
                            "Inline ADD COLUMN ... UNIQUE builds a unique index synchronously under ACCESS EXCLUSIVE lock.",
                            "Add the column without UNIQUE, build CREATE UNIQUE INDEX CONCURRENTLY outside a transaction, then attach via ADD CONSTRAINT ... UNIQUE USING INDEX.",
                            stmt,
                        )
                    if re.search(r"\bPRIMARY\s+KEY\b", col_def, re.IGNORECASE):
                        add_finding(
                            "PG010",
                            "ERROR",
                            stmt.start_line,
                            "Inline ADD COLUMN ... PRIMARY KEY builds a unique index synchronously under ACCESS EXCLUSIVE lock.",
                            "Add the column nullable, backfill, build CREATE UNIQUE INDEX CONCURRENTLY, then attach via ADD CONSTRAINT ... PRIMARY KEY USING INDEX.",
                            stmt,
                        )
                    continue

                # PG005 (PG 18+): ADD [CONSTRAINT <name>] NOT NULL <col> [NO INHERIT] [NOT VALID]
                m_add_nn = re.match(
                    r"^ADD\s+(?:CONSTRAINT\s+([A-Za-z0-9_\"]+)\s+)?NOT\s+NULL\s+([A-Za-z0-9_\"]+)(.*)$",
                    act,
                    re.IGNORECASE | re.DOTALL,
                )
                if m_add_nn:
                    cname = normalize_ident(m_add_nn.group(1)) if m_add_nn.group(1) else ""
                    col_norm = normalize_ident(m_add_nn.group(2))
                    rest = m_add_nn.group(3)
                    has_not_valid = bool(re.search(r"\bNOT\s+VALID\b", rest, re.IGNORECASE))
                    if pg_version < 18:
                        detail = (
                            f"ADD [CONSTRAINT] NOT NULL {col_norm} NOT VALID requires PostgreSQL 18+ (configured target: PG {pg_version})."
                            if has_not_valid
                            else f"ADD [CONSTRAINT] NOT NULL {col_norm} without NOT VALID requires PostgreSQL 18+ (configured target: PG {pg_version}) and scans the full table under ACCESS EXCLUSIVE."
                        )
                        add_finding(
                            "PG005",
                            "ERROR",
                            stmt.start_line,
                            detail,
                            "For PG 12-17, use ADD CONSTRAINT chk CHECK (col IS NOT NULL) NOT VALID -> separate-txn VALIDATE CONSTRAINT -> SET NOT NULL -> DROP CONSTRAINT (or pass --pg-version 18 if targeting PG 18+).",
                            stmt,
                        )
                    elif not has_not_valid:
                        add_finding(
                            "PG005",
                            "ERROR",
                            stmt.start_line,
                            f"ADD [CONSTRAINT] NOT NULL {col_norm} without NOT VALID scans the full table under ACCESS EXCLUSIVE lock.",
                            f"Use 'ALTER TABLE {table_norm} ADD CONSTRAINT {table_norm}_{col_norm}_nn NOT NULL {col_norm} NOT VALID;' followed by 'VALIDATE CONSTRAINT' in a separate transaction.",
                            stmt,
                        )
                    else:
                        if cname:
                            stmt_not_valid_constraints.add((table_norm, cname))
                            if in_txn:
                                tx_not_valid_constraints.add((table_norm, cname))
                    continue

                # PG005: ALTER [COLUMN] <c> SET NOT NULL (and reject invalid SET NOT NULL NOT VALID)
                m_set_nn = re.match(
                    r"^ALTER\s+(?:COLUMN\s+)?([A-Za-z0-9_\"]+)\s+SET\s+NOT\s+NULL(?:\s+(NOT\s+VALID))?\b",
                    act,
                    re.IGNORECASE,
                )
                if m_set_nn:
                    col_norm = normalize_ident(m_set_nn.group(1))
                    has_not_valid = bool(m_set_nn.group(2))
                    if has_not_valid:
                        add_finding(
                            "PG005",
                            "ERROR",
                            stmt.start_line,
                            "Invalid PostgreSQL syntax: 'ALTER COLUMN ... SET NOT NULL NOT VALID' does not exist in PostgreSQL (including PG 18).",
                            f"In PG 18+, use 'ALTER TABLE {table_norm} ADD CONSTRAINT {table_norm}_{col_norm}_nn NOT NULL {col_norm} NOT VALID;' + separate-txn 'VALIDATE CONSTRAINT'. In PG 12-17, use CHECK ({col_norm} IS NOT NULL) NOT VALID -> separate-txn VALIDATE -> SET NOT NULL -> DROP CHECK.",
                            stmt,
                        )
                    elif (table_norm, col_norm) not in validated_nn_cols and NN_CHECK_MARKER not in stmt.markers:
                        add_finding(
                            "PG005",
                            "ERROR",
                            stmt.start_line,
                            f"ALTER COLUMN {col_norm} SET NOT NULL scans the full table under ACCESS EXCLUSIVE lock.",
                            "In PG 12-17: ADD CONSTRAINT chk CHECK (col IS NOT NULL) NOT VALID -> separate-txn VALIDATE CONSTRAINT -> SET NOT NULL -> DROP CONSTRAINT (or in PG 18+: ADD CONSTRAINT t_c_nn NOT NULL col NOT VALID -> separate-txn VALIDATE CONSTRAINT).",
                            stmt,
                        )
                    continue

                # PG007: ALTER [COLUMN] <c> [SET DATA] TYPE ...
                if re.match(r"^ALTER\s+(?:COLUMN\s+)?[A-Za-z0-9_\"]+\s+(?:SET\s+DATA\s+)?TYPE\b", act, re.IGNORECASE):
                    if TYPE_WIDEN_MARKER not in stmt.markers:
                        add_finding(
                            "PG007",
                            "ERROR",
                            stmt.start_line,
                            "ALTER COLUMN ... TYPE triggers a full-table rewrite under ACCESS EXCLUSIVE lock unless binary-coercible.",
                            "Use Expand-Contract (new column -> dual-write -> backfill -> swap reads -> drop old), or annotate verified binary-coercible widening with '-- bstack:type-widening-verified'.",
                            stmt,
                        )
                    continue

                # PG010: ADD [CONSTRAINT <name>] (UNIQUE | PRIMARY KEY) without USING INDEX
                m_uniq_pk = re.match(
                    r"^ADD\s+(?:CONSTRAINT\s+[A-Za-z0-9_\"]+\s+)?(UNIQUE|PRIMARY\s+KEY)\b",
                    act,
                    re.IGNORECASE,
                )
                if m_uniq_pk:
                    kind = re.sub(r"\s+", " ", m_uniq_pk.group(1).upper())
                    if not re.search(r"\bUSING\s+INDEX\b", act, re.IGNORECASE):
                        add_finding(
                            "PG010",
                            "ERROR",
                            stmt.start_line,
                            f"ADD CONSTRAINT ... {kind} without USING INDEX builds the unique index synchronously under ACCESS EXCLUSIVE lock.",
                            f"First run CREATE UNIQUE INDEX CONCURRENTLY idx_name ON tbl(cols), then ALTER TABLE tbl ADD CONSTRAINT name {kind} USING INDEX idx_name.",
                            stmt,
                        )
                    continue

                # PG006: ADD [CONSTRAINT <name>] (FOREIGN KEY | CHECK) without NOT VALID
                m_add_con = re.match(
                    r"^ADD\s+(?:CONSTRAINT\s+([A-Za-z0-9_\"]+)\s+)?(FOREIGN\s+KEY|CHECK)\b(.*)$",
                    act,
                    re.IGNORECASE | re.DOTALL,
                )
                if m_add_con:
                    cname = normalize_ident(m_add_con.group(1)) if m_add_con.group(1) else ""
                    con_kind = re.sub(r"\s+", " ", m_add_con.group(2).upper())
                    rest = m_add_con.group(3)
                    has_not_valid = bool(re.search(r"\bNOT\s+VALID\b", rest, re.IGNORECASE))
                    if not has_not_valid:
                        add_finding(
                            "PG006",
                            "ERROR",
                            stmt.start_line,
                            f"ADD CONSTRAINT ({con_kind}) without NOT VALID scans the full table while holding a blocking lock.",
                            "Add the constraint with NOT VALID first, then run ALTER TABLE ... VALIDATE CONSTRAINT in a separate transaction.",
                            stmt,
                        )
                    else:
                        if cname:
                            stmt_not_valid_constraints.add((table_norm, cname))
                            if in_txn:
                                tx_not_valid_constraints.add((table_norm, cname))
                        if con_kind == "CHECK" and cname:
                            # Record CHECK (col IS NOT NULL) NOT VALID so subsequent VALIDATE + SET NOT NULL passes PG005
                            m_nn = re.search(r"\(\s*([A-Za-z0-9_\"]+)\s+IS\s+NOT\s+NULL\s*\)", rest, re.IGNORECASE)
                            if m_nn:
                                nn_check_constraints[(table_norm, cname)] = normalize_ident(m_nn.group(1))
                    continue

                # PG008: DROP [COLUMN] without -- bstack:expand-contract-verified
                if re.match(
                    r"^DROP\s+(?:COLUMN\b|(?!CONSTRAINT\b|DEFAULT\b|NOT\s+NULL\b|EXPRESSION\b|IDENTITY\b)[A-Za-z0-9_\"])",
                    act,
                    re.IGNORECASE,
                ):
                    if EXP_CONTRACT_MARKER not in stmt.markers:
                        add_finding(
                            "PG008",
                            "ERROR",
                            stmt.start_line,
                            "DROP COLUMN without '-- bstack:expand-contract-verified' (or '-- ship-ops:contract-verified') risks crashing running/canary ORM pods.",
                            "Deploy Release N stopping all reads/writes to the column first, then annotate Release N+1 with '-- bstack:expand-contract-verified'.",
                            stmt,
                        )
                    continue

                # PG008: RENAME [COLUMN] / RENAME TO without -- bstack:expand-contract-verified
                if re.match(
                    r"^RENAME\s+(?:COLUMN\b|TO\b|(?!CONSTRAINT\b)[A-Za-z0-9_\"])",
                    act,
                    re.IGNORECASE,
                ):
                    if EXP_CONTRACT_MARKER not in stmt.markers:
                        add_finding(
                            "PG008",
                            "ERROR",
                            stmt.start_line,
                            "RENAME COLUMN / RENAME TO without '-- bstack:expand-contract-verified' (or '-- ship-ops:contract-verified') risks crashing running/canary ORM pods.",
                            "Use Expand-Contract (add new column/table -> dual-write -> backfill -> switch reads -> drop old) or annotate verified contract step with '-- bstack:expand-contract-verified'.",
                            stmt,
                        )
                    continue

    return findings


def collect_sql_files(targets: List[str]) -> List[Path]:
    files: List[Path] = []
    for t in targets:
        p = Path(t)
        if not p.exists():
            raise FileNotFoundError(f"Target path not found: {t}")
        if p.is_dir():
            found = sorted(p.rglob("*.sql"))
            files.extend(found)
        else:
            files.append(p)
    if not files:
        raise FileNotFoundError("No .sql files found in specified target(s)")
    return files


def format_output(payload: dict, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(payload, indent=2)
    lines = [
        f"{payload['tool']} v{payload['version']} — status={payload['status']} "
        f"(files={payload['files_scanned']}, errors={payload['summary']['errors']}, warnings={payload['summary']['warnings']})"
    ]
    for f in payload["findings"]:
        lines.append(f"  [{f['severity']}] {f['rule_id']} {f['file']}:{f['line']} — {f['message']}")
        lines.append(f"      Fix: {f['fix']}")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="PostgreSQL zero-downtime migration linter (PG001-PG010).")
    parser.add_argument("targets", nargs="+", help="SQL file(s) or directory(ies) to lint")
    parser.add_argument("--pg-version", type=int, default=16, help="Target PostgreSQL major version (default: 16)")
    parser.add_argument("--format", choices=["json", "text"], default="json", help="Output format")
    parser.add_argument("--strict", action="store_true", help="Treat WARNING findings as exit code 1")
    parser.add_argument("--ignore", default="", help="Comma-separated rule IDs to ignore (e.g., PG008)")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code != 0 else 0

    global_ignore = {r.strip().upper() for r in args.ignore.split(",") if r.strip()}

    try:
        files = collect_sql_files(args.targets)
        all_findings: List[Finding] = []
        for fpath in files:
            all_findings.extend(lint_sql_file(fpath, args.pg_version, global_ignore))
    except (FileNotFoundError, OSError, UnicodeDecodeError, SqlLexError) as exc:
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
        "files_scanned": len(files),
        "summary": {"errors": errors, "warnings": warnings},
        "findings": [asdict(f) for f in all_findings],
    }
    print(format_output(payload, args.format))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
