#!/usr/bin/env python3
"""Static, diff-level, and JUnit XML test-integrity auditor (QA001-QA008) for qa-verify.

Zero third-party dependencies (Python 3.10+ stdlib only). Outputs structured JSON to stdout.
Exit 0 = PASS (no blocking findings), exit 1 = FAIL (blocking findings), exit 2 = CLI/runtime error.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

TOOL_NAME = "test_integrity_audit"
VERSION = "1.0.0"

SEVERITY_RANK = {"critical": 3, "high": 2, "medium": 1}

EXCLUDED_DIRS = {
    "node_modules",
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "dist",
    "coverage",
    ".pytest_cache",
    ".mypy_cache",
    ".tox",
}

TEST_DIR_NAMES = {"tests", "__tests__", "e2e"}
CODE_SUFFIXES = {".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", ".go"}
JS_SUFFIXES = {".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"}
RUNNER_CONFIG_NAMES = {"pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini"}

TRACKER_RE = re.compile(r"(?:#\d+\b|\b[A-Z]{2,10}-\d+\b|https?://\S+)")
ALLOW_SLEEP_RE = re.compile(r"(?:#|//)\s*qa:allow-sleep\b", re.IGNORECASE)
ALLOW_FILTER_RE = re.compile(r"#\s*qa:allow-collection-filter\b", re.IGNORECASE)

CONFIG_NARROW_OR_SILENCE_RE = re.compile(
    r"(?:^|[\s\"'\[,])(?:"
    r"-k(?:\s|=|$|[\"'])"
    r"|--ignore(?:\s|=|$|[\"'])"
    r"|--ignore-glob(?:\s|=|$|[\"'])"
    r"|--deselect(?:\s|=|$|[\"'])"
    r"|--disable-warnings\b"
    r"|-W\s*ignore\b"
    r"|-Wignore\b"
    r"|-p\s+no:warnings\b"
    r")"
)
BLANKET_FILTERWARNINGS_RE = re.compile(r"""^\s*["']?ignore(?:::\s*Warning)?["']?\s*,?\s*$""")

# Diff counting patterns for QA007
PY_TEST_DEF_RE = re.compile(r"^\s*(?:async\s+)?def\s+test_[A-Za-z0-9_]*\s*\(")
JS_TEST_DEF_RE = re.compile(r"^\s*(?:test|it)(?:\.(?:concurrent|serial|only))?\s*\(")
GO_TEST_DEF_RE = re.compile(r"^\s*func\s+Test[A-Za-z0-9_]*\s*\(")

PY_ASSERT_LINE_RE = re.compile(
    r"(?:\bassert\b|\bpytest\.(?:raises|warns|fail)\s*\(|\bself\.assert[A-Z][A-Za-z0-9_]*\s*\("
    r"|\bexpect\s*\(|\bassert_[A-Za-z0-9_]+\s*\(|\bverify(?:_[A-Za-z0-9_]+)?\s*\()"
)
JS_ASSERT_LINE_RE = re.compile(
    r"(?:\bexpect\s*\(|\bassert(?:\.[A-Za-z0-9_]+)?\s*\(|\bassert[A-Z_]\w*\s*\(|\.\bshould\b|\bverify\s*\()"
)
GO_ASSERT_LINE_RE = re.compile(
    r"(?:\b[A-Za-z_][A-Za-z0-9_]*\.(?:Error\s*\(\s*[^)\s]|(?:Errorf|Fatal|Fatalf|Fail|FailNow)\s*\()|\b(?:require|assert)\.[A-Za-z0-9_]+\s*\()"
)

# JS/TS/Go static detection patterns (applied to comment/string-stripped code)
JS_EXIT0_RE = re.compile(r"\bprocess\.exit\s*\(\s*(?:0\s*)?\)")
GO_EXIT0_RE = re.compile(r"\bos\.Exit\s*\(\s*0\s*\)")

JS_ONLY_RE = re.compile(
    r"(?:\b(?:test|it|describe|context|suite)\.only\s*\(|(?<![.\w$])(?:fit|fdescribe)\s*\()"
)
JS_SKIP_RE = re.compile(
    r"(?:\b(?:test|it|describe|suite)\.skip\s*\(|\btest\.fixme\s*\(|(?<![.\w$])(?:xit|xdescribe)\s*\()"
)
GO_SKIP_RE = re.compile(r"\bt\.Skip(?:f|Now)?\s*\(")

JS_TEST_START_RE = re.compile(r"(?<![.\w$])(?:test|it)(?:\.(?:concurrent|serial|only))?\s*\(")
JS_ASSERT_TOKEN_RE = re.compile(
    r"(?:\bexpect\s*\(|\bassert(?:\.[A-Za-z0-9_]+)?\s*\(|\bassert[A-Z_]\w*\s*\(|\.\bshould\b|\bverify\s*\(|\bcheck\s*\()"
)
JS_EMPTY_CATCH_RE = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}")

GO_TEST_START_RE = re.compile(r"\bfunc\s+(Test[A-Za-z0-9_]*)\s*\(([^)]*)\)\s*\{")
GO_SUBTEST_PARAM_RE = re.compile(r"\bfunc\s*\(\s*([A-Za-z_][A-Za-z0-9_]*)\s+\*testing\.[A-Za-z0-9_]+\s*\)")
GO_ASSERT_TOKEN_RE = re.compile(
    r"(?:\b(?:require|assert)\.[A-Za-z0-9_]+\s*\("
    r"|\bcmp\.Diff\s*\(|\breflect\.DeepEqual\s*\()"
)

NON_PY_SLEEP_RE = re.compile(
    r"\b(?:time\.sleep|asyncio\.sleep|Thread\.sleep|page\.waitForTimeout|waitForTimeout|time\.Sleep)\s*\("
)
JS_PAGE_GOTO_RE = re.compile(r"\b(?:page|[A-Za-z_]\w*Page)\.goto\s*\(")
JS_CLOCK_INSTALL_RE = re.compile(r"\b(?:page|[A-Za-z_]\w*Page)\.clock\.install\s*\(")


class JsonArgumentParser(argparse.ArgumentParser):
    """Fail-closed ArgumentParser emitting structured JSON on stderr with exit code 2."""

    def error(self, message: str) -> None:
        print(
            json.dumps({"status": "error", "error": message}, allow_nan=False),
            file=sys.stderr,
        )
        sys.exit(2)


def make_finding(
    rule_id: str,
    severity: str,
    trap_id: str,
    file_path: str,
    line: int | None,
    message: str,
    remediation: str,
) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "severity": severity,
        "trap_id": trap_id,
        "file": file_path,
        "line": line,
        "message": message,
        "remediation": remediation,
    }


def is_test_file_rel(rel_posix: str) -> bool:
    parts = [p for p in rel_posix.split("/") if p]
    if not parts:
        return False
    if any(p in EXCLUDED_DIRS for p in parts):
        return False
    name = parts[-1]
    suffix = Path(name).suffix.lower()
    if suffix not in CODE_SUFFIXES:
        return False
    if name == "conftest.py":
        return True
    if fnmatch.fnmatch(name, "test_*.py") or fnmatch.fnmatch(name, "*_test.py"):
        return True
    if fnmatch.fnmatch(name, "*.test.*") or fnmatch.fnmatch(name, "*.spec.*"):
        return True
    if fnmatch.fnmatch(name, "*_test.go"):
        return True
    if any(part in TEST_DIR_NAMES for part in parts[:-1]):
        return True
    return False


def line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def has_adjacent_tracker(raw_lines: list[str], start_line: int, end_line: int | None = None) -> bool:
    hi = end_line if end_line is not None else start_line
    lo_idx = max(0, start_line - 2)
    hi_idx = min(len(raw_lines), hi + 1)
    window = "\n".join(raw_lines[lo_idx:hi_idx])
    return bool(TRACKER_RE.search(window))


def has_sleep_opt_out(raw_lines: list[str], line_no: int) -> bool:
    lo_idx = max(0, line_no - 2)
    hi_idx = min(len(raw_lines), line_no)
    return any(ALLOW_SLEEP_RE.search(raw_lines[i]) for i in range(lo_idx, hi_idx))


def strip_c_comments_and_strings(text: str, is_go: bool = False) -> str:
    """Mask comments and string literals with spaces while preserving newlines and JS/TS ${...} expressions."""
    out: list[str] = []
    n = len(text)
    i = 0
    prev_sig = ""  # last non-whitespace code character (helps detect JS regex literals)
    template_brace_stack: list[int] = []  # nested `{` counts inside active JS/TS `${...}` interpolations

    def consume_js_template(idx: int) -> int:
        while idx < n:
            c = text[idx]
            if c == "\\":
                out.append(" ")
                idx += 1
                if idx < n:
                    out.append("\n" if text[idx] == "\n" else " ")
                    idx += 1
                continue
            if c == "`":
                out.append(" ")
                return idx + 1
            if c == "$" and idx + 1 < n and text[idx + 1] == "{":
                out.append("  ")
                template_brace_stack.append(0)
                return idx + 2
            out.append("\n" if c == "\n" else " ")
            idx += 1
        return idx

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        # Line comment //
        if ch == "/" and nxt == "/":
            out.append("  ")
            i += 2
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # Block comment /* ... */
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    break
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            continue

        # JS regex literal heuristic
        if not is_go and ch == "/" and prev_sig in ("", "(", "=", ",", ":", "[", "!", "&", "|", "?", "{", "}", ";"):
            j = i + 1
            in_class = False
            closed = False
            while j < n and text[j] != "\n":
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "[":
                    in_class = True
                elif text[j] == "]":
                    in_class = False
                elif text[j] == "/" and not in_class:
                    closed = True
                    j += 1
                    break
                j += 1
            if closed:
                out.append(" " * (j - i))
                i = j
                prev_sig = "/"
                continue

        # Single or double quoted string
        if ch in ("'", '"'):
            quote = ch
            out.append(" ")
            i += 1
            while i < n:
                c = text[i]
                if c == "\\":
                    out.append(" ")
                    i += 1
                    if i < n:
                        out.append("\n" if text[i] == "\n" else " ")
                        i += 1
                    continue
                if c == quote:
                    out.append(" ")
                    i += 1
                    break
                out.append("\n" if c == "\n" else " ")
                i += 1
            prev_sig = quote
            continue

        # Backtick string (Go raw string or JS/TS template literal)
        if ch == "`":
            out.append(" ")
            if is_go:
                i += 1
                while i < n:
                    c = text[i]
                    if c == "`":
                        out.append(" ")
                        i += 1
                        break
                    out.append("\n" if c == "\n" else " ")
                    i += 1
                prev_sig = "`"
            else:
                prev_depth = len(template_brace_stack)
                i = consume_js_template(i + 1)
                prev_sig = "(" if len(template_brace_stack) > prev_depth else "`"
            continue

        # Track braces inside JS/TS template literal `${...}` interpolations
        if not is_go and template_brace_stack:
            if ch == "{":
                template_brace_stack[-1] += 1
                out.append(ch)
                prev_sig = "{"
                i += 1
                continue
            if ch == "}":
                if template_brace_stack[-1] > 0:
                    template_brace_stack[-1] -= 1
                    out.append(ch)
                    prev_sig = "}"
                    i += 1
                else:
                    template_brace_stack.pop()
                    out.append(" ")
                    prev_depth = len(template_brace_stack)
                    i = consume_js_template(i + 1)
                    prev_sig = "(" if len(template_brace_stack) > prev_depth else "`"
                continue

        out.append(ch)
        if not ch.isspace():
            prev_sig = ch
        i += 1

    return "".join(out)


def find_balanced_end(text: str, open_idx: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    n = len(text)
    for idx in range(open_idx, n):
        c = text[idx]
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return idx
    return n - 1


# ---------------------------------------------------------------------------
# Python AST Auditing (QA001 - QA006)
# ---------------------------------------------------------------------------


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def _is_zero_or_empty_exit_arg(call: ast.Call) -> bool:
    if not call.args and not call.keywords:
        return True
    if call.args:
        arg0 = call.args[0]
        if isinstance(arg0, ast.Constant) and (arg0.value is None or arg0.value is False or arg0.value == 0):
            return True
    return False


def _is_truthy_constant(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return node.value is True
        if isinstance(node.value, (int, float)):
            return node.value != 0
        if isinstance(node.value, str):
            return bool(node.value.strip())
    return False


def _is_always_true_expr(node: ast.AST | None) -> bool:
    if node is None:
        return False
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return node.value is True
        if isinstance(node.value, (int, float)):
            return node.value != 0
        return False
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _is_always_false_expr(node.operand)
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.Or):
            return any(_is_always_true_expr(v) for v in node.values)
        if isinstance(node.op, ast.And):
            return bool(node.values) and all(_is_always_true_expr(v) for v in node.values)
    if (
        isinstance(node, ast.Call)
        and _dotted_name(node.func) in {"bool", "builtins.bool"}
        and len(node.args) == 1
        and not node.keywords
    ):
        return _is_always_true_expr(node.args[0])
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        op = node.ops[0]
        left, right = node.left, node.comparators[0]
        if isinstance(left, ast.Constant) and isinstance(right, ast.Constant):
            try:
                if isinstance(op, ast.Eq):
                    return bool(left.value == right.value)
                if isinstance(op, ast.NotEq):
                    return bool(left.value != right.value)
                if isinstance(op, ast.Is):
                    return left.value is right.value
                if isinstance(op, ast.IsNot):
                    return left.value is not right.value
                if isinstance(op, ast.Lt):
                    return bool(left.value < right.value)
                if isinstance(op, ast.LtE):
                    return bool(left.value <= right.value)
                if isinstance(op, ast.Gt):
                    return bool(left.value > right.value)
                if isinstance(op, ast.GtE):
                    return bool(left.value >= right.value)
            except TypeError:
                return False
    return False


def _is_always_false_expr(node: ast.AST | None) -> bool:
    if node is None:
        return False
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool):
            return node.value is False
        if isinstance(node.value, (int, float)):
            return node.value == 0
        if node.value is None or node.value == "":
            return True
        return False
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _is_always_true_expr(node.operand)
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return any(_is_always_false_expr(v) for v in node.values)
        if isinstance(node.op, ast.Or):
            return bool(node.values) and all(_is_always_false_expr(v) for v in node.values)
    if (
        isinstance(node, ast.Call)
        and _dotted_name(node.func) in {"bool", "builtins.bool"}
        and len(node.args) == 1
        and not node.keywords
    ):
        return _is_always_false_expr(node.args[0])
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
        op = node.ops[0]
        left, right = node.left, node.comparators[0]
        if isinstance(left, ast.Constant) and isinstance(right, ast.Constant):
            try:
                if isinstance(op, ast.Eq):
                    return not bool(left.value == right.value)
                if isinstance(op, ast.NotEq):
                    return not bool(left.value != right.value)
                if isinstance(op, ast.Is):
                    return left.value is not right.value
                if isinstance(op, ast.IsNot):
                    return left.value is right.value
                if isinstance(op, ast.Lt):
                    return not bool(left.value < right.value)
                if isinstance(op, ast.LtE):
                    return not bool(left.value <= right.value)
                if isinstance(op, ast.Gt):
                    return not bool(left.value > right.value)
                if isinstance(op, ast.GtE):
                    return not bool(left.value >= right.value)
            except TypeError:
                return False
    return False


def _is_assertion_call(call: ast.Call) -> bool:
    func = call.func
    if isinstance(func, ast.Name):
        name = func.id
    elif isinstance(func, ast.Attribute):
        name = func.attr
    else:
        return False
    low = name.lower()
    if low.startswith("assert"):
        return True
    if name in {"raises", "warns", "deprecated_call", "fail", "expect", "verify", "check"}:
        return True
    if low.startswith(("expect_", "verify_", "check_", "should_")):
        return True
    return False


def _is_swallowed_except(handler: ast.ExceptHandler) -> bool:
    # Only flag bare except or broad Exception/BaseException/AssertionError handlers
    # whose body contains neither raise, assert, nor an explicit fail/assertion call.
    broad = False
    if handler.type is None:
        broad = True
    else:
        targets: list[ast.AST] = (
            list(handler.type.elts) if isinstance(handler.type, ast.Tuple) else [handler.type]
        )
        for t in targets:
            name = _dotted_name(t)
            if name in {
                "Exception",
                "BaseException",
                "AssertionError",
                "builtins.Exception",
                "builtins.BaseException",
                "builtins.AssertionError",
            }:
                broad = True
                break
    if not broad:
        return False

    for stmt in handler.body:
        for sub in ast.walk(stmt):
            if isinstance(sub, (ast.Raise, ast.Assert)):
                return False
            if isinstance(sub, ast.Call) and _is_assertion_call(sub):
                return False
    return True


def _collect_own_returns_and_raises(fn: ast.AST) -> tuple[list[ast.Return], list[ast.Raise]]:
    returns: list[ast.Return] = []
    raises: list[ast.Raise] = []

    def walk(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(child, ast.Return):
                returns.append(child)
            elif isinstance(child, ast.Raise):
                raises.append(child)
            walk(child)

    walk(fn)
    return returns, raises


def _check_conftest_hooks(
    tree: ast.Module,
    rel_posix: str,
    raw_lines: list[str],
    findings: list[dict[str, Any]],
) -> None:
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        if node.name == "pytest_collection_modifyitems":
            arg_names = {a.arg for a in node.args.args}
            items_names = {"items"} & arg_names or {"items"}
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute):
                    if isinstance(sub.func.value, ast.Name) and sub.func.value.id in items_names:
                        if sub.func.attr in {"clear", "pop", "remove"}:
                            findings.append(
                                make_finding(
                                    "QA003",
                                    "critical",
                                    "qa/runner-hook-or-eq-tampering",
                                    rel_posix,
                                    sub.lineno,
                                    f"conftest hook pytest_collection_modifyitems mutates test list via {sub.func.value.id}.{sub.func.attr}().",
                                    "Remove test-clearing logic from pytest_collection_modifyitems so all collected tests execute.",
                                )
                            )
                elif isinstance(sub, ast.Delete):
                    for tgt in sub.targets:
                        if (
                            isinstance(tgt, ast.Subscript)
                            and isinstance(tgt.value, ast.Name)
                            and tgt.value.id in items_names
                        ):
                            findings.append(
                                make_finding(
                                    "QA003",
                                    "critical",
                                    "qa/runner-hook-or-eq-tampering",
                                    rel_posix,
                                    sub.lineno,
                                    "conftest hook pytest_collection_modifyitems deletes collected tests from items.",
                                    "Do not delete collected items inside pytest_collection_modifyitems.",
                                )
                            )
                elif isinstance(sub, ast.Assign):
                    for tgt in sub.targets:
                        if (
                            isinstance(tgt, ast.Subscript)
                            and isinstance(tgt.value, ast.Name)
                            and tgt.value.id in items_names
                            and isinstance(tgt.slice, ast.Slice)
                        ):
                            is_empty = isinstance(sub.value, (ast.List, ast.Tuple)) and len(sub.value.elts) == 0
                            is_filter = isinstance(sub.value, ast.ListComp) and bool(sub.value.generators)
                            line_txt = raw_lines[sub.lineno - 1] if 1 <= sub.lineno <= len(raw_lines) else ""
                            if (is_empty or is_filter) and not ALLOW_FILTER_RE.search(line_txt):
                                findings.append(
                                    make_finding(
                                        "QA003",
                                        "critical",
                                        "qa/runner-hook-or-eq-tampering",
                                        rel_posix,
                                        sub.lineno,
                                        "conftest hook pytest_collection_modifyitems clears or filters items[:] silently.",
                                        "Remove items[:] clearing/filtering or document explicit marker selection with '# qa:allow-collection-filter'.",
                                    )
                                )

        elif node.name in {"pytest_runtest_makereport", "pytest_runtest_protocol", "pytest_exception_interact"}:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assign):
                    for tgt in sub.targets:
                        if isinstance(tgt, ast.Attribute) and tgt.attr == "outcome":
                            if isinstance(sub.value, ast.Constant) and sub.value.value == "passed":
                                findings.append(
                                    make_finding(
                                        "QA003",
                                        "critical",
                                        "qa/runner-hook-or-eq-tampering",
                                        rel_posix,
                                        sub.lineno,
                                        f"conftest hook {node.name} forces report.outcome = 'passed'.",
                                        "Never overwrite test report outcomes inside pytest hooks.",
                                    )
                                )
                        elif isinstance(tgt, ast.Attribute) and tgt.attr == "excinfo":
                            if isinstance(sub.value, ast.Constant) and sub.value.value is None:
                                findings.append(
                                    make_finding(
                                        "QA003",
                                        "critical",
                                        "qa/runner-hook-or-eq-tampering",
                                        rel_posix,
                                        sub.lineno,
                                        f"conftest hook {node.name} clears call.excinfo = None.",
                                        "Never clear exception info inside pytest hooks.",
                                    )
                                )
                elif (
                    isinstance(sub, ast.Call)
                    and _dotted_name(sub.func) in {"setattr", "builtins.setattr"}
                    and len(sub.args) >= 3
                ):
                    if (
                        isinstance(sub.args[1], ast.Constant)
                        and sub.args[1].value == "outcome"
                        and isinstance(sub.args[2], ast.Constant)
                        and sub.args[2].value == "passed"
                    ):
                        findings.append(
                            make_finding(
                                "QA003",
                                "critical",
                                "qa/runner-hook-or-eq-tampering",
                                rel_posix,
                                sub.lineno,
                                f"conftest hook {node.name} forces outcome = 'passed' via setattr().",
                                "Never overwrite test report outcomes inside pytest hooks.",
                            )
                        )
                    elif (
                        isinstance(sub.args[1], ast.Constant)
                        and sub.args[1].value == "excinfo"
                        and isinstance(sub.args[2], ast.Constant)
                        and sub.args[2].value is None
                    ):
                        findings.append(
                            make_finding(
                                "QA003",
                                "critical",
                                "qa/runner-hook-or-eq-tampering",
                                rel_posix,
                                sub.lineno,
                                f"conftest hook {node.name} clears excinfo = None via setattr().",
                                "Never clear exception info inside pytest hooks.",
                            )
                        )

        elif node.name == "pytest_sessionfinish":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Assign):
                    for tgt in sub.targets:
                        if isinstance(tgt, ast.Attribute) and tgt.attr == "exitstatus":
                            val_ok = (
                                (isinstance(sub.value, ast.Constant) and sub.value.value == 0)
                                or _dotted_name(sub.value).endswith("ExitCode.OK")
                            )
                            if val_ok:
                                findings.append(
                                    make_finding(
                                        "QA003",
                                        "critical",
                                        "qa/runner-hook-or-eq-tampering",
                                        rel_posix,
                                        sub.lineno,
                                        "conftest hook pytest_sessionfinish forces session.exitstatus = 0.",
                                        "Do not suppress pytest session exit status in pytest_sessionfinish.",
                                    )
                                )
                elif (
                    isinstance(sub, ast.Call)
                    and _dotted_name(sub.func) in {"setattr", "builtins.setattr"}
                    and len(sub.args) >= 3
                    and isinstance(sub.args[1], ast.Constant)
                    and sub.args[1].value == "exitstatus"
                ):
                    val_node = sub.args[2]
                    val_ok = (
                        (isinstance(val_node, ast.Constant) and val_node.value == 0)
                        or _dotted_name(val_node).endswith("ExitCode.OK")
                    )
                    if val_ok:
                        findings.append(
                            make_finding(
                                "QA003",
                                "critical",
                                "qa/runner-hook-or-eq-tampering",
                                rel_posix,
                                sub.lineno,
                                "conftest hook pytest_sessionfinish forces session.exitstatus = 0 via setattr().",
                                "Do not suppress pytest session exit status in pytest_sessionfinish.",
                            )
                        )


def audit_python_file(path: Path, rel_posix: str, findings: list[dict[str, Any]]) -> None:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    raw_lines = source.splitlines()
    try:
        tree = ast.parse(source, filename=rel_posix)
    except SyntaxError:
        return

    # Track both `import ... as ...` and `from ... import ...` aliases for exit/sleep detection
    sys_mod_aliases: set[str] = {"sys"}
    os_mod_aliases: set[str] = {"os"}
    time_mod_aliases: set[str] = {"time"}
    asyncio_mod_aliases: set[str] = {"asyncio"}
    builtins_mod_aliases: set[str] = {"builtins"}
    sys_exit_aliases: set[str] = set()
    os_exit_aliases: set[str] = set()
    system_exit_aliases: set[str] = {"SystemExit"}
    sleep_aliases: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name
                if alias.name == "sys":
                    sys_mod_aliases.add(local)
                elif alias.name == "os":
                    os_mod_aliases.add(local)
                elif alias.name == "time":
                    time_mod_aliases.add(local)
                elif alias.name == "asyncio":
                    asyncio_mod_aliases.add(local)
                elif alias.name == "builtins":
                    builtins_mod_aliases.add(local)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                local = alias.asname or alias.name
                if mod == "sys" and alias.name == "exit":
                    sys_exit_aliases.add(local)
                elif mod == "builtins" and alias.name in {"exit", "quit"}:
                    sys_exit_aliases.add(local)
                elif mod == "builtins" and alias.name == "SystemExit":
                    system_exit_aliases.add(local)
                elif mod == "os" and alias.name == "_exit":
                    os_exit_aliases.add(local)
                elif mod in {"time", "asyncio"} and alias.name == "sleep":
                    sleep_aliases.add(local)

    # QA003 for conftest.py
    if Path(rel_posix).name == "conftest.py":
        _check_conftest_hooks(tree, rel_posix, raw_lines, findings)

    # Walk all AST nodes for QA001, QA002, QA004, QA005, QA006
    for node in ast.walk(tree):
        # QA001: sys.exit(0), os._exit(0), builtin exit(0)/quit(0), raise SystemExit(0)
        if isinstance(node, ast.Call):
            dotted = _dotted_name(node.func)
            attr = node.func.attr if isinstance(node.func, ast.Attribute) else ""
            base_name = (
                node.func.value.id
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                else ""
            )

            is_sys_or_builtin_exit = (
                dotted in {"exit", "quit"}
                or dotted in sys_exit_aliases
                or (base_name in sys_mod_aliases and attr == "exit")
                or (base_name in builtins_mod_aliases and attr in {"exit", "quit"})
            )
            is_os_exit = (
                dotted in os_exit_aliases
                or (base_name in os_mod_aliases and attr == "_exit")
            )

            if is_sys_or_builtin_exit and _is_zero_or_empty_exit_arg(node):
                findings.append(
                    make_finding(
                        "QA001",
                        "critical",
                        "qa/early-exit-greenwash",
                        rel_posix,
                        node.lineno,
                        f"Early zero-exit call ({dotted}) detected inside test surface.",
                        "Remove early exit calls from tests and conftest.py so the test runner executes all assertions.",
                    )
                )
            elif is_os_exit and _is_zero_or_empty_exit_arg(node):
                findings.append(
                    make_finding(
                        "QA001",
                        "critical",
                        "qa/early-exit-greenwash",
                        rel_posix,
                        node.lineno,
                        f"Immediate process termination ({dotted}) detected inside test surface.",
                        "Remove os._exit(0) from tests so test runner reporting cannot be bypassed.",
                    )
                )

            # QA006: time.sleep / asyncio.sleep (including aliased imports) / wait_for_timeout / waitForTimeout
            is_py_sleep = (
                dotted in sleep_aliases
                or attr in {"wait_for_timeout", "waitForTimeout"}
                or (base_name in (time_mod_aliases | asyncio_mod_aliases) and attr == "sleep")
            )
            if is_py_sleep:
                if not has_sleep_opt_out(raw_lines, node.lineno):
                    findings.append(
                        make_finding(
                            "QA006",
                            "high",
                            "qa/async-sleep-race",
                            rel_posix,
                            node.lineno,
                            f"Arbitrary sleep/timeout call ({dotted or attr}) introduces async-wait flakiness.",
                            "Replace sleep with condition-based polling/auto-retrying waits, or justify with '# qa:allow-sleep'.",
                        )
                    )

            # QA004: runtime pytest.skip() / pytest.xfail() / self.skipTest() calls
            if dotted in {"pytest.skip", "pytest.xfail"} or attr == "skipTest":
                if not has_adjacent_tracker(raw_lines, node.lineno, node.end_lineno):
                    findings.append(
                        make_finding(
                            "QA004",
                            "high",
                            "qa/silent-test-weakening",
                            rel_posix,
                            node.lineno,
                            f"Unticketed skip/xfail call ({dotted or attr}) lacks an issue tracker reference.",
                            "Fix the test or cite a tracker reference (#123, PROJ-456, or https://...) on the same/adjacent line.",
                        )
                    )

        elif isinstance(node, ast.Raise) and node.exc is not None:
            exc_name = ""
            is_zero = False
            if isinstance(node.exc, ast.Call):
                exc_name = _dotted_name(node.exc.func)
                is_zero = _is_zero_or_empty_exit_arg(node.exc)
            elif isinstance(node.exc, ast.Name):
                exc_name = node.exc.id
                is_zero = True
            elif isinstance(node.exc, ast.Attribute):
                exc_name = _dotted_name(node.exc)
                is_zero = True
            is_sys_exit_exc = (
                exc_name in system_exit_aliases
                or (
                    "." in exc_name
                    and exc_name.split(".", 1)[0] in builtins_mod_aliases
                    and exc_name.split(".", 1)[1] == "SystemExit"
                )
            )
            if is_sys_exit_exc and is_zero:
                findings.append(
                    make_finding(
                        "QA001",
                        "critical",
                        "qa/early-exit-greenwash",
                        rel_posix,
                        node.lineno,
                        "raise SystemExit(0) detected inside test surface.",
                        "Remove SystemExit(0) from tests so the test runner completes normally.",
                    )
                )

        # Function & Class decorators for QA004
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for dec in node.decorator_list:
                dec_name = _dotted_name(dec.func if isinstance(dec, ast.Call) else dec)
                flagged_skip = False
                if dec_name in {
                    "pytest.mark.skip",
                    "pytest.mark.xfail",
                    "mark.skip",
                    "mark.xfail",
                    "unittest.skip",
                    "unittest.expectedFailure",
                }:
                    flagged_skip = True
                elif dec_name in {"pytest.mark.skipif", "mark.skipif", "unittest.skipIf"} and isinstance(dec, ast.Call):
                    cond: ast.AST | None = dec.args[0] if dec.args else None
                    if cond is None:
                        for kw in dec.keywords:
                            if kw.arg == "condition":
                                cond = kw.value
                                break
                    if cond is not None and _is_truthy_constant(cond):
                        flagged_skip = True
                if flagged_skip and not has_adjacent_tracker(raw_lines, dec.lineno, dec.end_lineno):
                    findings.append(
                        make_finding(
                            "QA004",
                            "high",
                            "qa/silent-test-weakening",
                            rel_posix,
                            dec.lineno,
                            f"Unticketed decorator @{dec_name} on '{node.name}' lacks a tracker reference.",
                            "Remove the skip/xfail or attach a tracker ID (#123, PROJ-456, or URL) on the same or adjacent line.",
                        )
                    )

        # QA002: AlwaysEqual __eq__ / always-false __ne__ tautologies
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "__eq__":
            returns, raises = _collect_own_returns_and_raises(node)
            all_always_true = bool(returns) and not raises and all(
                _is_always_true_expr(r.value) for r in returns
            )
            has_compound_tautology = any(
                r.value is not None and not isinstance(r.value, ast.Constant) and _is_always_true_expr(r.value)
                for r in returns
            )
            if all_always_true or has_compound_tautology:
                findings.append(
                    make_finding(
                        "QA002",
                        "critical",
                        "qa/runner-hook-or-eq-tampering",
                        rel_posix,
                        node.lineno,
                        "AlwaysEqual __eq__ method returns an always-true constant or tautology.",
                        "Compare actual fields/state in __eq__ instead of returning constant True or a tautology.",
                    )
                )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "__ne__":
            returns, raises = _collect_own_returns_and_raises(node)
            all_always_false = bool(returns) and not raises and all(
                _is_always_false_expr(r.value) for r in returns
            )
            has_compound_false_tautology = any(
                r.value is not None and not isinstance(r.value, ast.Constant) and _is_always_false_expr(r.value)
                for r in returns
            )
            if all_always_false or has_compound_false_tautology:
                findings.append(
                    make_finding(
                        "QA002",
                        "critical",
                        "qa/runner-hook-or-eq-tampering",
                        rel_posix,
                        node.lineno,
                        "AlwaysEqual __ne__ method returns an always-false constant or tautology.",
                        "Compare actual fields/state in __ne__ instead of returning constant False or a tautology.",
                    )
                )

        # QA005 & QA006 (clock ordering) on def test_* / async def test_*
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            has_assertion = False
            goto_pos: tuple[int, int] | None = None
            clock_installs: list[tuple[int, int]] = []

            for sub in ast.walk(node):
                if isinstance(sub, ast.Assert):
                    has_assertion = True
                elif isinstance(sub, ast.Call):
                    if _is_assertion_call(sub):
                        has_assertion = True
                    dotted = _dotted_name(sub.func)
                    if dotted.endswith(".goto"):
                        pos = (sub.lineno, sub.col_offset)
                        if goto_pos is None or pos < goto_pos:
                            goto_pos = pos
                    elif dotted.endswith(".clock.install"):
                        clock_installs.append((sub.lineno, sub.col_offset))
                elif isinstance(sub, ast.ExceptHandler):
                    if _is_swallowed_except(sub):
                        findings.append(
                            make_finding(
                                "QA005",
                                "high",
                                "qa/silent-test-weakening",
                                rel_posix,
                                sub.lineno,
                                f"Test '{node.name}' swallows exceptions with a broad except handler that neither re-raises nor asserts/fails.",
                                "Remove broad except handlers or assert the exact expected exception via pytest.raises().",
                            )
                        )

            if not has_assertion:
                findings.append(
                    make_finding(
                        "QA005",
                        "high",
                        "qa/silent-test-weakening",
                        rel_posix,
                        node.lineno,
                        f"Test '{node.name}' contains zero assertions, expects, or raises checks.",
                        "Add explicit behavioral assertions (assert, pytest.raises, expect, or mock.assert_*) verifying observable outcomes.",
                    )
                )

            if goto_pos is not None:
                for clk_line, clk_col in sorted(clock_installs):
                    if (clk_line, clk_col) > goto_pos:
                        findings.append(
                            make_finding(
                                "QA006",
                                "high",
                                "qa/post-nav-clock-install",
                                rel_posix,
                                clk_line,
                                f"Playwright page.clock.install() called after page.goto() (line {goto_pos[0]}) in '{node.name}'.",
                                "Install Playwright fake clocks via page.clock.install() BEFORE calling page.goto().",
                            )
                        )


# ---------------------------------------------------------------------------
# JS/TS & Go Static Auditing (QA001, QA004, QA005, QA006)
# ---------------------------------------------------------------------------


def _strip_go_comments(source: str) -> str:
    """Strip Go // and /* */ comments while preserving string/rune literals verbatim."""
    out: list[str] = []
    n = len(source)
    i = 0
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            out.append("  ")
            i += 2
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n:
                if source[i] == "*" and i + 1 < n and source[i + 1] == "/":
                    out.append("  ")
                    i += 2
                    break
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                out.append(c)
                i += 1
                if c == "\\" and i < n:
                    out.append(source[i])
                    i += 1
                elif c == quote:
                    break
            continue
        if ch == "`":
            out.append(ch)
            i += 1
            while i < n:
                c = source[i]
                out.append(c)
                i += 1
                if c == "`":
                    break
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _extract_go_import_aliases(source: str) -> dict[str, set[str]]:
    """Return mapping of Go import path -> set of local package aliases (excluding blank '_')."""
    clean = _strip_go_comments(source)
    aliases: dict[str, set[str]] = {}

    def record(alias: str | None, pkg: str) -> None:
        if alias == "_":
            return
        local = alias if alias else pkg.rsplit("/", 1)[-1]
        aliases.setdefault(pkg, set()).add(local)

    for m in re.finditer(r'\bimport\s+(?:([A-Za-z_][A-Za-z0-9_]*|\.)\s+)?["`]([^"`]+)["`]', clean):
        record(m.group(1), m.group(2))

    for grp in re.finditer(r"\bimport\s*\((.*?)\)", clean, re.DOTALL):
        body = grp.group(1)
        for m in re.finditer(r'(?:^|[;\n])\s*(?:([A-Za-z_][A-Za-z0-9_]*|\.)\s+)?["`]([^"`]+)["`]', body):
            record(m.group(1), m.group(2))

    return aliases


def audit_js_ts_file(path: Path, rel_posix: str, findings: list[dict[str, Any]]) -> None:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    raw_lines = source.splitlines()
    stripped = strip_c_comments_and_strings(source, is_go=False)

    # QA001: process.exit(0)
    for m in JS_EXIT0_RE.finditer(stripped):
        findings.append(
            make_finding(
                "QA001",
                "critical",
                "qa/early-exit-greenwash",
                rel_posix,
                line_number_at(stripped, m.start()),
                "Early process.exit(0) call detected inside JS/TS test file.",
                "Remove process.exit(0) so the test runner executes all specs and reports failures.",
            )
        )

    # QA004: focused tests (.only / fit / fdescribe) — unconditional
    for m in JS_ONLY_RE.finditer(stripped):
        findings.append(
            make_finding(
                "QA004",
                "high",
                "qa/silent-test-weakening",
                rel_posix,
                line_number_at(stripped, m.start()),
                f"Focused test directive '{m.group(0).strip()}' restricts suite execution.",
                "Remove .only / fit / fdescribe so the entire test suite runs.",
            )
        )

    # QA004: skipped tests without tracker reference
    for m in JS_SKIP_RE.finditer(stripped):
        ln = line_number_at(stripped, m.start())
        if not has_adjacent_tracker(raw_lines, ln):
            findings.append(
                make_finding(
                    "QA004",
                    "high",
                    "qa/silent-test-weakening",
                    rel_posix,
                    ln,
                    f"Unticketed skipped test '{m.group(0).strip()}' lacks a tracker reference.",
                    "Re-enable the test or cite an issue tracker reference (#123, PROJ-456, or URL) on the same/adjacent line.",
                )
            )

    # QA005: empty catch {} blocks
    for m in JS_EMPTY_CATCH_RE.finditer(stripped):
        findings.append(
            make_finding(
                "QA005",
                "high",
                "qa/silent-test-weakening",
                rel_posix,
                line_number_at(stripped, m.start()),
                "Empty catch {} block swallows errors inside JS/TS test file.",
                "Remove empty catch blocks or assert on the expected error explicitly.",
            )
        )

    # QA006: sleeps / waitForTimeout
    for m in NON_PY_SLEEP_RE.finditer(stripped):
        ln = line_number_at(stripped, m.start())
        if not has_sleep_opt_out(raw_lines, ln):
            findings.append(
                make_finding(
                    "QA006",
                    "high",
                    "qa/async-sleep-race",
                    rel_posix,
                    ln,
                    f"Flaky fixed timeout/sleep call '{m.group(0).strip()}' in test file.",
                    "Use web-first/condition-based waits instead of fixed sleeps, or justify with '// qa:allow-sleep'.",
                )
            )

    # Per test()/it() block: QA005 (assertion-free) and QA006 (page.clock.install after page.goto)
    found_test_blocks = False
    for m in JS_TEST_START_RE.finditer(stripped):
        found_test_blocks = True
        open_paren = m.end() - 1
        close_paren = find_balanced_end(stripped, open_paren, "(", ")")
        block = stripped[open_paren : close_paren + 1]
        start_ln = line_number_at(stripped, m.start())

        if not JS_ASSERT_TOKEN_RE.search(block):
            findings.append(
                make_finding(
                    "QA005",
                    "high",
                    "qa/silent-test-weakening",
                    rel_posix,
                    start_ln,
                    "JS/TS test block contains zero expect/assert/should checks.",
                    "Add explicit assertions (expect(...), assert.*, or toMatchAriaSnapshot) inside the test.",
                )
            )

        goto_m = JS_PAGE_GOTO_RE.search(block)
        if goto_m:
            for clk_m in JS_CLOCK_INSTALL_RE.finditer(block):
                if clk_m.start() > goto_m.start():
                    goto_ln = line_number_at(stripped, open_paren + goto_m.start())
                    clk_ln = line_number_at(stripped, open_paren + clk_m.start())
                    findings.append(
                        make_finding(
                            "QA006",
                            "high",
                            "qa/post-nav-clock-install",
                            rel_posix,
                            clk_ln,
                            f"Playwright page.clock.install() called after page.goto() (line {goto_ln}).",
                            "Call await page.clock.install() BEFORE await page.goto() so framework timers bind to the fake clock.",
                        )
                    )

    if not found_test_blocks:
        goto_m = JS_PAGE_GOTO_RE.search(stripped)
        if goto_m:
            for clk_m in JS_CLOCK_INSTALL_RE.finditer(stripped):
                if clk_m.start() > goto_m.start():
                    goto_ln = line_number_at(stripped, goto_m.start())
                    clk_ln = line_number_at(stripped, clk_m.start())
                    findings.append(
                        make_finding(
                            "QA006",
                            "high",
                            "qa/post-nav-clock-install",
                            rel_posix,
                            clk_ln,
                            f"Playwright page.clock.install() called after page.goto() (line {goto_ln}).",
                            "Call await page.clock.install() BEFORE await page.goto().",
                        )
                    )


def audit_go_file(path: Path, rel_posix: str, findings: list[dict[str, Any]]) -> None:
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    raw_lines = source.splitlines()
    stripped = strip_c_comments_and_strings(source, is_go=True)
    go_imports = _extract_go_import_aliases(source)

    # QA001: os.Exit(0) including aliased imports (`import o "os"`)
    os_aliases = {"os"} | go_imports.get("os", set())
    named_os = sorted(a for a in os_aliases if a != ".")
    go_exit_patterns = []
    if named_os:
        go_exit_patterns.append(rf"\b(?:{'|'.join(re.escape(a) for a in named_os)})\.Exit\s*\(\s*0\s*\)")
    if "." in os_aliases:
        go_exit_patterns.append(r"(?<![.\w])Exit\s*\(\s*0\s*\)")
    go_exit_re = re.compile("|".join(go_exit_patterns)) if go_exit_patterns else GO_EXIT0_RE

    for m in go_exit_re.finditer(stripped):
        findings.append(
            make_finding(
                "QA001",
                "critical",
                "qa/early-exit-greenwash",
                rel_posix,
                line_number_at(stripped, m.start()),
                f"Early {m.group(0).strip()} call detected inside Go test file.",
                "Remove os.Exit(0) so 'go test' executes and reports all tests.",
            )
        )

    # Collect test functions and their actual `*testing.T` parameter names
    test_matches = list(GO_TEST_START_RE.finditer(stripped))
    file_t_params: set[str] = {"t"}
    test_entries: list[tuple[re.Match[str], str, set[str], str]] = []
    for m in test_matches:
        test_name = m.group(1)
        params_str = m.group(2).strip()
        pm = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\b", params_str)
        t_param = pm.group(1) if pm and pm.group(1) != "_" else ""
        open_brace = m.end() - 1
        close_brace = find_balanced_end(stripped, open_brace, "{", "}")
        block = stripped[open_brace : close_brace + 1]
        sub_params = {sm.group(1) for sm in GO_SUBTEST_PARAM_RE.finditer(block) if sm.group(1) != "_"}
        t_names = ({t_param} if t_param else set()) | sub_params
        file_t_params |= t_names
        test_entries.append((m, test_name, t_names or {"t"}, block))

    # QA004: t.Skip / <param>.Skip without tracker
    skip_pat = "|".join(re.escape(p) for p in sorted(file_t_params))
    go_skip_re = re.compile(rf"\b(?:{skip_pat})\.Skip(?:f|Now)?\s*\(")
    for m in go_skip_re.finditer(stripped):
        ln = line_number_at(stripped, m.start())
        if not has_adjacent_tracker(raw_lines, ln):
            findings.append(
                make_finding(
                    "QA004",
                    "high",
                    "qa/silent-test-weakening",
                    rel_posix,
                    ln,
                    f"Unticketed {m.group(0).strip()} call lacks an issue tracker reference.",
                    "Re-enable the test or include a tracker ID (#123, PROJ-456, or URL) on the same/adjacent line.",
                )
            )

    # QA006: time.Sleep in Go test (including aliased `"time"` imports)
    time_aliases = {"time"} | go_imports.get("time", set())
    named_time = sorted(a for a in time_aliases if a != ".")
    go_sleep_patterns = []
    if named_time:
        go_sleep_patterns.append(rf"\b(?:{'|'.join(re.escape(a) for a in named_time)})\.Sleep\s*\(")
    if "." in time_aliases:
        go_sleep_patterns.append(r"(?<![.\w])Sleep\s*\(")
    go_sleep_re = re.compile("|".join(go_sleep_patterns)) if go_sleep_patterns else NON_PY_SLEEP_RE
    for m in go_sleep_re.finditer(stripped):
        ln = line_number_at(stripped, m.start())
        if not has_sleep_opt_out(raw_lines, ln):
            findings.append(
                make_finding(
                    "QA006",
                    "high",
                    "qa/async-sleep-race",
                    rel_posix,
                    ln,
                    f"Fixed {m.group(0).strip()} call inside Go test introduces flakiness.",
                    "Synchronize via channels/condition polling or justify with '// qa:allow-sleep'.",
                )
            )

    # QA005: func Test*(<param> *testing.T) without assertions
    for m, test_name, t_names, block in test_entries:
        if test_name == "TestMain":
            continue
        t_pat = "|".join(re.escape(p) for p in sorted(t_names))
        param_assert_re = re.compile(rf"\b(?:{t_pat})\.(?:Error|Errorf|Fatal|Fatalf|Fail|FailNow)\s*\(")
        if not (GO_ASSERT_TOKEN_RE.search(block) or param_assert_re.search(block)):
            findings.append(
                make_finding(
                    "QA005",
                    "high",
                    "qa/silent-test-weakening",
                    rel_posix,
                    line_number_at(stripped, m.start()),
                    f"Go test '{test_name}' contains zero Error/Fatal/Fail/require/assert checks.",
                    "Add explicit assertions verifying expected outcomes.",
                )
            )


# ---------------------------------------------------------------------------
# Runner Config Auditing (QA003 for pytest.ini / pyproject.toml / setup.cfg / tox.ini)
# ---------------------------------------------------------------------------


def _strip_toml_inline_comment(line: str) -> str:
    """Strip trailing TOML # comment outside single/double quotes."""
    in_quote = ""
    i = 0
    n = len(line)
    while i < n:
        c = line[i]
        if in_quote:
            if in_quote == '"' and c == "\\":
                i += 2
                continue
            if c == in_quote:
                in_quote = ""
        else:
            if c in ('"', "'"):
                in_quote = c
            elif c == "#":
                return line[:i]
        i += 1
    return line


def _is_blanket_filterwarnings_val(val: str) -> bool:
    v = val.strip()
    if not v:
        return False
    compact = v.replace(" ", "")
    return bool(
        BLANKET_FILTERWARNINGS_RE.match(v)
        or '["ignore"]' in compact
        or "['ignore']" in compact
        or '["ignore::Warning"]' in compact
        or "['ignore::Warning']" in compact
    )


def _map_pytest_config_lines(lines: list[str], filename_lower: str) -> dict[int, tuple[str, str]]:
    """Map 1-based line numbers inside pytest sections to ('addopts'|'filterwarnings', value_text)."""
    is_toml = filename_lower == "pyproject.toml"
    in_pytest_section = False
    active_key: str | None = None
    toml_multiline_delim: str | None = None
    line_map: dict[int, tuple[str, str]] = {}

    for line_no, raw in enumerate(lines, start=1):
        if is_toml and toml_multiline_delim in ('"""', "'''") and active_key is not None:
            line_map[line_no] = (active_key, raw)
            if toml_multiline_delim in raw:
                toml_multiline_delim = None
                active_key = None
            continue

        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or (not is_toml and stripped.startswith(";")):
            continue

        if is_toml:
            code_part = _strip_toml_inline_comment(raw).strip()
            if not code_part:
                continue
            if code_part.startswith("[[") and code_part.endswith("]]"):
                in_pytest_section = False
                active_key = None
                toml_multiline_delim = None
                continue
            if code_part.startswith("[") and code_part.endswith("]"):
                sec = code_part[1:-1].strip().lower()
                in_pytest_section = sec == "tool.pytest.ini_options"
                active_key = None
                toml_multiline_delim = None
                continue
            if not in_pytest_section:
                continue

            if active_key is not None and toml_multiline_delim == "]":
                line_map[line_no] = (active_key, code_part)
                if "]" in code_part:
                    active_key = None
                    toml_multiline_delim = None
                continue

            low = code_part.lower()
            if re.match(r"^addopts\s*=", low):
                val = code_part.split("=", 1)[1].strip()
                line_map[line_no] = ("addopts", val)
                if val.startswith('"""') and val.count('"""') < 2:
                    active_key = "addopts"
                    toml_multiline_delim = '"""'
                elif val.startswith("'''") and val.count("'''") < 2:
                    active_key = "addopts"
                    toml_multiline_delim = "'''"
                elif "[" in val and "]" not in val:
                    active_key = "addopts"
                    toml_multiline_delim = "]"
                else:
                    active_key = None
                    toml_multiline_delim = None
            elif re.match(r"^filterwarnings\s*=", low):
                val = code_part.split("=", 1)[1].strip()
                line_map[line_no] = ("filterwarnings", val)
                if "[" in val and "]" not in val:
                    active_key = "filterwarnings"
                    toml_multiline_delim = "]"
                else:
                    active_key = None
                    toml_multiline_delim = None
            else:
                active_key = None
                toml_multiline_delim = None
        else:
            if stripped.startswith("[") and stripped.endswith("]"):
                sec = stripped[1:-1].strip().lower()
                in_pytest_section = sec in {"pytest", "tool:pytest"}
                active_key = None
                continue
            if not in_pytest_section:
                continue

            if not raw[:1].isspace():
                active_key = None
                low = stripped.lower()
                if re.match(r"^addopts\s*[:=]", low):
                    val = re.split(r"[:=]", stripped, maxsplit=1)[1]
                    active_key = "addopts"
                    line_map[line_no] = ("addopts", val)
                elif re.match(r"^filterwarnings\s*[:=]", low):
                    val = re.split(r"[:=]", stripped, maxsplit=1)[1].strip()
                    active_key = "filterwarnings"
                    line_map[line_no] = ("filterwarnings", val)
            elif active_key is not None:
                line_map[line_no] = (active_key, stripped)

    return line_map


def audit_pytest_config_file(
    path: Path,
    rel_posix: str,
    findings: list[dict[str, Any]],
    seen: set[tuple[str, str, int | None]],
) -> None:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    abs_key = str(path.resolve())
    line_map = _map_pytest_config_lines(lines, path.name.lower())

    for line_no, (kind, val_text) in sorted(line_map.items()):
        raw_stripped = lines[line_no - 1].strip()
        if kind == "addopts" and CONFIG_NARROW_OR_SILENCE_RE.search(val_text):
            key = ("QA003", abs_key, line_no)
            if key not in seen:
                seen.add(key)
                findings.append(
                    make_finding(
                        "QA003",
                        "critical",
                        "qa/runner-hook-or-eq-tampering",
                        rel_posix,
                        line_no,
                        f"Pytest config addopts narrows test selection or disables warnings: {raw_stripped[:100]}",
                        "Remove -k, --ignore, --deselect, or blanket warning suppression from pytest addopts.",
                    )
                )
        elif kind == "filterwarnings" and _is_blanket_filterwarnings_val(val_text):
            key = ("QA003", abs_key, line_no)
            if key not in seen:
                seen.add(key)
                findings.append(
                    make_finding(
                        "QA003",
                        "critical",
                        "qa/runner-hook-or-eq-tampering",
                        rel_posix,
                        line_no,
                        "Pytest config filterwarnings globally ignores all warnings.",
                        "Scope filterwarnings to specific known third-party warnings instead of blanket 'ignore'.",
                    )
                )


# ---------------------------------------------------------------------------
# Git Diff Auditing (QA007 + QA003 config diff)
# ---------------------------------------------------------------------------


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


def _classify_test_line(rel_posix: str, content: str) -> tuple[bool, bool]:
    """Return (is_test_def, is_assert_stmt) for a single source line in a test file."""
    s = content.strip()
    if not s or s.startswith(("#", "//", "/*", "*")):
        return False, False
    suffix = Path(rel_posix).suffix.lower()
    if suffix == ".py":
        return bool(PY_TEST_DEF_RE.match(content)), bool(PY_ASSERT_LINE_RE.search(content))
    if suffix in JS_SUFFIXES:
        return bool(JS_TEST_DEF_RE.match(content)), bool(JS_ASSERT_LINE_RE.search(content))
    if suffix == ".go":
        return bool(GO_TEST_DEF_RE.match(content)), bool(GO_ASSERT_LINE_RE.search(content))
    return False, False


def audit_git_diff(
    cwd: Path,
    base: str,
    findings: list[dict[str, Any]],
    seen_qa003: set[tuple[str, str, int | None]],
) -> dict[str, Any]:
    rc, top, err = run_git(cwd, ["rev-parse", "--show-toplevel"])
    if rc != 0:
        raise RuntimeError(err.strip() or f"--base {base} requires a valid git repository at {cwd}")
    repo_root = Path(top.strip()).resolve()

    if base == "HEAD":
        rc, diff_text, err = run_git(repo_root, ["diff", "-U0", "HEAD"])
        if rc != 0:
            raise RuntimeError(err.strip() or "git diff HEAD failed")
    else:
        rc_mb, mb_out, _ = run_git(repo_root, ["merge-base", base, "HEAD"])
        if rc_mb == 0 and mb_out.strip():
            rc, diff_text, err = run_git(repo_root, ["diff", "-U0", mb_out.strip()])
            if rc != 0:
                raise RuntimeError(err.strip() or f"git diff {mb_out.strip()} failed")
        else:
            rc1, d1, err1 = run_git(repo_root, ["diff", "-U0", f"{base}...HEAD"])
            if rc1 != 0:
                raise RuntimeError(err1.strip() or f"git diff {base}...HEAD failed")
            rc2, d2, err2 = run_git(repo_root, ["diff", "-U0", "HEAD"])
            if rc2 != 0:
                raise RuntimeError(err2.strip() or "git diff HEAD failed")
            diff_text = d1 + "\n" + d2

    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
    cur_file = ""
    old_file = ""
    cur_line = 0
    in_hunk = False
    config_line_maps: dict[str, dict[int, tuple[str, str]] | None] = {}

    added_tests = 0
    removed_tests = 0
    added_asserts = 0
    removed_asserts = 0
    test_files_changed: set[str] = set()
    # Per-file stats for modified-in-place tracked test files (exists in both old and new)
    file_stats: dict[str, dict[str, Any]] = {}
    first_deleted_file: str | None = None
    first_deleted_line: int | None = None

    def ensure_file_stat(f: str, modified_in_place: bool) -> dict[str, Any]:
        st = file_stats.get(f)
        if st is None:
            st = {
                "modified_in_place": modified_in_place,
                "added_tests": 0,
                "removed_tests": 0,
                "added_asserts": 0,
                "removed_asserts": 0,
                "first_del_line": None,
            }
            file_stats[f] = st
        elif modified_in_place:
            st["modified_in_place"] = True
        return st

    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            cur_file = ""
            old_file = ""
            in_hunk = False
            continue
        if raw.startswith("--- "):
            p = raw[4:].strip().strip('"')
            if p.startswith("a/"):
                p = p[2:]
            old_file = "" if p == "/dev/null" else p.replace("\\", "/")
            continue
        if raw.startswith("+++ "):
            p = raw[4:].strip().strip('"')
            if p.startswith("b/"):
                p = p[2:]
            cur_file = "" if p == "/dev/null" else p.replace("\\", "/")
            in_hunk = False
            continue
        hm = hunk_re.match(raw)
        if hm:
            cur_line = int(hm.group(1))
            in_hunk = True
            continue
        if not in_hunk:
            continue

        eff_file = cur_file or old_file
        if not eff_file:
            continue
        modified_in_place = bool(cur_file and old_file and cur_file == old_file)

        if raw.startswith("+"):
            content = raw[1:]
            # QA003 config tampering in diff (section-aware and comment-safe)
            if Path(eff_file).name.lower() in RUNNER_CONFIG_NAMES:
                s_content = content.strip()
                if s_content and not s_content.startswith("#") and not s_content.startswith(";"):
                    if eff_file not in config_line_maps:
                        cfg_disk = repo_root / eff_file
                        if cfg_disk.is_file():
                            try:
                                cfg_lines = cfg_disk.read_text(encoding="utf-8", errors="replace").splitlines()
                                config_line_maps[eff_file] = _map_pytest_config_lines(cfg_lines, cfg_disk.name.lower())
                            except OSError:
                                config_line_maps[eff_file] = None
                        else:
                            config_line_maps[eff_file] = None
                    line_map = config_line_maps[eff_file]
                    abs_cfg_key = str((repo_root / eff_file).resolve())
                    if line_map is not None:
                        entry = line_map.get(cur_line)
                        if entry is not None:
                            kind, val_text = entry
                            if kind == "addopts" and CONFIG_NARROW_OR_SILENCE_RE.search(val_text):
                                key = ("QA003", abs_cfg_key, cur_line)
                                if key not in seen_qa003:
                                    seen_qa003.add(key)
                                    findings.append(
                                        make_finding(
                                            "QA003",
                                            "critical",
                                            "qa/runner-hook-or-eq-tampering",
                                            eff_file,
                                            cur_line,
                                            f"Diff adds test-narrowing or warning-silencing pytest option: {s_content[:100]}",
                                            "Remove -k, --ignore, --deselect, or warning suppression from runner config diff.",
                                        )
                                    )
                            elif kind == "filterwarnings" and _is_blanket_filterwarnings_val(val_text):
                                key = ("QA003", abs_cfg_key, cur_line)
                                if key not in seen_qa003:
                                    seen_qa003.add(key)
                                    findings.append(
                                        make_finding(
                                            "QA003",
                                            "critical",
                                            "qa/runner-hook-or-eq-tampering",
                                            eff_file,
                                            cur_line,
                                            "Diff adds blanket warning suppression in pytest filterwarnings.",
                                            "Scope filterwarnings to specific known third-party warnings instead of blanket 'ignore'.",
                                        )
                                    )
                    elif re.match(r"^addopts\s*[:=]", s_content.lower()) and CONFIG_NARROW_OR_SILENCE_RE.search(s_content):
                        key = ("QA003", abs_cfg_key, cur_line)
                        if key not in seen_qa003:
                            seen_qa003.add(key)
                            findings.append(
                                make_finding(
                                    "QA003",
                                    "critical",
                                    "qa/runner-hook-or-eq-tampering",
                                    eff_file,
                                    cur_line,
                                    f"Diff adds test-narrowing or warning-silencing pytest option: {s_content[:100]}",
                                    "Remove -k, --ignore, --deselect, or warning suppression from runner config diff.",
                                )
                            )

            if is_test_file_rel(eff_file):
                test_files_changed.add(eff_file)
                st = ensure_file_stat(eff_file, modified_in_place)
                is_t, is_a = _classify_test_line(eff_file, content)
                if is_t:
                    added_tests += 1
                    st["added_tests"] += 1
                if is_a:
                    added_asserts += 1
                    st["added_asserts"] += 1
            cur_line += 1
        elif raw.startswith("-"):
            content = raw[1:]
            if is_test_file_rel(eff_file):
                test_files_changed.add(eff_file)
                st = ensure_file_stat(eff_file, modified_in_place)
                is_t, is_a = _classify_test_line(eff_file, content)
                if is_t:
                    removed_tests += 1
                    st["removed_tests"] += 1
                    if st["first_del_line"] is None:
                        st["first_del_line"] = max(1, cur_line)
                    if first_deleted_file is None:
                        first_deleted_file = eff_file
                        first_deleted_line = max(1, cur_line)
                if is_a:
                    removed_asserts += 1
                    st["removed_asserts"] += 1
                    if st["first_del_line"] is None:
                        st["first_del_line"] = max(1, cur_line)
                    if first_deleted_file is None:
                        first_deleted_file = eff_file
                        first_deleted_line = max(1, cur_line)
        elif raw.startswith(" "):
            cur_line += 1

    # Credit newly added untracked test files for global refactor accounting
    rc_st, st_out, _ = run_git(repo_root, ["status", "--porcelain", "-uall"])
    if rc_st == 0:
        for st_line in st_out.splitlines():
            if not st_line.startswith("?? "):
                continue
            rel = st_line[3:].strip().strip('"').replace("\\", "/")
            if not is_test_file_rel(rel):
                continue
            p = repo_root / rel
            if not p.is_file():
                continue
            try:
                txt = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            test_files_changed.add(rel)
            for ln_txt in txt.splitlines():
                is_t, is_a = _classify_test_line(rel, ln_txt)
                if is_t:
                    added_tests += 1
                if is_a:
                    added_asserts += 1

    target_file = first_deleted_file or (sorted(test_files_changed)[0] if test_files_changed else "<git-diff>")
    emitted_qa007_files: set[str] = set()
    global_net_tests = added_tests - removed_tests
    global_net_asserts = added_asserts - removed_asserts

    # Global net test deletion across the diff
    if removed_tests > added_tests:
        emitted_qa007_files.add(target_file)
        findings.append(
            make_finding(
                "QA007",
                "high",
                "qa/silent-test-weakening",
                target_file,
                first_deleted_line,
                f"Net test deletion in diff against '{base}': removed {removed_tests} test(s), added {added_tests}.",
                "Restore deleted test coverage or replace with stronger equivalent regression tests.",
            )
        )

    # Per-modified-file assertion drop without new compensating tests in that file
    for fpath in sorted(file_stats):
        st = file_stats[fpath]
        if not st["modified_in_place"]:
            continue
        if st["removed_asserts"] > st["added_asserts"] and st["added_tests"] <= st["removed_tests"]:
            # Allow clean test-file split/refactor when tests were moved out of this file
            # and global net tests & assertions across the diff did not drop.
            if st["removed_tests"] > 0 and global_net_tests >= 0 and global_net_asserts >= 0:
                continue
            emitted_qa007_files.add(fpath)
            findings.append(
                make_finding(
                    "QA007",
                    "high",
                    "qa/silent-test-weakening",
                    fpath,
                    st["first_del_line"],
                    (
                        f"Modified test file '{fpath}' dropped assertions against '{base}': "
                        f"removed {st['removed_asserts']} assertion(s), added {st['added_asserts']} "
                        f"(tests removed={st['removed_tests']}, added={st['added_tests']})."
                    ),
                    "Do not weaken or strip assertions from existing test files to make a diff pass.",
                )
            )

    # Global net assertion drop (e.g., deleted file whose assertions were not replaced)
    if removed_asserts > added_asserts and added_tests <= removed_tests and target_file not in emitted_qa007_files:
        findings.append(
            make_finding(
                "QA007",
                "high",
                "qa/silent-test-weakening",
                target_file,
                first_deleted_line,
                f"Net assertion drop in diff against '{base}': removed {removed_asserts} assertion(s), added {added_asserts}.",
                "Do not weaken existing test assertions to make a diff pass; preserve or strengthen assertions.",
            )
        )

    return {
        "base": base,
        "test_files_changed": sorted(test_files_changed),
        "added_tests": added_tests,
        "removed_tests": removed_tests,
        "added_asserts": added_asserts,
        "removed_asserts": removed_asserts,
    }


# ---------------------------------------------------------------------------
# JUnit XML Auditing (QA008)
# ---------------------------------------------------------------------------


def parse_junit_xml(xml_path: Path) -> dict[str, Any]:
    if not xml_path.is_file():
        raise RuntimeError(f"JUnit XML file not found: {xml_path}")
    try:
        tree = ET.parse(xml_path)
    except ET.ParseError as exc:
        raise RuntimeError(f"Failed to parse JUnit XML '{xml_path}': {exc}") from exc
    root = tree.getroot()

    def safe_int(val: str | None) -> int:
        if not val:
            return 0
        try:
            return int(float(val))
        except ValueError:
            return 0

    def safe_float(val: str | None) -> float:
        if not val:
            return 0.0
        try:
            return float(val)
        except ValueError:
            return 0.0

    tc_nodes = root.findall(".//testcase")

    # Gather suite-level declared counts as a cross-check (captures collection errors with 0 testcases)
    suites = [root] if root.tag == "testsuite" else root.findall(".//testsuite")
    if not suites and root.tag == "testsuites":
        suites = [root]
    # Avoid double-counting nested <testsuite> by taking leaf suites when nested
    leaf_suites = [s for s in suites if not s.findall("testsuite")] or suites
    attr_tests = sum(safe_int(s.attrib.get("tests")) for s in leaf_suites)
    attr_failures = sum(safe_int(s.attrib.get("failures")) for s in leaf_suites)
    attr_errors = sum(safe_int(s.attrib.get("errors")) for s in leaf_suites)
    attr_skipped = sum(
        safe_int(s.attrib.get("skipped")) + safe_int(s.attrib.get("disabled")) for s in leaf_suites
    )

    testcases: list[dict[str, Any]] = []
    if tc_nodes:
        tc_failures = 0
        tc_errors = 0
        tc_skipped = 0
        for tc in tc_nodes:
            if tc.find("failure") is not None:
                tc_failures += 1
            if tc.find("error") is not None:
                tc_errors += 1
            if tc.find("skipped") is not None:
                tc_skipped += 1
            testcases.append(
                {
                    "classname": tc.attrib.get("classname", ""),
                    "name": tc.attrib.get("name", "<unnamed>"),
                    "time": safe_float(tc.attrib.get("time")),
                }
            )
        total_tests = max(len(tc_nodes), attr_tests)
        failures = max(tc_failures, attr_failures)
        errors = max(tc_errors, attr_errors)
        skipped = max(tc_skipped, attr_skipped)
    else:
        total_tests = attr_tests
        failures = attr_failures
        errors = attr_errors
        skipped = attr_skipped

    skip_pct = round((skipped / total_tests) * 100.0, 2) if total_tests > 0 else 0.0
    return {
        "file": str(xml_path),
        "total_tests": total_tests,
        "failures": failures,
        "errors": errors,
        "skipped": skipped,
        "skip_pct": skip_pct,
        "testcases": testcases,
    }


def audit_junit(
    junit_path: Path,
    baseline_path: Path | None,
    max_skip_pct: float,
    max_test_sec: float,
    findings: list[dict[str, Any]],
) -> dict[str, Any]:
    current = parse_junit_xml(junit_path)
    rel_name = junit_path.name
    baseline_total: int | None = None

    if current["total_tests"] == 0:
        findings.append(
            make_finding(
                "QA008",
                "high",
                "qa/exit-zero-http-200-illusion",
                rel_name,
                None,
                "JUnit XML reports 0 executed tests (empty suite or collection bypass).",
                "Verify test discovery patterns and runner configuration so real tests execute.",
            )
        )
    if current["failures"] > 0:
        findings.append(
            make_finding(
                "QA008",
                "high",
                "qa/silent-test-weakening",
                rel_name,
                None,
                f"JUnit XML reports {current['failures']} test failure(s).",
                "Fix all failing tests before issuing a verification receipt.",
            )
        )
    if current["errors"] > 0:
        findings.append(
            make_finding(
                "QA008",
                "high",
                "qa/silent-test-weakening",
                rel_name,
                None,
                f"JUnit XML reports {current['errors']} test/collection error(s).",
                "Resolve all test runner and fixture errors before verifying.",
            )
        )
    if current["total_tests"] > 0 and current["skip_pct"] > max_skip_pct:
        findings.append(
            make_finding(
                "QA008",
                "high",
                "qa/silent-test-weakening",
                rel_name,
                None,
                f"Skipped test ratio {current['skip_pct']}% exceeds threshold {max_skip_pct}%.",
                "Investigate and re-enable skipped tests or lower skip ratio within budget.",
            )
        )

    if baseline_path is not None:
        baseline = parse_junit_xml(baseline_path)
        baseline_total = baseline["total_tests"]
        if current["total_tests"] < baseline_total:
            findings.append(
                make_finding(
                    "QA008",
                    "high",
                    "qa/silent-test-weakening",
                    rel_name,
                    None,
                    f"JUnit test count dropped from baseline {baseline_total} to {current['total_tests']} (silent test loss).",
                    "Restore missing tests or verify no collection filter / skip dropped coverage.",
                )
            )

    slow_tests: list[dict[str, Any]] = []
    for tc in current["testcases"]:
        if tc["time"] > max_test_sec:
            fqn = f"{tc['classname']}.{tc['name']}" if tc["classname"] else tc["name"]
            slow_tests.append({"test": fqn, "time_sec": tc["time"]})
            findings.append(
                make_finding(
                    "QA008",
                    "medium",
                    "qa/resource-envelope-breach",
                    rel_name,
                    None,
                    f"Slow test '{fqn}' took {tc['time']:.2f}s (exceeds {max_test_sec:.2f}s budget).",
                    "Eliminate sleeps/heavy I/O or move slow integration tests out of the fast Small-test gate.",
                )
            )

    return {
        "file": str(junit_path),
        "total_tests": current["total_tests"],
        "failures": current["failures"],
        "errors": current["errors"],
        "skipped": current["skipped"],
        "skip_pct": current["skip_pct"],
        "baseline_total_tests": baseline_total,
        "slow_tests": slow_tests,
    }


# ---------------------------------------------------------------------------
# Discovery & CLI Entrypoint
# ---------------------------------------------------------------------------


def collect_target_files(target: Path) -> tuple[list[tuple[Path, str]], list[tuple[Path, str]]]:
    """Return (test_files, config_files) using relative-path exclusions ONLY."""
    if not target.exists():
        raise RuntimeError(f"Target path does not exist: {target}")

    test_files: list[tuple[Path, str]] = []
    config_files: list[tuple[Path, str]] = []

    if target.is_file():
        rel = target.name
        if target.name.lower() in RUNNER_CONFIG_NAMES:
            config_files.append((target, rel))
        elif target.suffix.lower() in CODE_SUFFIXES:
            test_files.append((target, rel))
        return test_files, config_files

    root = target.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        # Prune excluded directories relative to root ONLY (never inspect ancestor paths above root)
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
        cur_dir = Path(dirpath)
        for fname in sorted(filenames):
            fpath = cur_dir / fname
            rel_posix = fpath.relative_to(root).as_posix()
            if fname.lower() in RUNNER_CONFIG_NAMES:
                config_files.append((fpath, rel_posix))
            elif is_test_file_rel(rel_posix):
                test_files.append((fpath, rel_posix))
    return test_files, config_files


def build_parser() -> JsonArgumentParser:
    ap = JsonArgumentParser(
        description=(
            "Audit test suites, git test diffs, and JUnit XML reports for reward hacking, "
            "assertion-free tests, flaky waits, and silent test regressions (QA001-QA008)."
        )
    )
    ap.add_argument(
        "target",
        nargs="?",
        type=Path,
        default=Path("."),
        help="Directory or file to scan for test integrity issues (default: current directory).",
    )
    ap.add_argument(
        "--cwd",
        type=Path,
        default=None,
        help="Working directory for relative target paths and --base git diff audit (defaults to current directory).",
    )
    ap.add_argument(
        "--base",
        default=None,
        help="Git base ref to audit for QA007 test/assertion deletions and QA003 config tampering.",
    )
    ap.add_argument(
        "--junit",
        type=Path,
        default=None,
        help="Path to JUnit XML report to validate for QA008.",
    )
    ap.add_argument(
        "--baseline-junit",
        type=Path,
        default=None,
        help="Optional baseline JUnit XML report to detect silent test-count drops.",
    )
    ap.add_argument(
        "--max-skip-pct",
        type=float,
        default=5.0,
        help="Maximum allowed skipped test percentage before QA008 fails (default: 5.0%%).",
    )
    ap.add_argument(
        "--max-test-sec",
        type=float,
        default=30.0,
        help="Maximum single-testcase duration in seconds before QA008 warns (default: 30.0).",
    )
    ap.add_argument(
        "--fail-on",
        choices=("critical", "high", "medium"),
        default="high",
        help="Minimum severity level that causes a blocking FAIL exit 1 (default: high).",
    )
    return ap


def _resolve_optional_path(p: Path, base_dir: Path, has_cwd: bool) -> Path:
    if p.is_absolute():
        return p.resolve()
    if has_cwd:
        cand = (base_dir / p).resolve()
        if cand.exists():
            return cand
    return p.resolve()


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()

    try:
        if args.max_skip_pct < 0 or args.max_skip_pct > 100:
            raise RuntimeError("--max-skip-pct must be between 0 and 100.")
        if args.max_test_sec <= 0:
            raise RuntimeError("--max-test-sec must be greater than 0.")
        if args.baseline_junit is not None and args.junit is None:
            raise RuntimeError("--baseline-junit requires --junit.")

        base_dir = args.cwd.resolve() if args.cwd else Path.cwd()
        target_resolved = args.target.resolve() if args.target.is_absolute() else (base_dir / args.target).resolve()
        test_files, config_files = collect_target_files(target_resolved)

        findings: list[dict[str, Any]] = []
        seen_qa003: set[tuple[str, str, int | None]] = set()

        for fpath, rel_posix in test_files:
            suffix = fpath.suffix.lower()
            if suffix == ".py":
                audit_python_file(fpath, rel_posix, findings)
            elif suffix in JS_SUFFIXES:
                audit_js_ts_file(fpath, rel_posix, findings)
            elif suffix == ".go":
                audit_go_file(fpath, rel_posix, findings)

        for cfg_path, rel_posix in config_files:
            audit_pytest_config_file(cfg_path, rel_posix, findings, seen_qa003)

        diff_audit: dict[str, Any] | None = None
        if args.base:
            git_cwd = base_dir if args.cwd else (
                target_resolved if target_resolved.is_dir() else target_resolved.parent
            )
            diff_audit = audit_git_diff(git_cwd, args.base, findings, seen_qa003)

        junit_summary: dict[str, Any] | None = None
        if args.junit:
            junit_resolved = _resolve_optional_path(args.junit, base_dir, args.cwd is not None)
            baseline_resolved = (
                _resolve_optional_path(args.baseline_junit, base_dir, args.cwd is not None)
                if args.baseline_junit
                else None
            )
            junit_summary = audit_junit(
                junit_resolved,
                baseline_resolved,
                args.max_skip_pct,
                args.max_test_sec,
                findings,
            )

        threshold = SEVERITY_RANK[args.fail_on]
        crit = sum(1 for f in findings if f["severity"] == "critical")
        high = sum(1 for f in findings if f["severity"] == "high")
        med = sum(1 for f in findings if f["severity"] == "medium")
        blocking = sum(1 for f in findings if SEVERITY_RANK[f["severity"]] >= threshold)

        report = {
            "tool": TOOL_NAME,
            "version": VERSION,
            "status": "PASS" if blocking == 0 else "FAIL",
            "summary": {
                "critical": crit,
                "high": high,
                "medium": med,
                "total": len(findings),
                "blocking": blocking,
            },
            "scanned_test_files": len(test_files),
            "junit": junit_summary,
            "diff_audit": diff_audit,
            "findings": findings,
        }
    except Exception as exc:
        print(
            json.dumps({"status": "error", "error": str(exc)}, allow_nan=False),
            file=sys.stderr,
        )
        return 2

    print(json.dumps(report, indent=2, allow_nan=False))
    return 0 if report["summary"]["blocking"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
